#!/usr/bin/env python3
"""
轻量工程化微信日常增量提取与脱敏管线（基于 weflow-cli / nt_decrypt）

核心工程特性（融合轻量全范围扫描 + 增量审计与隔离设计）：
  1. 自检与诊断（doctor / --self-test）：纯标准库运行，开箱诊断从 0 到 1 的每步前置依赖。
  2. 客户端构建门禁：读取 WeChat.app 版本与构建号，校验分片 Msg_* 必要字段。
  3. 全分片 Name2Id 直扫：覆盖新加好友与未命名新群，不依赖易漏会话的 sessions 缓存。
  4. 48 小时回看水位 + 事务版本去重：本地 SQLite 原子提交水位、content_hash 修订版本与运行回执。
  5. 合并转发展开（apptype=19）：自动解压并提取 [聊天记录] 内嵌 <dataitem> 对话。
  6. 前置规则脱敏与隔离存储：验证码、门锁/登录口令、证件/银行卡号、楼栋门牌及敏感 URL 参数
     在落盘前统一脱敏，所有状态与安全视图保存在 ~/.weflow-cli/daily_state/（0700 权限）。
  7. 全历史补全与关键词检索（sync --all / search）：支持一次性回填全部历史聊天至本地脱敏索引，
     日常仍保持 1-3 秒真增量，并支持纯标准库毫秒级关键词、会话、日期及上下文检索。

用法示例：
  wechat_daily_extract.py doctor
  wechat_daily_extract.py --self-test
  wechat_daily_extract.py sync --date 2026-12-15
  wechat_daily_extract.py sync --since 2026-12-14 --until 2026-12-15 --strict-build
  wechat_daily_extract.py sync --all --strict-build
  wechat_daily_extract.py digest --date 2026-12-15
  wechat_daily_extract.py search "关键词" --limit 20
"""

from __future__ import annotations

import argparse
import datetime as dt
import hashlib
import html
import json
import os
import plistlib
import re
import shutil
import sqlite3
import sys
import tempfile
from collections import defaultdict
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple
from zoneinfo import ZoneInfo

TZ = ZoneInfo("Asia/Shanghai")
OVERLAP_SECONDS = 48 * 3600
MAX_WINDOW_SECONDS = 7 * 86400
WECHAT_PLIST = Path("/Applications/WeChat.app/Contents/Info.plist")
CONFIG_PATH = Path("~/.weflow-cli/config.json").expanduser()
PASSPHRASE_PATH = Path("~/.wcdb-key-tool/wechat-passphrase.json").expanduser()
WEFLOW_VENV_PY = Path("~/.weflow-cli/venv/bin/python").expanduser()
STATE_DIR = Path("~/.weflow-cli/daily_state").expanduser()


def _resolve_weflow_scripts() -> Path:
    """Locate installed weflow-cli/scripts directory portably across Macs."""
    env_dir = os.environ.get("WEFLOW_SCRIPTS_DIR", "").strip()
    if env_dir and Path(env_dir).is_dir():
        return Path(env_dir)
    cli_bin = shutil.which("weflow-cli")
    if cli_bin:
        cand = Path(cli_bin).resolve().parent.parent / "scripts"
        if (cand / "nt_decrypt.py").exists():
            return cand
    import subprocess
    try:
        npm_root = subprocess.check_output(["npm", "root", "-g"], text=True, stderr=subprocess.DEVNULL).strip()
        cand = Path(npm_root) / "weflow-cli" / "scripts"
        if (cand / "nt_decrypt.py").exists():
            return cand
    except Exception:
        pass
    for base in (Path.home() / ".nvm/versions/node", Path("/opt/homebrew/lib/node_modules"), Path("/usr/local/lib/node_modules")):
        if base.exists():
            hits = list(base.glob("**/weflow-cli/scripts/nt_decrypt.py"))
            if hits:
                return hits[0].parent
    raise RuntimeError("未找到 weflow-cli/scripts 目录，请先 npm install -g weflow-cli 或设置 WEFLOW_SCRIPTS_DIR")

# 已在本机实测验证过列结构与脱敏兼容的客户端构建
VERIFIED_BUILDS = {
    ("4.2.1", "270627"),
    ("4.2.1", "270645"),
    ("4.2.0", "270390"),
    ("4.2.0", "270353"),
}

REQUIRED_MSG_COLS = {"local_id", "server_id", "local_type", "create_time", "real_sender_id", "message_content"}

# 前置规则脱敏正则
RE_PASSCODE_LINE = re.compile(
    r"(?i)((?:密码|门锁|门禁|开锁|开机密码|动态码|验证码|取件码|提取码|口令|pwd|password|passcode)"
    r"\s*[:：是为]?\s*)([A-Za-z0-9#*@!._-]{4,24})"
)
RE_OTP_CN = re.compile(r"(验证码\s*[:：为是]?\s*)\d{4,8}")
RE_ID_CARD = re.compile(r"(?<!\d)\d{17}[\dXx](?!\d)")
RE_BANK_CARD = re.compile(r"(?<!\d)(?:\d{4}[-\s]?){3,4}\d{3,4}(?!\d)")
RE_PHONE = re.compile(r"(?<!\d)(1[3-9]\d)\d{4}(\d{4})(?!\d)")
RE_HOME_UNIT = re.compile(
    r"(?:[\u4e00-\u9fa5]{2,10}(?:东|西|南|北)?组团)?\s*\d{1,3}栋\s*(?:\d{1,2}单元)?\s*\d{3,5}室?"
)
RE_SECRET_URL_PARAM = re.compile(
    r"(?i)((?:token|access_token|auth|secret|password|passwd|session|cookie)=)([^&\s]+)"
)


def redact_text(text: str, mask_phone: bool = True) -> Tuple[str, int]:
    """Return (redacted_text, redaction_count). Deterministic rules-based sanitizer."""
    if not text:
        return "", 0
    count = 0
    out = text

    for pattern, repl in (
        (RE_OTP_CN, r"\1[已脱敏:验证码]"),
        (RE_PASSCODE_LINE, r"\1[已脱敏:口令]"),
        (RE_ID_CARD, "[已脱敏:身份证号]"),
        (RE_HOME_UNIT, "[已脱敏:住址房号]"),
        (RE_SECRET_URL_PARAM, r"\1[已脱敏]"),
    ):
        out, n = pattern.subn(repl, out)
        count += n

    # 银行卡号（16~19位纯数字，排除常见时间戳/订单长数字误伤：仅脱敏常见卡段或带分隔）
    bank_hits = 0

    def _bank_sub(m: re.Match[str]) -> str:
        nonlocal bank_hits
        raw = re.sub(r"[-\s]", "", m.group(0))
        if 16 <= len(raw) <= 19 and raw[0] in ("3", "4", "5", "6"):
            bank_hits += 1
            return f"{raw[:4]}****{raw[-4:]}"
        return m.group(0)

    out, _ = RE_BANK_CARD.subn(_bank_sub, out)
    count += bank_hits
    if mask_phone:
        out, n_p = RE_PHONE.subn(r"\1****\2", out)
        count += n_p
    return out, count


