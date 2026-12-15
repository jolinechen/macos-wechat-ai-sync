# macos-wechat-ai-sync

> **Turn your macOS WeChat 4.x local chat history into a fast, zero-miss, redacted daily digest for any AI Agent.**  
> **让 AI 安全、不遗漏、秒级读取你的 macOS 微信 4.x 当日聊天记录（Agent Skill + 增量提取管线）。**

`macos-wechat-ai-sync` is an **Agent Skill** built on top of [`zhuobichen/weflow-cli`](https://github.com/zhuobichen/weflow-cli). It solves four common pain points when connecting AI assistants (Codex, Antigravity, Claude Code, WorkBuddy, etc.) to macOS WeChat for daily reviews or follow-up tracking:

1. **Zero missed contacts or unnamed groups**: Bypasses `weflow-cli sessions` cache truncation by scanning every `Msg_<md5>` table across all message shards via `Name2Id`, plus `contact` / `stranger` / `chatroom_member` name resolution.
2. **Automatic forwarded-chat expansion**: Expands `[聊天记录]` (`apptype=19`) merged forwards instead of leaving blank placeholders.
3. **1–3s incremental sync with 48h overlap & atomic SQLite state**: Tracks per-message `content_hash` revisions and idempotent watermarks so delayed syncs or edits never duplicate or get lost.
4. **Build-number gate & pre-LLM redaction**: Verifies `/Applications/WeChat.app` version/build before trusting table schemas, and masks passcodes, OTPs, ID/bank cards, residential room details, and secret URL parameters **before** writing `*.safe.md` / `*.safe.json` for AI consumption.

---

## 怎么用（给其他人 / 零基础用户的两种接入方式） / Quick Start

### 方式一：自己装好 Skill（适合会用终端或已有 Skills 目录的用户）

```bash
# 克隆到本地任意 Agent Skills 目录（如 ~/.agents/skills、~/.codex/skills、~/.claude/skills、~/.workbuddy/skills）
git clone https://github.com/jolinechen/macos-wechat-ai-sync.git ~/.agents/skills/macos-wechat-ai-sync
```

装好后直接对你的 AI 说：

> 帮我运行 `macos-wechat-ai-sync`：先执行 `python3 scripts/wechat_daily_extract.py doctor` 诊断本机环境，缺依赖就按 `SKILL.md` 帮我装齐并通过 `--self-test`，完成后帮我提取并总结今天的微信脱敏日摘要（`*.safe.md`）。

---

### 方式二：完全不懂代码，直接把这句话连同仓库链接发给你的 AI

不用自己建目录或敲命令，打开你的 AI Agent（Codex / Antigravity / Claude Code / WorkBuddy），**直接复制下面整段发给它即可**：

> 帮我查看并配置 `https://github.com/jolinechen/macos-wechat-ai-sync` 这个 Skill：  
> 1. 先拉取或克隆仓库并读取里面的 `SKILL.md`，严格遵守安全红线（只读、不泄露口令、只看脱敏视图）；  
> 2. 运行 `python3 scripts/wechat_daily_extract.py doctor` 诊断我的 Mac 环境，按提示帮我补全 `weflow-cli` 依赖并通过 `--self-test` 验收；  
> 3. 到需要我输入微信解密口令或操作微信的那一步停下来提示我；  
> 4. 配置完成后帮我拉取并总结今天的微信脱敏日摘要。

<details>
<summary>English Zero-Install Prompt (Click to expand)</summary>

> Please inspect and set up `https://github.com/jolinechen/macos-wechat-ai-sync`: read `SKILL.md`, follow all safety boundaries strictly, run `python3 scripts/wechat_daily_extract.py doctor` to diagnose my Mac environment, install missing `weflow-cli` dependencies, pass `--self-test`, and pause whenever you need my WeChat passphrase or login action. Once ready, generate and summarize today's redacted WeChat digest (`*.safe.md`).

</details>

---

## Important Note Before You Start (macOS SIP & Passphrase)

Read this honestly upfront before installing:

- **All dependency setup & daily sync are automated (~2–3 minutes)** once you have Node.js and WeChat 4.x desktop installed.
- **One-time macOS key prerequisite**: WeChat 4.x encrypts local SQLite databases with SQLCipher 4 and protects process memory via Hardened Runtime. To extract your WeChat 64-char hex passphrase on a brand-new Mac via `weflow-cli capture-passphrase`, macOS requires **you** to temporarily disable SIP (`csrutil disable` in Recovery Mode) during capture and re-enable it immediately (`csrutil enable`) afterward.
  - If you already extracted your 64-char passphrase earlier (e.g., stored in `~/.wcdb-key-tool/wechat-passphrase.json` or `$WEFLOW_PASSPHRASE`), no SIP toggle is needed—setup finishes in ~10 seconds.
  - **Multi-account tip**: Each WeChat account has its own passphrase. Without the second account's passphrase, you can simply forward (`合并转发`) group messages to your main account and this pipeline will expand them cleanly.

---

## Repository Structure

```text
macos-wechat-ai-sync/
├── SKILL.md                          # Agent Skill entrypoint (triggers, safety rules, 0-to-1 workflow)
├── README.md                         # Human & AI overview
├── scripts/
│   └── wechat_daily_extract.py       # Single-file stdlib doctor + self-test + incremental extractor
├── .gitignore                        # Guards against committing local DBs, keys, or daily_state
└── LICENSE                           # MIT
```

## Main Commands

```bash
# 0. Diagnose environment from scratch (pure Python stdlib, leaks zero secrets)
python3 scripts/wechat_daily_extract.py doctor

# 1. Run isolated synthetic regression tests (no live WeChat DB touched)
python3 scripts/wechat_daily_extract.py --self-test

# 2. Sync & export today's redacted digest (auto-switches into ~/.weflow-cli/venv)
python3 scripts/wechat_daily_extract.py sync --date "$(date +%F)" --strict-build

# 3. Backfill / inspect a specific date window (max 7 days per call)
python3 scripts/wechat_daily_extract.py sync --since 2026-12-10 --until 2026-12-15 --strict-build
```

Outputs are stored locally under `~/.weflow-cli/daily_state/` (`0700` permissions):
- `exports/YYYY-MM-DD.safe.md` — Markdown digest grouped by conversation + unreplied direct messages
- `exports/YYYY-MM-DD.safe.json` — Structured JSON for downstream workflows
- `state.sqlite3` & `runs/<run_id>/receipt.json` — Incremental watermarks, message revisions, and run receipts

## Credits

- Built on top of [`zhuobichen/weflow-cli`](https://github.com/zhuobichen/weflow-cli) for macOS WeChat 4.x SQLCipher decryption (`nt_decrypt` / `nt_common`).

## License

MIT — see [LICENSE](LICENSE).
