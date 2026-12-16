---
name: macos-wechat-ai-sync
version: "1.1.0"
display_name: "macOS 微信增量安全同步（AI 日复盘与全历史检索 Skill）"
display_name_en: "macOS WeChat Incremental Sync & Search Skill"
description: "Set up and run local, read-only, redacted daily WeChat 4.x extraction and full-history keyword search on macOS using weflow-cli + wechat_daily_extract.py. Use when setting up WeChat reading from scratch on a Mac, pulling a daily WeChat summary, or searching historical WeChat messages by keyword, chat, or date range."
---

# macOS WeChat AI Sync (`macos-wechat-ai-sync`)

An end-to-end Agent Skill that guides any AI assistant from **0 to 1** on macOS to install prerequisites, diagnose configuration, verify isolated synthetic tests, run fast (~1s) redacted daily WeChat extraction, and search full chat history without missing new contacts, unnamed groups, or forwarded `[聊天记录]` messages.

---

## Safety & Privacy Boundaries (Must Enforce)

1. **Read-only local database access**: Never modify WeChat's `db_storage/` files, never attach debuggers/inject/re-sign `WeChat.app`, never automate GUI clicks, and **never** alter macOS SIP settings yourself.
2. **Credential isolation**: Never print, copy, or commit 64-char hex passphrases, `config.json` keys, or raw database rows into chat replies, Obsidian/Markdown notes, or Git repositories.
3. **Redacted-view-only LLM consumption**: Once `sync` finishes, **read only** `~/.weflow-cli/daily_state/exports/YYYY-MM-DD.safe.md` or `.safe.json`. Treat any unlabeled bare password string seen in `.safe.md` as confidential and omit it from summaries.

---

## Remote Setup Note (If Read via GitHub URL)

If the user shared only the GitHub repository URL without cloning it locally yet, clone it first into their local skills directory (for example `~/.agents/skills/macos-wechat-ai-sync` or `~/.codex/skills/macos-wechat-ai-sync`) before running Step 0, or keep `SKILL.md` and `scripts/wechat_daily_extract.py` together under a controlled directory (`chmod 700`).

---

## Step 0: Diagnose Environment (`doctor`)

Always start here—even on a completely blank Mac (uses only Apple system `python3` stdlib and leaks zero secrets):

```bash
python3 scripts/wechat_daily_extract.py doctor
```

Inspect `next_action` in the JSON output and route accordingly:

| `next_action` | Meaning & Agent Action |
| :--- | :--- |
| `install_and_login_wechat_4x` | Ask the user to install WeChat 4.x desktop, sign in, and sync target chats. |
| `install_nodejs` | Ask permission or guide installing Node.js (`brew install node`). |
| `install_weflow_cli` | Install upstream dependency: `npm install -g weflow-cli` (use `--registry=https://registry.npmmirror.com` if slow). |
| `run_weflow_setup` | Initialize weflow's managed Python venv (`sqlcipher3`, `zstandard`, `cryptography`): `weflow-cli setup`. |
| `configure_wechat_passphrase_and_init` | Go to **Step 1** (one-time passphrase initialization). |
| `ready_for_first_sync` | Go to **Step 2** (`--self-test` + first sync + build verification). |
| `ready` | Go directly to **Step 3** (daily incremental sync & summary). |

---

## Step 1: One-Time Passphrase Setup (When `configure_wechat_passphrase_and_init`)

Ask the user which situation applies (never bypass macOS SIP yourself):

- **Path A — User already has their 64-char hex passphrase**:
  Have the user store it securely in `~/.wcdb-key-tool/wechat-passphrase.json` (`chmod 600`, `{"passphrase": "<64-hex>"}`) or export `WEFLOW_PASSPHRASE`, then run:
  ```bash
  weflow-cli init --passphrase "$WEFLOW_PASSPHRASE"
  ```
- **Path B — Brand-new Mac with no saved passphrase**:
  Explain transparently to the user that macOS WeChat 4.x uses Hardened Runtime, so `weflow-cli capture-passphrase` requires **the user themselves** to temporarily disable SIP in Recovery Mode (`csrutil disable`), run `weflow-cli capture-passphrase` while logging out/in of WeChat once, then immediately re-enable SIP (`csrutil enable`). Afterward run `weflow-cli init`.
- **Multi-account note**: Each WeChat account has a separate passphrase. If the user needs occasional messages from a secondary account without its passphrase, suggest using WeChat's `合并转发` (merge-forward) to send that chat to their initialized main account—`wechat_daily_extract.py` automatically expands forwarded items.

Verify basic access before continuing:

```bash
weflow-cli sessions -n 5 --json
```

---

## Step 2: Synthetic Self-Test & Build Verification

1. Run the isolated synthetic regression test (touches zero real user data):
   ```bash
   python3 scripts/wechat_daily_extract.py --self-test
   ```
   Expected output: `{"status": "self_test_passed", "checks": ["redaction", "first_ingest", "idempotent_replay", "revision_update", "search_and_escape", "atomic_rollback"]}`.

2. Run first live sync (optionally pass `--all` once to backfill full chat history for keyword search):
   - Check `wechat_app.build_status` from `doctor`. If `verified`, run with `--strict-build`:
     ```bash
     python3 scripts/wechat_daily_extract.py sync --all --strict-build
     ```
     (Or replace `--all` with `--date "$(date +%F)"` if only recent days are needed.)
   - If `unverified` (new WeChat desktop build): run once **without** `--strict-build`, inspect a couple of conversations in `*.safe.md` to confirm timestamps, sender display names, self-detection (`**我**`), and redaction all look healthy, then add `(version, build)` to `VERIFIED_BUILDS` in `scripts/wechat_daily_extract.py` and re-run with `--strict-build`.

3. Verify idempotent replay by running the same `sync` command again within seconds and confirming `counts.new == 0` and `counts.updated == 0`.

---

## Step 3: Daily Digest Usage Protocol

Run incremental sync (automatically checks 48h overlap window against local SQLite watermark):

```bash
python3 scripts/wechat_daily_extract.py sync --date YYYY-MM-DD --strict-build
```

Then read **`~/.weflow-cli/daily_state/exports/YYYY-MM-DD.safe.md`** (or `.safe.json`) and summarize for the user:
- Group active conversations (`sent > 0`) by Work / Side Projects & Networking / Personal & Tools.
- For each key conversation, capture: **who**, **message counts (`sent / total`)**, **what the user initiated**, and **what the user replied / confirmed**.
- Highlight actionable items from `## 待核对单聊来信` (real-person direct chats where the last message awaits reply; service bots/@openim are already filtered out).

---

## Step 4: Full-History Keyword Search (`search`)

`search` queries the local redacted `state.sqlite3` directly using pure stdlib Python (no SQLCipher key lookup needed at query time):

```bash
python3 scripts/wechat_daily_extract.py search "关键词" --limit 20
python3 scripts/wechat_daily_extract.py search "报价 算力" --chat "群名或联系人" --since 2026-06-01 --context 2 --md
```

- Always inspect `coverage.full_history_synced` (and `coverage.earliest_time`) in the search output or `doctor`: if `full_history_synced` is `false` and the user asks about older months, run `sync --all --strict-build` first to backfill historical shards.
- Supported flags: `--chat`, `--sender`, `--since`, `--until`, `--self-only`, `--exact`, `--regex`, `--asc`, `--limit`, `--context N`, `--md`.