def read_wechat_build() -> Dict[str, str]:
    if not WECHAT_PLIST.exists():
        return {"version": "", "build": "", "status": "missing"}
    info = plistlib.loads(WECHAT_PLIST.read_bytes())
    ver = str(info.get("CFBundleShortVersionString") or "")
    bld = str(info.get("CFBundleVersion") or "")
    status = "verified" if (ver, bld) in VERIFIED_BUILDS else "unverified"
    return {"version": ver, "build": bld, "status": status}


def _import_nt_decrypt():
    scripts_dir = _resolve_weflow_scripts()
    if str(scripts_dir) not in sys.path:
        sys.path.insert(0, str(scripts_dir))
    import nt_decrypt  # type: ignore
    return nt_decrypt


def parse_forward_recorditem(raw_xml: str, mask_phone: bool = True) -> str:
    """Expand type=19 merged forwarded chat (<recorditem>/<dataitem>)."""
    if not raw_xml:
        return "[聊天记录]"
    title_m = re.search(r"<title>(?:<!\[CDATA\[)?(.*?)(?:\]\]>)?</title>", raw_xml, re.S)
    title = html.unescape(title_m.group(1).strip()) if title_m else "聊天记录"

    # Extract nested <recorditem> XML if escaped inside <recorditem>...</recorditem>
    rec_m = re.search(r"<recorditem>(.*?)</recorditem>", raw_xml, re.S)
    inner = html.unescape(rec_m.group(1)) if rec_m else raw_xml
    items = re.findall(r"<dataitem\b[^>]*>(.*?)</dataitem>", inner, re.S)
    if not items:
        red, _ = redact_text(title, mask_phone=mask_phone)
        return f"[聊天记录] {red}"

    lines = [f"[聊天记录:{title} | {len(items)}条]"]
    for it in items[:30]:
        src_name = re.search(r"<sourcename>(?:<!\[CDATA\[)?(.*?)(?:\]\]>)?</sourcename>", it, re.S)
        src_time = re.search(r"<sourcetime>(?:<!\[CDATA\[)?(.*?)(?:\]\]>)?</sourcetime>", it, re.S)
        desc = re.search(r"<datadesc>(?:<!\[CDATA\[)?(.*?)(?:\]\]>)?</datadesc>", it, re.S)
        dtitle = re.search(r"<datatitle>(?:<!\[CDATA\[)?(.*?)(?:\]\]>)?</datatitle>", it, re.S)
        who = html.unescape(src_name.group(1).strip()) if src_name else "?"
        when = html.unescape(src_time.group(1).strip()) if src_time else ""
        body = ""
        if desc and desc.group(1).strip():
            body = html.unescape(desc.group(1).strip())
        elif dtitle and dtitle.group(1).strip():
            body = f"[{html.unescape(dtitle.group(1).strip())}]"
        else:
            body = "[富媒体/文件]"
        body_safe, _ = redact_text(body.replace("\n", " "), mask_phone=mask_phone)
        lines.append(f"  - ({when}) {who}: {body_safe[:180]}")
    if len(items) > 30:
        lines.append(f"  - …(其余 {len(items) - 30} 条已省略)")
    return "\n".join(lines)


def ensure_state_db(db_path: Path) -> sqlite3.Connection:
    db_path.parent.mkdir(parents=True, exist_ok=True)
    os.chmod(db_path.parent, 0o700)
    conn = sqlite3.connect(str(db_path))
    conn.executescript(
        """
        CREATE TABLE IF NOT EXISTS meta (
            key TEXT PRIMARY KEY,
            value TEXT NOT NULL
        );
        CREATE TABLE IF NOT EXISTS messages (
            conversation_id TEXT NOT NULL,
            msg_uid TEXT NOT NULL,
            server_id TEXT NOT NULL,
            create_time INTEGER NOT NULL,
            is_send INTEGER NOT NULL,
            sender_id TEXT NOT NULL,
            sender_display TEXT NOT NULL,
            conversation_display TEXT NOT NULL,
            is_group INTEGER NOT NULL,
            local_type INTEGER NOT NULL,
            content_hash TEXT NOT NULL,
            revision INTEGER NOT NULL DEFAULT 1,
            safe_text TEXT NOT NULL,
            redactions INTEGER NOT NULL DEFAULT 0,
            updated_at INTEGER NOT NULL,
            PRIMARY KEY (conversation_id, msg_uid)
        );
        CREATE INDEX IF NOT EXISTS idx_messages_time ON messages(create_time);
        CREATE INDEX IF NOT EXISTS idx_messages_conv_time ON messages(conversation_id, create_time);
        CREATE TABLE IF NOT EXISTS runs (
            run_id TEXT PRIMARY KEY,
            since_ts INTEGER NOT NULL,
            until_ts INTEGER NOT NULL,
            new_count INTEGER NOT NULL,
            updated_count INTEGER NOT NULL,
            duplicate_count INTEGER NOT NULL,
            redaction_count INTEGER NOT NULL,
            wechat_version TEXT NOT NULL,
            wechat_build TEXT NOT NULL,
            created_at INTEGER NOT NULL,
            receipt_path TEXT NOT NULL
        );
        """
    )
    return conn


def get_watermark(conn: sqlite3.Connection) -> int:
    row = conn.execute("SELECT value FROM meta WHERE key = 'watermark_ts'").fetchone()
    return int(row[0]) if row else 0


def set_meta(conn: sqlite3.Connection, key: str, value: str) -> None:
    conn.execute(
        "INSERT INTO meta(key, value) VALUES(?, ?) ON CONFLICT(key) DO UPDATE SET value=excluded.value",
        (key, value),
    )


