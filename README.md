# macos-wechat-ai-sync

**Read-only, redacted daily sync & full-history keyword search for macOS WeChat 4.x — built for AI assistants.**  
面向 AI 助手的 macOS 微信 4.x **只读脱敏日同步 + 全历史关键词检索**工具与 Agent Skill。

[中文文档](#中文文档) | [English](#english)

---

<a id="中文文档"></a>

## 中文文档

### 核心功能

让 Claude Code、Codex、Antigravity、WorkBuddy 等本地 AI 助手，在不碰微信原始进程、不向大模型暴露隐私明文的前提下，拥有稳定读取你本地微信记录的三大能力：

1. **每日微信拉取与日摘要生成（`sync` / `digest`）**
   - 自动导出 `YYYY-MM-DD.safe.md`（按本人发言次数排序的会话清单 + `待核对单聊来信`）与 `.safe.json`，可直接接入每日复盘和待办梳理。
2. **全历史关键词与上下文检索（`sync --all` / `search`）**
   - 支持一次性把本机全量历史消息脱敏建库，后续用 `search` 按关键词、会话名、发送人、起止日期和前后上下文毫秒级检索，再也不用从长聊天里手动翻记录。
3. **从 0 到 1 环境体检与合规引导（`doctor` / `--self-test`）**
   - 自带纯标准库环境检查器与合成测试，把 macOS 微信 4.x 所需的 `Node.js`、`weflow-cli`、Python 虚拟环境和 64 位解密口令一步步拆清楚，缺哪步提示哪步。

### 核心亮点

- **一次全量回填，日常维持 1 秒级真增量**：日常 `sync` 只回看最近 48 小时窗口并与本地 SQLite 比对 `content_hash`，不重复全盘解密（本机实测：全库 32.8 万+条历史回填一次约 7.9 秒，日常增量同步约 1.0 秒，全历史关键词检索约 0.12 秒，且直接运行在系统 `sqlite3` 上无需再次解密）。
- **新加好友与未命名新群零遗漏**：跳过易漏新会话的 `sessions` 缓存表，直接从每个分片库的 `Name2Id` 全表扫描，并联合 `contact`、`stranger`、`chat_room` 还原好友备注、陌生人昵称和群名。
- **合并转发记录自动展开**：自动解析微信 `apptype=19` 的合并转发 XML（`<recorditem>/<dataitem>`），展开多条内嵌对话而不是只留下一句 `[聊天记录]`。
- **前置规则脱敏与隔离存储**：验证码、门锁/登录口令、身份证号、银行卡号、手机号中间四位、具体楼栋门牌及敏感 URL 参数，在写入本地状态库前统一替换为 `[已脱敏:...]` 占位符；所有产物隔离存放在 `0700` 权限目录 `~/.weflow-cli/daily_state/`。
- **构建门禁与合成回归校验**：读取 `WeChat.app` 版本与构建号并校验核心消息表字段，防止微信自动升级后静默漏采或字段错位。

### 典型应用场景

- **每日工作与生活复盘**：晚上用 AI 一键生成当天微信脱敏摘要，自动梳理“今天我主动推动了什么、群里同步了什么、有哪些单聊最后停在对方话上待回复”。
- **跨月/跨年项目线索与承诺回溯**：遇到要核对历史报价、客户反馈或某个人的原话时，直接让 AI 调 `search "关键词" --chat 群名 --context 2`，秒级定位当时上下文。
- **多微信账号轻量化整合**：暂时只有主号配置了解密口令时，用小号把需要汇总的群聊「合并转发」给主号，工具会自动展开并纳入当天复盘。
- **接入个人知识库 / 自动化工作流**：用稳定输出的 `.safe.md` 和 `.safe.json` 对接 Obsidian 日记、飞书日程或本地脚本，不用手工复制粘贴聊天记录。

### 怎么用（两种接入方式）

#### 方式一：给自己的 AI 助手安装为 Skill（推荐）

将本仓库克隆到你的本地 Skill 目录，之后直接和 AI 说“帮我配置微信记录读取 / 复盘今天微信 / 查下微信里聊过 XX 的记录”：

```bash
git clone https://github.com/jolinechen/macos-wechat-ai-sync.git ~/.agents/skills/macos-wechat-ai-sync
# 如果是 Codex / WorkBuddy 等其他客户端，可按对应目录软链接一份，例如：
# ln -s ~/.agents/skills/macos-wechat-ai-sync ~/.codex/skills/macos-wechat-ai-sync
```

#### 方式二：直接把 GitHub 链接发给任意 AI Agent

如果暂时不想手动安装，直接把仓库地址和下面这段话发给你的 Agent：

> 请读取 `https://github.com/jolinechen/macos-wechat-ai-sync` 的 `SKILL.md` 和 `scripts/wechat_daily_extract.py`：  
> 1. 不要改动微信原文件，也不要自己替我操作 macOS SIP；  
> 2. 运行 `python3 scripts/wechat_daily_extract.py doctor` 诊断我的 Mac 环境，按提示帮我补全 `weflow-cli` 依赖并通过 `--self-test` 验收；  
> 3. 到需要我输入微信解密口令或操作微信的那一步停下来提示我；  
> 4. 配置完成后帮我初始化微信历史索引并拉取今天的脱敏日摘要。

### 上手前必读（macOS SIP 与口令说明）

安装前请先了解清楚这唯一一次的本机前提：

- **依赖安装与每日同步全程自动化（约 2–3 分钟）**，前提是你的 Mac 已装好 Node.js 和微信桌面端 4.x。
- **唯一需要用户本人操作一次的步骤（获取 64 位口令）**：macOS 微信 4.x 使用 SQLCipher 4 加密本地库，并开启了 Hardened Runtime 内存保护。在全新 Mac 上通过 `weflow-cli capture-passphrase` 首次抓取口令时，需要**用户本人**在恢复模式临时执行一次 `csrutil disable`，抓到口令后立刻执行 `csrutil enable` 恢复系统安全保护。
  - 如果你此前已经在其他工具或设备上获取过该账号的 64 位 hex 口令（如存放在 `~/.wcdb-key-tool/wechat-passphrase.json` 或 `$WEFLOW_PASSPHRASE`），则**无需开关 SIP**，约 10 秒即可完成初始化。
  - **多微信提示**：每个微信账号各自独立加密。仅主号已配置口令时，小号聊天可直接通过「合并转发」发给主号展开。

### 常用命令与本地产出

```bash
# 0. 纯标准库环境体检（含本地索引时间范围统计，不泄露密钥）
python3 scripts/wechat_daily_extract.py doctor

# 1. 运行隔离合成回归测试（不触碰真实微信数据库）
python3 scripts/wechat_daily_extract.py --self-test

# 2. 【首次推荐】一次性同步全量历史消息到本地脱敏索引（约数秒，解除 7 天窗口限制）
python3 scripts/wechat_daily_extract.py sync --all --strict-build

# 3. 日常增量同步并导出今日脱敏摘要（自动回看 48 小时，约 1 秒）
python3 scripts/wechat_daily_extract.py sync --date "$(date +%F)" --strict-build

# 4. 补采指定日期区间
python3 scripts/wechat_daily_extract.py sync --since 2026-12-10 --until 2026-12-15 --strict-build

# 5. 全历史关键词检索（纯标准库只读检索 state.sqlite3，支持会话、发送人、日期与上下文）
python3 scripts/wechat_daily_extract.py search "关键词" --limit 20
python3 scripts/wechat_daily_extract.py search "报价 项目A" --chat "客户群" --since 2026-09-01 --context 2 --md
```

所有运行状态与脱敏产物均存放在受限目录 `~/.weflow-cli/daily_state/`（权限 `0700`）：
- `exports/YYYY-MM-DD.safe.md`：按本人发言降序分组的脱敏日摘要（自动过滤服务号，突出单聊未回线索）
- `exports/YYYY-MM-DD.safe.json`：结构化安全 JSON，方便下游工作流调用
- `state.sqlite3` & `runs/<run_id>/receipt.json`：增量水位、全历史脱敏索引、修订版本号与审计回执

### 仓库结构与致谢

```text
macos-wechat-ai-sync/
├── SKILL.md                          # Agent Skill 标准入口（触发说明、安全红线、0-to-1 与检索协议）
├── README.md                         # 中英双语说明文档
├── scripts/
│   └── wechat_daily_extract.py       # 单文件：体检 + 合成自检 + 脱敏增量/全量提取 + 历史检索
├── .gitignore                        # 拦截本地数据库、口令与 daily_state 缓存
└── LICENSE                           # MIT 开源协议
```

- 底层解密能力基于开源项目 [`zhuobichen/weflow-cli`](https://github.com/zhuobichen/weflow-cli)（`nt_decrypt` / `nt_common`），特此致谢。
- 开源协议：[MIT License](LICENSE)。

---

<a id="english"></a>

## English

### Core Capabilities

Give local AI coding assistants (Claude Code, Codex, Antigravity, WorkBuddy, etc.) reliable, read-only access to your macOS WeChat 4.x chats—without ever exposing raw secrets or touching WeChat binaries:

1. **Daily Redacted Sync & Digest (`sync` / `digest`)**
   - Exports `YYYY-MM-DD.safe.md` (conversations ordered by your participation + unreplied direct messages) and `.safe.json` for daily reviews and action-item tracking.
2. **Full-History Keyword & Context Search (`sync --all` / `search`)**
   - One-time full-history backfill into the redacted local index, followed by fast `search` across keywords, conversation/group names, senders, date ranges, and surrounding context lines.
3. **Zero-to-One Environment Diagnostics (`doctor` / `--self-test`)**
   - Stdlib-only diagnostics that check `Node.js`, `weflow-cli`, Python venv packages, and WeChat passphrase readiness, telling you (or your agent) the exact next command to run.

### Key Highlights

- **One-time backfill, ~1s daily incremental sync**: Routine `sync` scans only a 48-hour overlap window against the SQLite watermark and `content_hash` revisions instead of re-decrypting all history every run (observed on an Apple Silicon Mac: ~7.9s once to backfill 328k+ historical messages, ~1.0s for daily incremental sync, and ~0.12s for keyword search using stdlib `sqlite3`).
- **Zero missed new friends or unnamed groups**: Bypasses WeChat's incomplete `sessions` cache and scans every `Name2Id` / `Msg_*` shard directly, joining `contact`, `stranger`, and `chat_room` tables for complete display names.
- **Merged-forward chat expansion**: Automatically decompresses and expands `apptype=19` forwarded XML (`<recorditem>/<dataitem>`) instead of leaving `[聊天记录]` placeholders.
- **Pre-storage rule redaction & isolation**: OTPs, lock/login passwords, national IDs, bank cards, middle digits of phone numbers, apartment numbers, and URL secret tokens are masked before touching disk; all artifacts live in `0700` `~/.weflow-cli/daily_state/`.
- **Build-gate verification & isolated self-test**: Validates `WeChat.app` version/build numbers and required shard columns before writing, plus an isolated synthetic regression suite (`--self-test`).

### Common Use Cases

- **Daily work & personal wrap-up**: Summarize everything you initiated, confirmed in group chats, and still owe a reply on—with bots and official accounts filtered out.
- **Cross-quarter lookup for commitments & contacts**: Run `search "quote clientA" --since 2026-06-01 --context 2` to pinpoint past agreements and context in milliseconds.
- **Lightweight multi-account aggregation**: When a secondary WeChat account does not have its passphrase captured yet, merge-forward target threads to your main account and let the parser expand them cleanly.
- **Feed personal AI knowledge bases**: Consume `.safe.md` / `.safe.json` in Obsidian, scheduling bots, or daily-review workflows without manual copy-paste.

### Quick Start (Two Ways)

#### Option 1: Install as a Local Agent Skill (Recommended)

Clone this repository into your agent skills directory, then ask your AI assistant to set up WeChat sync, summarize today, or search past chats:

```bash
git clone https://github.com/jolinechen/macos-wechat-ai-sync.git ~/.agents/skills/macos-wechat-ai-sync
# Optionally symlink into other agent skill folders (e.g., Codex / WorkBuddy):
# ln -s ~/.agents/skills/macos-wechat-ai-sync ~/.codex/skills/macos-wechat-ai-sync
```

#### Option 2: Paste the GitHub URL to Any AI Agent

Send your assistant the repo URL along with this prompt:

> Read `SKILL.md` and `scripts/wechat_daily_extract.py` from `https://github.com/jolinechen/macos-wechat-ai-sync`:  
> 1. Never modify WeChat's files or alter macOS SIP yourself.  
> 2. Run `python3 scripts/wechat_daily_extract.py doctor`, help me install any missing `weflow-cli` prerequisites, and pass `--self-test`.  
> 3. Pause and ask me when my WeChat passphrase or WeChat action is required.  
> 4. Once configured, backfill my local redacted index (`sync --all`) and generate today's redacted digest.

### Important Note Before You Start (macOS SIP & Passphrase)

- **Dependency setup & daily sync are automated (~2–3 minutes)** once Node.js and WeChat 4.x desktop are installed.
- **One-time macOS key prerequisite**: WeChat 4.x encrypts local SQLite databases with SQLCipher 4 and protects process memory via Hardened Runtime. Extracting your 64-char hex passphrase on a brand-new Mac via `weflow-cli capture-passphrase` requires **the user** to temporarily run `csrutil disable` in Recovery Mode during capture and immediately restore `csrutil enable` afterward.
  - If you already extracted your 64-char passphrase earlier (stored in `~/.wcdb-key-tool/wechat-passphrase.json` or `$WEFLOW_PASSPHRASE`), no SIP toggle is needed—setup completes in ~10 seconds.
  - **Multi-account tip**: Each WeChat account has its own passphrase. To inspect threads from a secondary account without its passphrase, merge-forward (`合并转发`) those messages to your main account.

### Main Commands & Outputs

```bash
# 0. Diagnose environment & local index coverage (pure stdlib, leaks zero secrets)
python3 scripts/wechat_daily_extract.py doctor

# 1. Run isolated synthetic regression tests (no live WeChat DB touched)
python3 scripts/wechat_daily_extract.py --self-test

# 2. [Recommended once] Backfill full chat history into local redacted index
python3 scripts/wechat_daily_extract.py sync --all --strict-build

# 3. Daily incremental sync & digest (48h overlap window, ~1s)
python3 scripts/wechat_daily_extract.py sync --date "$(date +%F)" --strict-build

# 4. Backfill a specific date window
python3 scripts/wechat_daily_extract.py sync --since 2026-12-10 --until 2026-12-15 --strict-build

# 5. Fast full-history keyword search (pure stdlib SQLite query on redacted index)
python3 scripts/wechat_daily_extract.py search "keyword" --limit 20
python3 scripts/wechat_daily_extract.py search "quote projectA" --chat "Client Group" --since 2026-09-01 --context 2 --md
```

Outputs are stored locally under `~/.weflow-cli/daily_state/` (`0700` permissions):
- `exports/YYYY-MM-DD.safe.md` — Markdown digest grouped by conversation + unreplied direct messages
- `exports/YYYY-MM-DD.safe.json` — Structured JSON for downstream workflows
- `state.sqlite3` & `runs/<run_id>/receipt.json` — Incremental watermarks, redacted full-history index, message revisions, and run receipts

### Repository Structure & Credits

```text
macos-wechat-ai-sync/
├── SKILL.md                          # Agent Skill entrypoint (triggers, safety rules, 0-to-1 & search protocol)
├── README.md                         # Bilingual documentation (中文 + English)
├── scripts/
│   └── wechat_daily_extract.py       # Single-file doctor + self-test + sync/backfill + history search
├── .gitignore                        # Guards against committing local DBs, keys, or daily_state
└── LICENSE                           # MIT
```

- Built on top of [`zhuobichen/weflow-cli`](https://github.com/zhuobichen/weflow-cli) for macOS WeChat 4.x SQLCipher decryption (`nt_decrypt` / `nt_common`).
- License: [MIT](LICENSE).
