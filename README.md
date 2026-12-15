# macos-wechat-ai-sync

> **Turn your macOS WeChat 4.x local chat history into a fast, zero-miss, redacted daily digest for any AI Agent.**  
> **让 AI 安全、不遗漏、秒级读取你的 macOS 微信 4.x 当日聊天记录（Agent Skill + 增量提取管线）。**

`macos-wechat-ai-sync` is an **Agent Skill** built on top of [`zhuobichen/weflow-cli`](https://github.com/zhuobichen/weflow-cli). It solves four common pain points when connecting AI assistants (Codex, Antigravity, Claude Code, WorkBuddy, etc.) to macOS WeChat for daily reviews or follow-up tracking:

1. **Zero missed contacts or unnamed groups**: Bypasses `weflow-cli sessions` cache truncation by scanning every `Msg_<md5>` table across all message shards via `Name2Id`, plus `contact` / `stranger` / `chatroom_member` name resolution.
2. **Automatic forwarded-chat expansion**: Expands `[聊天记录]` (`apptype=19`) merged forwards instead of leaving blank placeholders.
3. **1–3s incremental sync with 48h overlap & atomic SQLite state**: Tracks per-message `content_hash` revisions and idempotent watermarks so delayed syncs or edits never duplicate or get lost.
4. **Build-number gate & pre-LLM redaction**: Verifies `/Applications/WeChat.app` version/build before trusting table schemas, and masks passcodes, OTPs, ID/bank cards, residential room details, and secret URL parameters **before** writing `*.safe.md` / `*.safe.json` for AI consumption.

---

## Quick Start for Any AI Agent

### Option A — Install as an Agent Skill

```bash
# Clone into your local skills directory (examples: ~/.agents/skills, ~/.codex/skills, ~/.claude/skills)
git clone https://github.com/jolinechen/macos-wechat-ai-sync.git ~/.agents/skills/macos-wechat-ai-sync
```

Then tell your AI Agent:

> Read `SKILL.md` in `macos-wechat-ai-sync`. Run `python3 scripts/wechat_daily_extract.py doctor` first, help me install any missing prerequisites (`weflow-cli` / venv), pass `--self-test`, and summarize today's redacted WeChat digest (`*.safe.md`).

### Option B — Zero-Install Prompt

Paste this GitHub repo link to Codex / Claude Code / Antigravity / WorkBuddy and ask it to follow `SKILL.md` from Step 0.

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