def apply_records_tx(
    conn: sqlite3.Connection,
    run_id: str,
    since_ts: int,
    until_ts: int,
    records: List[Dict[str, Any]],
    build_info: Dict[str, str],
    receipt_path: str,
    advance_watermark: bool = True,
    mark_full_history: bool = False,
) -> Dict[str, int]:
    """Atomically deduplicate, version, and persist extracted safe messages + watermark."""
    now_ts = int(dt.datetime.now(TZ).timestamp())
    counts = {"new": 0, "updated": 0, "duplicate": 0, "redactions": 0}
    with conn:
        conn.execute("BEGIN IMMEDIATE")
        for r in records:
            cid = r["conversation_id"]
            uid = r["msg_uid"]
            chash = r["content_hash"]
            old = conn.execute(
                "SELECT content_hash, revision FROM messages WHERE conversation_id = ? AND msg_uid = ?",
                (cid, uid),
            ).fetchone()
            if old is None:
                conn.execute(
                    """
                    INSERT INTO messages(
                        conversation_id, msg_uid, server_id, create_time, is_send,
                        sender_id, sender_display, conversation_display, is_group,
                        local_type, content_hash, revision, safe_text, redactions, updated_at
                    ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, 1, ?, ?, ?)
                    """,
                    (
                        cid, uid, r["server_id"], r["create_time"], r["is_send"],
                        r["sender_id"], r["sender_display"], r["conversation_display"],
                        r["is_group"], r["local_type"], chash, r["safe_text"],
                        r["redactions"], now_ts,
                    ),
                )
                counts["new"] += 1
                counts["redactions"] += r["redactions"]
            elif old[0] != chash:
                new_rev = int(old[1]) + 1
                conn.execute(
                    """
                    UPDATE messages SET
                        create_time=?, is_send=?, sender_id=?, sender_display=?,
                        conversation_display=?, local_type=?, content_hash=?,
                        revision=?, safe_text=?, redactions=?, updated_at=?
                    WHERE conversation_id=? AND msg_uid=?
                    """,
                    (
                        r["create_time"], r["is_send"], r["sender_id"], r["sender_display"],
                        r["conversation_display"], r["local_type"], chash, new_rev,
                        r["safe_text"], r["redactions"], now_ts, cid, uid,
                    ),
                )
                counts["updated"] += 1
                counts["redactions"] += r["redactions"]
            else:
                counts["duplicate"] += 1

        if advance_watermark:
            prev_wm = get_watermark(conn)
            if until_ts > prev_wm:
                set_meta(conn, "watermark_ts", str(until_ts))
        if mark_full_history:
            set_meta(conn, "full_history_synced_at", str(until_ts))
        set_meta(conn, "last_run_id", run_id)
        conn.execute(
            """
            INSERT INTO runs(
                run_id, since_ts, until_ts, new_count, updated_count,
                duplicate_count, redaction_count, wechat_version, wechat_build,
                created_at, receipt_path
            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
            """,
            (
                run_id, since_ts, until_ts, counts["new"], counts["updated"],
                counts["duplicate"], counts["redactions"],
                build_info.get("version", ""), build_info.get("build", ""),
                now_ts, receipt_path,
            ),
        )
    return counts


def load_passphrase(cfg: Dict[str, Any]) -> str:
    """Resolve optional 64-hex passphrase without leaking secrets."""
    env_pp = os.environ.get("WEFLOW_PASSPHRASE", "").strip()
    if env_pp:
        return env_pp
    if PASSPHRASE_PATH.exists():
        try:
            data = json.loads(PASSPHRASE_PATH.read_text(encoding="utf-8"))
            if isinstance(data, dict) and data.get("passphrase"):
                return str(data["passphrase"]).strip()
        except Exception:
            pass
    return str(cfg.get("passphrase") or cfg.get("dbPassphrase") or "").strip()


def load_full_contact_names(cfg: Dict[str, Any], passphrase: str, nt_decrypt: Any) -> Dict[str, str]:
    """Derive contact.db key from passphrase (or fallback to config) and load contact & stranger display names."""
    from nt_common import derive_database_key  # type: ignore

    cdb = cfg.get("contactDbPath")
    if not cdb or not os.path.isfile(cdb):
        return {}
    if passphrase:
        ck, cs = derive_database_key(cdb, cfg.get("contactKey", ""), cfg.get("contactSalt", ""), passphrase)
    else:
        ck, cs = str(cfg.get("contactKey") or ""), str(cfg.get("contactSalt") or "")
        if not ck or not cs:
            ck, cs = derive_database_key(cdb, "", "", "")
    name_map = nt_decrypt.load_contact_names(cdb, ck, cs)
    # 补充 stranger 表（如刚加好友或临时单聊）及未命名群成员提示
    conn = None
    try:
        conn, _ = nt_decrypt.connect_encrypted_readonly(cdb, f"x'{ck}{cs}'")
        for uname, disp in conn.execute(
            "SELECT username, COALESCE(NULLIF(remark,''), NULLIF(nick_name,''), NULLIF(alias,''), username) FROM stranger"
        ).fetchall():
            if uname and uname not in name_map:
                name_map[uname] = disp
        # 为空名群聊生成成员预览（最多前 3 人）
        try:
            id_to_user = dict(conn.execute("SELECT id, username FROM name2id").fetchall())
            room_rows = conn.execute("SELECT id, username FROM chat_room").fetchall()
            for rid, ruser in room_rows:
                if not ruser or (name_map.get(ruser) and name_map.get(ruser) != ruser):
                    continue
                mids = [
                    r[0]
                    for r in conn.execute("SELECT member_id FROM chatroom_member WHERE room_id = ? LIMIT 4", (rid,)).fetchall()
                ]
                mnames = [name_map.get(id_to_user.get(mid, ""), id_to_user.get(mid, "")) for mid in mids if id_to_user.get(mid)]
                if mnames:
                    name_map[ruser] = f"未命名群({ '、'.join(mnames[:3]) })"
        except Exception:
            pass
    except Exception:
        pass
    finally:
        if conn is not None:
            try:
                conn.close()
            except Exception:
                pass
    return name_map


def extract_live_records(
    since_ts: int,
    until_ts: int,
    strict_build: bool = False,
    mask_phone: bool = True,
) -> Tuple[Dict[str, str], List[Dict[str, Any]], List[str]]:
    build_info = read_wechat_build()
    warnings: List[str] = []
    if build_info["status"] != "verified":
        msg = f"微信客户端构建号 {build_info['version']}/{build_info['build']} 未在已核验清单内"
        if strict_build:
            raise RuntimeError(f"STRICT_BUILD_BLOCKED: {msg}")
        warnings.append(msg)

    cfg = json.loads(CONFIG_PATH.read_text(encoding="utf-8"))
    pp = load_passphrase(cfg)
    nt_decrypt = _import_nt_decrypt()

    own_wxid = str(cfg.get("wxid") or "")
    name_map = load_full_contact_names(cfg, pp, nt_decrypt)
    conns = nt_decrypt.connect_message_shards(cfg["ntDbPath"], cfg["ntKey"], cfg["ntSalt"], pp)
    shard_list = list(conns.values()) if isinstance(conns, dict) else list(conns)

    # 补充未命名群聊的简化名称（取群成员前3位展示）
    records: List[Dict[str, Any]] = []
    schema_checked = False

    try:
        for s_idx, conn in enumerate(shard_list):
            # 1) 从本分片 Name2Id 建立 rowid -> username 与 md5 -> username
            rowid_to_user: Dict[int, str] = {}
            md5_to_user: Dict[str, str] = {}
            for rowid, uname in conn.execute("SELECT rowid, user_name FROM Name2Id").fetchall():
                if uname:
                    rowid_to_user[int(rowid)] = uname
                    md5_hex = hashlib.md5(uname.encode("utf-8")).hexdigest()
                    md5_to_user[f"Msg_{md5_hex}"] = uname

            tables = [
                r[0]
                for r in conn.execute(
                    "SELECT name FROM sqlite_master WHERE type='table' AND name LIKE 'Msg_%'"
                ).fetchall()
            ]
            for tbl in tables:
                cols = {r[1] for r in conn.execute(f'PRAGMA table_info("{tbl}")').fetchall()}
                if not REQUIRED_MSG_COLS.issubset(cols):
                    missing = sorted(REQUIRED_MSG_COLS - cols)
                    if not schema_checked:
                        warnings.append(f"分片表 {tbl} 缺少字段: {missing}")
                    continue
                schema_checked = True

                rows = conn.execute(
                    f'SELECT local_id, server_id, local_type, create_time, real_sender_id, message_content '
                    f'FROM "{tbl}" WHERE create_time >= ? AND create_time <= ? ORDER BY create_time ASC, local_id ASC',
                    (since_ts, until_ts),
                ).fetchall()
                if not rows:
                    continue

                talker = md5_to_user.get(tbl, tbl)
                is_group = 1 if "@chatroom" in talker else 0
                conv_display = name_map.get(talker, talker)

                for local_id, server_id, local_type, create_time, real_sender_id, raw_mc in rows:
                    d = nt_decrypt._message_dict(
                        {
                            "local_id": local_id,
                            "server_id": server_id,
                            "local_type": local_type,
                            "create_time": create_time,
                            "real_sender_id": real_sender_id,
                            "message_content": raw_mc,
                        },
                        rowid_to_user,
                        name_map,
                        own_wxid,
                        is_group=bool(is_group),
                    )
                    lt = int(local_type or 0)
                    if (lt & 0xFFFFFFFF) == 49 and (lt >> 32) == 19:
                        decoded_xml = nt_decrypt._decode_content(raw_mc)
                        safe_body = parse_forward_recorditem(decoded_xml, mask_phone=mask_phone)
                        red_n = 0
                    else:
                        safe_body, red_n = redact_text(d.get("parsedContent") or "", mask_phone=mask_phone)

                    sid_str = str(server_id or "").strip()
                    uid = f"srv:{sid_str}" if (sid_str and sid_str != "0") else f"sh{s_idx}:loc:{local_id}:{create_time}"
                    chash = hashlib.sha256(f"{lt}|{d.get('isSend')}|{safe_body}".encode("utf-8")).hexdigest()[:16]

                    records.append(
                        {
                            "conversation_id": talker,
                            "msg_uid": uid,
                            "server_id": sid_str,
                            "create_time": int(create_time),
                            "is_send": int(d.get("isSend") or 0),
                            "sender_id": str(d.get("senderUsername") or ""),
                            "sender_display": "我" if d.get("isSend") else (d.get("senderDisplay") or d.get("senderUsername") or ""),
                            "conversation_display": conv_display,
                            "is_group": is_group,
                            "local_type": lt,
                            "content_hash": chash,
                            "safe_text": safe_body,
                            "redactions": red_n,
                        }
                    )
    finally:
        for conn in shard_list:
            try:
                conn.close()
            except Exception:
                pass

    return build_info, records, warnings


def build_daily_digest(conn: sqlite3.Connection, date_str: str) -> Dict[str, Any]:
    day = dt.date.fromisoformat(date_str)
    day_start = int(dt.datetime(day.year, day.month, day.day, 0, 0, 0, tzinfo=TZ).timestamp())
    day_end = day_start + 86400 - 1

    rows = conn.execute(
        """
        SELECT conversation_id, conversation_display, is_group, create_time,
               is_send, sender_display, local_type, safe_text, revision
        FROM messages
        WHERE create_time >= ? AND create_time <= ?
        ORDER BY create_time ASC
        """,
        (day_start, day_end),
    ).fetchall()

    by_conv: Dict[str, List[Dict[str, Any]]] = defaultdict(list)
    conv_meta: Dict[str, Dict[str, Any]] = {}
    for cid, cdisp, is_grp, ct, is_send, sdisp, lt, stext, rev in rows:
        conv_meta[cid] = {"display": cdisp, "is_group": bool(is_grp)}
        by_conv[cid].append(
            {
                "time": dt.datetime.fromtimestamp(ct, TZ).strftime("%H:%M:%S"),
                "ts": ct,
                "is_send": bool(is_send),
                "sender": sdisp,
                "local_type": lt,
                "text": stext,
                "revision": rev,
            }
        )

    sessions_summary = []
    total_sent = 0
    sent_sessions = 0
    unreplied_direct = []

    for cid, msgs in by_conv.items():
        sent_cnt = sum(1 for m in msgs if m["is_send"])
        recv_cnt = len(msgs) - sent_cnt
        total_sent += sent_cnt
        if sent_cnt > 0:
            sent_sessions += 1
        last_msg = msgs[-1]
        is_grp = conv_meta[cid]["is_group"]
        is_service = (
            cid.endswith("@openim")
            or cid.startswith("gh_")
            or cid in ("qqmail", "weixin", "fmessage", "filehelper", "newsapp", "notif", "mphelper")
        )
        if not is_grp and not is_service and not last_msg["is_send"] and last_msg["local_type"] != 10000:
            unreplied_direct.append(
                {
                    "conversation_id": cid,
                    "display": conv_meta[cid]["display"],
                    "last_time": last_msg["time"],
                    "last_text": last_msg["text"][:100],
                }
            )
        sessions_summary.append(
            {
                "conversation_id": cid,
                "display": conv_meta[cid]["display"],
                "is_group": is_grp,
                "sent": sent_cnt,
                "received": recv_cnt,
                "total": len(msgs),
                "first_sender_is_self": msgs[0]["is_send"],
                "last_time": last_msg["time"],
                "messages": msgs,
            }
        )

    sessions_summary.sort(key=lambda x: (-x["sent"], -x["total"]))
    return {
        "date": date_str,
        "active_sessions": len(sessions_summary),
        "sent_sessions": sent_sessions,
        "total_messages": len(rows),
        "total_sent": total_sent,
        "unreplied_direct": unreplied_direct,
        "sessions": sessions_summary,
    }


def write_digest_files(digest: Dict[str, Any], out_base: Path) -> Tuple[Path, Path]:
    date_str = digest["date"]
    exports_dir = out_base / "exports"
    exports_dir.mkdir(parents=True, exist_ok=True)
    os.chmod(exports_dir, 0o700)

    json_path = exports_dir / f"{date_str}.safe.json"
    md_path = exports_dir / f"{date_str}.safe.md"
    json_path.write_text(json.dumps(digest, ensure_ascii=False, indent=2), encoding="utf-8")

    lines = [
        f"# {date_str} 微信脱敏日摘要",
        "",
        f"- 活跃会话：**{digest['active_sessions']}** 个（本人发言会话 **{digest['sent_sessions']}** 个，共发出 **{digest['total_sent']}** 条，全量 **{digest['total_messages']}** 条）",
        f"- 单聊末尾未回线索：**{len(digest['unreplied_direct'])}** 条",
        "",
    ]
    if digest["unreplied_direct"]:
        lines.append("## 待核对单聊来信（最后一条为对方发出）")
        for u in digest["unreplied_direct"]:
            lines.append(f"- `{u['last_time']}` **{u['display']}** (`{u['conversation_id']}`)：{u['last_text']}")
        lines.append("")

    lines.append("## 本人参与发言会话（按我发条数降序）")
    for s in digest["sessions"]:
        if s["sent"] == 0:
            continue
        kind = "群聊" if s["is_group"] else "单聊"
        init_tag = "主动发起" if s["first_sender_is_self"] else "对方先发/回复"
        lines.append(f"### {s['display']}（{kind}｜我发 {s['sent']} / 总 {s['total']}｜{init_tag}）")
        for m in s["messages"]:
            lines.append(f"- `{m['time']}` **{m['sender']}**：{m['text'].replace(chr(10), ' ')}")
        lines.append("")

    md_path.write_text("\n".join(lines), encoding="utf-8")
    os.chmod(json_path, 0o600)
    os.chmod(md_path, 0o600)
    return json_path, md_path


def _escape_like(term: str) -> str:
    return term.replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_")


def _parse_ts_bound(value: str, end_of_day: bool = False) -> int:
    val = value.strip()
    if val.isdigit():
        return int(val)
    d = dt.date.fromisoformat(val)
    if end_of_day:
        return int(dt.datetime(d.year, d.month, d.day, 23, 59, 59, tzinfo=TZ).timestamp())
    return int(dt.datetime(d.year, d.month, d.day, 0, 0, 0, tzinfo=TZ).timestamp())


def get_index_coverage(conn: sqlite3.Connection) -> Dict[str, Any]:
    total, min_ts, max_ts = conn.execute(
        "SELECT COUNT(*), MIN(create_time), MAX(create_time) FROM messages"
    ).fetchone()
    wm = get_watermark(conn)
    full_row = conn.execute("SELECT value FROM meta WHERE key = 'full_history_synced_at'").fetchone()
    full_ts = int(full_row[0]) if (full_row and str(full_row[0]).isdigit()) else 0
    return {
        "total_indexed_messages": int(total or 0),
        "earliest_ts": int(min_ts) if min_ts is not None else 0,
        "earliest_time": dt.datetime.fromtimestamp(int(min_ts), TZ).isoformat() if min_ts is not None else "",
        "latest_ts": int(max_ts) if max_ts is not None else 0,
        "latest_time": dt.datetime.fromtimestamp(int(max_ts), TZ).isoformat() if max_ts is not None else "",
        "watermark_time": dt.datetime.fromtimestamp(wm, TZ).isoformat() if wm else "",
        "full_history_synced": bool(full_ts),
        "full_history_synced_at": dt.datetime.fromtimestamp(full_ts, TZ).isoformat() if full_ts else "",
    }


def search_messages(
    conn: sqlite3.Connection,
    keyword: str = "",
    *,
    chat: str = "",
    sender: str = "",
    since: str = "",
    until: str = "",
    self_only: bool = False,
    exact: bool = False,
    regex: bool = False,
    asc: bool = False,
    limit: int = 30,
    context: int = 0,
) -> Dict[str, Any]:
    """Search redacted stored messages by keyword, chat, sender, and date range."""
    kw = keyword.strip()
    if not kw and not chat.strip() and not sender.strip() and not since.strip():
        raise ValueError("请至少提供关键词、--chat、--sender 或 --since 之一")

    clauses: List[str] = []
    params: List[Any] = []

    if kw:
        if regex:
            compiled = re.compile(kw, re.IGNORECASE)
            conn.create_function("PY_REGEXP", 1, lambda txt: 1 if compiled.search(txt or "") else 0)
            clauses.append("PY_REGEXP(safe_text) = 1")
        elif exact:
            clauses.append("safe_text LIKE ? ESCAPE '\\'")
            params.append(f"%{_escape_like(kw)}%")
        else:
            for term in kw.split():
                clauses.append("safe_text LIKE ? ESCAPE '\\'")
                params.append(f"%{_escape_like(term)}%")

    if chat.strip():
        pat = f"%{_escape_like(chat.strip())}%"
        clauses.append("(conversation_display LIKE ? ESCAPE '\\' OR conversation_id LIKE ? ESCAPE '\\')")
        params.extend([pat, pat])

    if sender.strip():
        pat = f"%{_escape_like(sender.strip())}%"
        clauses.append("(sender_display LIKE ? ESCAPE '\\' OR sender_id LIKE ? ESCAPE '\\')")
        params.extend([pat, pat])

    if since.strip():
        clauses.append("create_time >= ?")
        params.append(_parse_ts_bound(since, end_of_day=False))

    if until.strip():
        clauses.append("create_time <= ?")
        params.append(_parse_ts_bound(until, end_of_day=True))

    if self_only:
        clauses.append("is_send = 1")

    where_sql = ("WHERE " + " AND ".join(clauses)) if clauses else ""
    total_matches = int(
        conn.execute(f"SELECT COUNT(*) FROM messages {where_sql}", tuple(params)).fetchone()[0]
    )

    order_sql = "ASC" if asc else "DESC"
    safe_limit = max(1, min(int(limit), 500))
    rows = conn.execute(
        f"""
        SELECT conversation_id, conversation_display, is_group, msg_uid, create_time,
               is_send, sender_id, sender_display, local_type, safe_text
        FROM messages
        {where_sql}
        ORDER BY create_time {order_sql}, msg_uid {order_sql}
        LIMIT ?
        """,
        (*params, safe_limit),
    ).fetchall()

    ctx_n = max(0, min(int(context), 10))
    matches: List[Dict[str, Any]] = []
    for cid, cdisp, is_grp, uid, ct, is_send, sid, sdisp, lt, stext in rows:
        item: Dict[str, Any] = {
            "time": dt.datetime.fromtimestamp(ct, TZ).strftime("%Y-%m-%d %H:%M:%S"),
            "ts": ct,
            "conversation_id": cid,
            "conversation_display": cdisp,
            "is_group": bool(is_grp),
            "msg_uid": uid,
            "is_send": bool(is_send),
            "sender": sdisp,
            "local_type": lt,
            "text": stext,
        }
        if ctx_n > 0:
            before = conn.execute(
                """
                SELECT create_time, sender_display, is_send, safe_text
                FROM messages
                WHERE conversation_id = ? AND (create_time < ? OR (create_time = ? AND msg_uid < ?))
                ORDER BY create_time DESC, msg_uid DESC
                LIMIT ?
                """,
                (cid, ct, ct, uid, ctx_n),
            ).fetchall()
            after = conn.execute(
                """
                SELECT create_time, sender_display, is_send, safe_text
                FROM messages
                WHERE conversation_id = ? AND (create_time > ? OR (create_time = ? AND msg_uid > ?))
                ORDER BY create_time ASC, msg_uid ASC
                LIMIT ?
                """,
                (cid, ct, ct, uid, ctx_n),
            ).fetchall()
            item["context_before"] = [
                {
                    "time": dt.datetime.fromtimestamp(bct, TZ).strftime("%Y-%m-%d %H:%M:%S"),
                    "sender": bs,
                    "is_send": bool(bsend),
                    "text": bt,
                }
                for bct, bs, bsend, bt in reversed(before)
            ]
            item["context_after"] = [
                {
                    "time": dt.datetime.fromtimestamp(act, TZ).strftime("%Y-%m-%d %H:%M:%S"),
                    "sender": asd,
                    "is_send": bool(asend),
                    "text": at,
                }
                for act, asd, asend, at in after
            ]
        matches.append(item)

    coverage = get_index_coverage(conn)
    return {
        "status": "search_ok",
        "query": {
            "keyword": kw,
            "chat": chat.strip(),
            "sender": sender.strip(),
            "since": since.strip(),
            "until": until.strip(),
            "self_only": self_only,
            "exact": exact,
            "regex": regex,
            "limit": safe_limit,
            "context": ctx_n,
        },
        "coverage": coverage,
        "total_matches": total_matches,
        "returned": len(matches),
        "matches": matches,
    }


def format_search_markdown(res: Dict[str, Any]) -> str:
    cov = res["coverage"]
    q = res["query"]
    lines = [
        f"# 微信脱敏历史检索：`{q['keyword'] or q['chat'] or q['sender'] or q['since']}`",
        "",
        f"- 索引覆盖范围：`{cov['earliest_time'][:10] or '空'}` ~ `{cov['latest_time'][:10] or '空'}`"
        f"（共 **{cov['total_indexed_messages']}** 条，全历史补全：{'已执行' if cov['full_history_synced'] else '未执行，可运行 sync --all'}）",
        f"- 命中总数：**{res['total_matches']}** 条（本次展示 **{res['returned']}** 条）",
        "",
    ]
    for m in res["matches"]:
        kind = "群" if m["is_group"] else "私"
        lines.append(f"### [{kind}] {m['conversation_display']} · `{m['time']}`")
        for b in m.get("context_before", []):
            lines.append(f"  - `[前文 {b['time'][11:]}]` **{b['sender']}**：{b['text'].replace(chr(10), ' ')}")
        lines.append(f"- **命中 `{m['sender']}`**：{m['text'].replace(chr(10), ' ')}")
        for a in m.get("context_after", []):
            lines.append(f"  - `[下文 {a['time'][11:]}]` **{a['sender']}**：{a['text'].replace(chr(10), ' ')}")
        lines.append("")
    return "\n".join(lines)


def run_self_test() -> None:
    """Isolated synthetic test: redaction, 48h overlap, dedup, revision, atomic rollback, search."""
    s1, n1 = redact_text("验证码 839201，门锁密码：8849#，手机13800138000，测试小区9栋9901室")
    assert "[已脱敏:验证码]" in s1 and "[已脱敏:口令]" in s1 and "138****8000" in s1 and "[已脱敏:住址房号]" in s1 and n1 >= 4, s1

    with tempfile.TemporaryDirectory() as tmp:
        db = Path(tmp) / "state.sqlite3"
        conn = ensure_state_db(db)
        try:
            r1 = {
                "conversation_id": "wxid_a",
                "msg_uid": "srv:1001",
                "server_id": "1001",
                "create_time": 1700000000,
                "is_send": 1,
                "sender_id": "self",
                "sender_display": "我",
                "conversation_display": "测试同事",
                "is_group": 0,
                "local_type": 1,
                "content_hash": "h1",
                "safe_text": "原始消息 100% 匹配测试_tag",
                "redactions": 0,
            }
            c1 = apply_records_tx(conn, "run1", 1699990000, 1700001000, [r1], {"version": "4.2.1", "build": "270627"}, "r1.json")
            assert c1["new"] == 1 and c1["updated"] == 0 and get_watermark(conn) == 1700001000

            # 幂等重跑
            c2 = apply_records_tx(conn, "run2", 1699990000, 1700001000, [r1], {"version": "4.2.1", "build": "270627"}, "r2.json")
            assert c2["new"] == 0 and c2["duplicate"] == 1

            # 版本变更 + 迟到消息 + 历史全量标记
            r1_upd = dict(r1, content_hash="h2", safe_text="修订消息 算力订单 950 100%测试_tag")
            r2 = dict(r1, msg_uid="srv:1002", server_id="1002", create_time=1700002000, is_send=0, sender_id="wxid_a", sender_display="测试同事", content_hash="h3", safe_text="下周二开会确认")
            c3 = apply_records_tx(conn, "run3", 0, 1700003000, [r1_upd, r2], {"version": "4.2.1", "build": "270627"}, "r3.json", mark_full_history=True)
            assert c3["new"] == 1 and c3["updated"] == 1 and get_watermark(conn) == 1700003000

            # 关键词检索 + LIKE 特殊字符转义 + 上下文 + 覆盖度检测
            sr1 = search_messages(conn, "算力 950", context=1)
            assert sr1["total_matches"] == 1 and sr1["coverage"]["full_history_synced"] is True
            assert len(sr1["matches"][0]["context_after"]) == 1

            sr_esc = search_messages(conn, "100%测试_tag", exact=True)
            assert sr_esc["total_matches"] == 1
            sr_no_wildcard = search_messages(conn, "100X测试Ytag", exact=True)
            assert sr_no_wildcard["total_matches"] == 0

            # 事务失败原子回滚验证
            bad = dict(r1, msg_uid=None)  # type: ignore
            try:
                apply_records_tx(conn, "run_bad", 1700003000, 1700009000, [r2, bad], {"version": "4.2.1", "build": "270627"}, "bad.json")
                raise AssertionError("expected failure")
            except sqlite3.IntegrityError:
                pass
            assert get_watermark(conn) == 1700003000
        finally:
            conn.close()
    print(json.dumps({"status": "self_test_passed", "checks": ["redaction", "first_ingest", "idempotent_replay", "revision_update", "search_and_escape", "atomic_rollback"]}, ensure_ascii=False))


def run_doctor() -> Dict[str, Any]:
    """Check prerequisites from 0 to 1 using stdlib only (safe to share, leaks zero secrets)."""
    import subprocess

    build_info = read_wechat_build()
    node_bin = shutil.which("node")
    npm_bin = shutil.which("npm")
    if not node_bin:
        for cand in sorted((Path.home() / ".nvm/versions/node").glob("*/bin/node")):
            node_bin = str(cand)
            npm_bin = str(cand.parent / "npm") if (cand.parent / "npm").exists() else npm_bin

    weflow_bin = shutil.which("weflow-cli")
    if not weflow_bin:
        for cand in sorted((Path.home() / ".nvm/versions/node").glob("*/bin/weflow-cli")):
            weflow_bin = str(cand)

    try:
        scripts_dir = str(_resolve_weflow_scripts())
    except Exception:
        scripts_dir = ""

    venv_ready = False
    venv_deps: Dict[str, bool] = {"sqlcipher3": False, "zstandard": False, "cryptography": False}
    if WEFLOW_VENV_PY.exists():
        try:
            chk = subprocess.check_output(
                [
                    str(WEFLOW_VENV_PY),
                    "-c",
                    "import json, importlib.util as u; "
                    "print(json.dumps({m: bool(u.find_spec(m)) for m in ('sqlcipher3','zstandard','cryptography')}))",
                ],
                text=True,
                stderr=subprocess.DEVNULL,
                timeout=8,
            )
            venv_deps = json.loads(chk.strip())
            venv_ready = all(venv_deps.values())
        except Exception:
            pass

    cfg: Dict[str, Any] = {}
    has_config = CONFIG_PATH.exists()
    if has_config:
        try:
            cfg = json.loads(CONFIG_PATH.read_text(encoding="utf-8"))
        except Exception:
            cfg = {}
    has_nt_db = bool(cfg.get("ntDbPath") and os.path.isfile(str(cfg.get("ntDbPath"))))
    has_passphrase = bool(load_passphrase(cfg))
    has_keys_in_cfg = bool(cfg.get("ntKey") and cfg.get("ntSalt"))

    xwechat_root = Path("~/Library/Containers/com.tencent.xinWeChat/Data/Documents/xwechat_files").expanduser()
    account_dirs = [p for p in xwechat_root.glob("wxid_*") if p.is_dir()] if xwechat_root.exists() else []
    state_db_path = STATE_DIR / "state.sqlite3"
    state_initialized = state_db_path.exists()
    indexed_coverage: Optional[Dict[str, Any]] = None
    if state_initialized:
        try:
            sconn = sqlite3.connect(str(state_db_path))
            try:
                indexed_coverage = get_index_coverage(sconn)
            finally:
                sconn.close()
        except Exception:
            indexed_coverage = None

    if sys.platform != "darwin":
        next_action = "unsupported_os_requires_macos"
        commands = []
    elif not build_info["version"]:
        next_action = "install_and_login_wechat_4x"
        commands = []
    elif not node_bin or not npm_bin:
        next_action = "install_nodejs"
        commands = ["brew install node"]
    elif not weflow_bin or not scripts_dir:
        next_action = "install_weflow_cli"
        commands = ["npm install -g weflow-cli"]
    elif not venv_ready:
        next_action = "run_weflow_setup"
        commands = ["weflow-cli setup"]
    elif not has_config or not has_nt_db or (not has_passphrase and not has_keys_in_cfg):
        next_action = "configure_wechat_passphrase_and_init"
        commands = [
            "weflow-cli init --passphrase <64位hex口令>  # 已有口令时",
            "weflow-cli capture-passphrase && weflow-cli init  # 首次抓口令需按官方提示临时关开一次SIP",
        ]
    elif not state_initialized:
        next_action = "ready_for_first_sync"
        commands = [
            f"{WEFLOW_VENV_PY} {Path(__file__).resolve()} --self-test",
            f"{WEFLOW_VENV_PY} {Path(__file__).resolve()} sync --date {dt.datetime.now(TZ).strftime('%Y-%m-%d')}",
        ]
    else:
        next_action = "ready"
        commands = [f"{WEFLOW_VENV_PY} {Path(__file__).resolve()} sync --strict-build"]

    return {
        "platform": sys.platform,
        "arch": os.uname().machine,
        "python": sys.version.split()[0],
        "wechat_app": build_info,
        "wechat_account_dirs_count": len(account_dirs),
        "node_installed": bool(node_bin),
        "weflow_cli_installed": bool(weflow_bin and scripts_dir),
        "weflow_venv_ready": venv_ready,
        "weflow_venv_deps": venv_deps,
        "weflow_config_exists": has_config,
        "nt_db_readable_path": has_nt_db,
        "passphrase_or_keys_configured": bool(has_passphrase or has_keys_in_cfg),
        "state_db_initialized": state_initialized,
        "indexed_coverage": indexed_coverage,
        "next_action": next_action,
        "recommended_commands": commands,
    }


def main() -> None:
    parser = argparse.ArgumentParser(description="轻量微信增量安全提取与全历史检索管线")
    parser.add_argument("--self-test", action="store_true", help="运行隔离合成回归与脱敏校验")
    sub = parser.add_subparsers(dest="cmd")

    sub.add_parser("doctor", help="体检从 0 到 1 所需环境与凭证状态（纯标准库，不泄密）")

    p_sync = sub.add_parser("sync", help="执行增量、指定日期范围或全历史回填提取并更新安全视图")
    p_sync.add_argument("--date", type=str, default="", help="目标日期 YYYY-MM-DD（默认今日）")
    p_sync.add_argument("--since", type=str, default="", help="起始日期 YYYY-MM-DD 或 Unix 秒（覆盖默认水位回看）")
    p_sync.add_argument("--until", type=str, default="", help="截止日期 YYYY-MM-DD 或 Unix 秒")
    p_sync.add_argument("--all", action="store_true", help="一次性同步全量历史消息入库以支持全历史关键词检索")
    p_sync.add_argument("--strict-build", action="store_true", help="微信构建号未登记时直接拦截退出")
    p_sync.add_argument("--no-phone-mask", action="store_true", help="不对 11 位手机号做中间四位打码")

    p_dig = sub.add_parser("digest", help="从本地已入库状态生成指定日期安全摘要")
    p_dig.add_argument("--date", type=str, default=dt.datetime.now(TZ).strftime("%Y-%m-%d"))

    p_srch = sub.add_parser("search", help="在本地脱敏索引中检索全历史微信记录（纯标准库，毫秒级）")
    p_srch.add_argument("keyword", nargs="?", default="", help="搜索关键词（空格分隔默认按 AND 匹配）")
    p_srch.add_argument("--chat", type=str, default="", help="按会话/群名或 ID 过滤")
    p_srch.add_argument("--sender", type=str, default="", help="按发送人显示名或 ID 过滤")
    p_srch.add_argument("--since", type=str, default="", help="起始日期 YYYY-MM-DD 或 Unix 秒")
    p_srch.add_argument("--until", type=str, default="", help="截止日期 YYYY-MM-DD 或 Unix 秒")
    p_srch.add_argument("--self-only", action="store_true", help="只看我发送的消息")
    p_srch.add_argument("--exact", action="store_true", help="按完整字面短语匹配（不拆空格）")
    p_srch.add_argument("--regex", action="store_true", help="按正则表达式匹配（忽略大小写）")
    p_srch.add_argument("--asc", action="store_true", help="按时间升序返回（默认最新在前）")
    p_srch.add_argument("--limit", type=int, default=30, help="最多返回条数（默认 30，上限 500）")
    p_srch.add_argument("--context", type=int, default=0, help="每条命中附带同会话前后 N 条上下文")
    p_srch.add_argument("--md", action="store_true", help="输出人类可读的 Markdown 而非 JSON")

    args = parser.parse_args()
    if args.self_test:
        run_self_test()
        return

    if args.cmd == "doctor":
        print(json.dumps(run_doctor(), ensure_ascii=False, indent=2))
        return

    if args.cmd == "sync":
        try:
            import sqlcipher3  # type: ignore  # noqa: F401
        except ImportError:
            if WEFLOW_VENV_PY.exists() and Path(sys.executable).resolve() != WEFLOW_VENV_PY.resolve():
                os.execv(str(WEFLOW_VENV_PY), [str(WEFLOW_VENV_PY), __file__, *sys.argv[1:]])

    if not args.cmd:
        parser.print_help()
        return

    db_path = STATE_DIR / "state.sqlite3"
    conn = ensure_state_db(db_path)
    try:
        if args.cmd == "digest":
            digest = build_daily_digest(conn, args.date)
            jpath, mpath = write_digest_files(digest, STATE_DIR)
            print(json.dumps({
                "status": "digest_ready",
                "date": args.date,
                "active_sessions": digest["active_sessions"],
                "sent_sessions": digest["sent_sessions"],
                "total_sent": digest["total_sent"],
                "total_messages": digest["total_messages"],
                "unreplied_direct_count": len(digest["unreplied_direct"]),
                "json_path": str(jpath),
                "md_path": str(mpath),
            }, ensure_ascii=False, indent=2))
            return

        if args.cmd == "search":
            res = search_messages(
                conn,
                args.keyword,
                chat=args.chat,
                sender=args.sender,
                since=args.since,
                until=args.until,
                self_only=args.self_only,
                exact=args.exact,
                regex=args.regex,
                asc=args.asc,
                limit=args.limit,
                context=args.context,
            )
            if args.md:
                print(format_search_markdown(res))
            else:
                print(json.dumps(res, ensure_ascii=False, indent=2))
            return

        now_ts = int(dt.datetime.now(TZ).timestamp())
        target_date = args.date or dt.datetime.now(TZ).strftime("%Y-%m-%d")
        wm = get_watermark(conn)

        if args.all:
            since_ts = 0
        elif args.since:
            since_ts = _parse_ts_bound(args.since, end_of_day=False)
        elif args.date:
            d_s = dt.date.fromisoformat(args.date)
            since_ts = max(0, int(dt.datetime(d_s.year, d_s.month, d_s.day, 0, 0, 0, tzinfo=TZ).timestamp()) - OVERLAP_SECONDS)
        else:
            since_ts = max(0, (wm - OVERLAP_SECONDS) if wm else (now_ts - OVERLAP_SECONDS))

        if args.until:
            until_ts = min(now_ts, _parse_ts_bound(args.until, end_of_day=True))
        elif args.date and args.date < dt.datetime.now(TZ).strftime("%Y-%m-%d") and not args.all:
            d_u = dt.date.fromisoformat(args.date)
            until_ts = int(dt.datetime(d_u.year, d_u.month, d_u.day, 23, 59, 59, tzinfo=TZ).timestamp())
        else:
            until_ts = now_ts

        if not args.all and not args.since and until_ts - since_ts > MAX_WINDOW_SECONDS:
            since_ts = until_ts - MAX_WINDOW_SECONDS

        run_id = dt.datetime.now(TZ).strftime("%Y%m%d-%H%M%S")
        runs_dir = STATE_DIR / "runs" / run_id
        runs_dir.mkdir(parents=True, exist_ok=True)
        os.chmod(runs_dir, 0o700)
        receipt_path = runs_dir / "receipt.json"

        build_info, records, warnings = extract_live_records(
            since_ts, until_ts, strict_build=args.strict_build, mask_phone=not args.no_phone_mask
        )
        advance_wm = args.all or (not args.date) or (args.date == dt.datetime.now(TZ).strftime("%Y-%m-%d"))
        counts = apply_records_tx(
            conn,
            run_id,
            since_ts,
            until_ts,
            records,
            build_info,
            str(receipt_path),
            advance_watermark=advance_wm,
            mark_full_history=bool(args.all),
        )
        digest = build_daily_digest(conn, target_date)
        jpath, mpath = write_digest_files(digest, STATE_DIR)

        receipt = {
            "status": "complete",
            "run_id": run_id,
            "wechat_build": build_info,
            "window": {
                "since_ts": since_ts,
                "until_ts": until_ts,
                "since": dt.datetime.fromtimestamp(since_ts, TZ).isoformat(),
                "until": dt.datetime.fromtimestamp(until_ts, TZ).isoformat(),
            },
            "counts": counts,
            "warnings": warnings,
            "digest_summary": {
                "date": target_date,
                "active_sessions": digest["active_sessions"],
                "sent_sessions": digest["sent_sessions"],
                "total_sent": digest["total_sent"],
                "total_messages": digest["total_messages"],
                "unreplied_direct_count": len(digest["unreplied_direct"]),
                "safe_json": str(jpath),
                "safe_md": str(mpath),
            },
        }
        receipt_path.write_text(json.dumps(receipt, ensure_ascii=False, indent=2), encoding="utf-8")
        os.chmod(receipt_path, 0o600)
        print(json.dumps(receipt, ensure_ascii=False, indent=2))
    finally:
        conn.close()


if __name__ == "__main__":
    main()
