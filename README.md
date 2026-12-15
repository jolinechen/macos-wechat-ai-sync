# macos-wechat-ai-sync

> **让任何 AI Agent 安全、不遗漏、秒级读取你的 macOS 微信 4.x 当日聊天记录。**  
> **Turn your macOS WeChat 4.x local chat history into a fast, zero-miss, redacted daily digest for any AI Agent.**

[中文文档](#中文文档) | [English](#english)

---

## 中文文档

`macos-wechat-ai-sync` 是一个基于开源 [`zhuobichen/weflow-cli`](https://github.com/zhuobichen/weflow-cli) 构建的 **Agent Skill + 单文件增量安全提取管线**，专为 Codex、Antigravity、Claude Code、WorkBuddy 等 AI 助手做微信日复盘与工作线索追踪而设计。

### 解决的 4 个核心痛点

1. **彻底不漏新好友与未命名群**：绕开原生 `weflow-cli sessions` 缓存截断问题，通过分片 `Name2Id` 直扫全部消息分片里的 `Msg_<md5>` 表，并融合 `contact`、`stranger` 与 `chatroom_member` 解析昵称/成员。
2. **自动展开 `[聊天记录]` 合并转发**：自动解析并还原 `apptype=19` 合并转发消息内的逐条时间、发言人与内容，不再只剩空白标题。
3. **1–3 秒增量同步 + 48 小时回看**：本地 SQLite 原子提交每条消息的 `content_hash` 修订版本与水位游标（48 小时重叠回看），漏同步、延迟消息或重跑都不重复、不丢失。
4. **客户端构建门禁 + 前置规则脱敏**：读取 `/Applications/WeChat.app` 版本与构建号验证表结构；在写入供 AI 读取的 `*.safe.md` / `*.safe.json` 之前，自动脱敏验证码、口令密码、身份证/银行卡号、楼栋门牌及敏感 URL 参数。

### 怎么用（两种接入方式）

#### 方式一：自己装好 Skill（适合会用终端或已有 Skills 目录的用户）

```bash
# 克隆到本地任意 Agent Skills 目录（如 ~/.agents/skills、~/.codex/skills、~/.claude/skills、~/.workbuddy/skills）
git clone https://github.com/jolinechen/macos-wechat-ai-sync.git ~/.agents/skills/macos-wechat-ai-sync
```

装好后直接对你的 AI 说：

> 帮我运行 `macos-wechat-ai-sync`：先执行 `python3 scripts/wechat_daily_extract.py doctor` 诊断本机环境，缺依赖就按 `SKILL.md` 帮我装齐并通过 `--self-test`，完成后帮我提取并总结今天的微信脱敏日摘要（`*.safe.md`）。

#### 方式二：零代码门槛，把链接连同下面这段话直接发给你的 AI

无需手动建目录或敲命令，打开你的 AI Agent，**复制下面整段发给它即可**：

> 帮我查看并配置 `https://github.com/jolinechen/macos-wechat-ai-sync` 这个 Skill：  
> 1. 先拉取或克隆仓库并读取里面的 `SKILL.md`，严格遵守安全红线（只读、不泄露口令、只看脱敏视图）；  
> 2. 运行 `python3 scripts/wechat_daily_extract.py doctor` 诊断我的 Mac 环境，按提示帮我补全 `weflow-cli` 依赖并通过 `--self-test` 验收；  
> 3. 到需要我输入微信解密口令或操作微信的那一步停下来提示我；  
> 4. 配置完成后帮我拉取并总结今天的微信脱敏日摘要。

### 上手前必读（macOS SIP 与口令说明）

安装前请先了解清楚这唯一一次的本机前提：

- **依赖安装与每日同步全程自动化（约 2–3 分钟）**，前提是你的 Mac 已装好 Node.js 和微信桌面端 4.x。
- **唯一需要用户本人操作一次的步骤（获取 64 位口令）**：macOS 微信 4.x 使用 SQLCipher 4 加密本地库，并开启了 Hardened Runtime 内存保护。在全新 Mac 上通过 `weflow-cli capture-passphrase` 首次抓取口令时，需要**用户本人**在恢复模式临时执行一次 `csrutil disable`，抓到口令后立刻执行 `csrutil enable` 恢复系统安全保护。
  - 如果你此前已经在其他工具或设备上获取过该账号的 64 位 hex 口令（如存放在 `~/.wcdb-key-tool/wechat-passphrase.json` 或 `$WEFLOW_PASSPHRASE`），则**无需开关 SIP**，约 10 秒即可完成初始化。
  - **多微信切换提示**：每个微信账号各自独立加密。若暂时只有主号口令、需要读取小号中的某个群消息，直接用小号将聊天记录「合并转发」给主号，本管线会自动展开全部内容。

### 常用命令与本地产出

```bash
# 0. 纯标准库环境体检（不依赖任何第三方包，不泄露密钥）
python3 scripts/wechat_daily_extract.py doctor

# 1. 运行隔离合成回归测试（不触碰真实微信数据库）
python3 scripts/wechat_daily_extract.py --self-test

# 2. 提取并生成今日脱敏日摘要（缺依赖时自动切换至 ~/.weflow-cli/venv 执行）
python3 scripts/wechat_daily_extract.py sync --date "$(date +%F)" --strict-build

# 3. 补采指定日期区间（单次最多 7 天）
python3 scripts/wechat_daily_extract.py sync --since 2026-12-10 --until 2026-12-15 --strict-build
```

所有运行状态与脱敏产物均存放在受限目录 `~/.weflow-cli/daily_state/`（权限 `0700`）：
- `exports/YYYY-MM-DD.safe.md`：按本人发言降序分组的脱敏日摘要（自动过滤服务号，突出单聊未回线索）
- `exports/YYYY-MM-DD.safe.json`：结构化安全 JSON，方便下游工作流调用
- `state.sqlite3` & `runs/<run_id>/receipt.json`：增量水位、修订版本号与审计回执

### 仓库结构与致谢

```text
macos-wechat-ai-sync/
├── SKILL.md                          # Agent Skill 标准入口（触发说明、安全红线、0-to-1 执行步骤）
├── README.md                         # 中英双语说明文档
├── scripts/
│   └── wechat_daily_extract.py       # 单文件：环境体检 + 合成自检 + 全分片脱敏增量提取
├── .gitignore                        # 拦截本地数据库、口令与 daily_state 缓存
└── LICENSE                           # MIT 开源协议
```

- 底层解密能力基于开源项目 [`zhuobichen/weflow-cli`](https://github.com/zhuobichen/weflow-cli)（`nt_decrypt` / `nt_common`），特此致谢。
- 开源协议：[MIT License](LICENSE)。

---

## English

`macos-wechat-ai-sync` is an **Agent Skill** built on top of [`zhuobichen/weflow-cli`](https://github.com/zhuobichen/weflow-cli). It lets AI assistants (Codex, Antigravity, Claude Code, WorkBuddy, etc.) safely read and summarize your daily macOS WeChat 4.x activity in seconds.

### What It Solves

1. **Zero missed contacts or unnamed groups**: Bypasses `weflow-cli sessions` cache truncation by scanning every `Msg_<md5>` table across all message shards via `Name2Id`, plus `contact` / `stranger` / `chatroom_member` name resolution.
2. **Automatic forwarded-chat expansion**: Expands `[聊天记录]` (`apptype=19`) merged forwards instead of leaving blank placeholders.
3. **1–3s incremental sync with 48h overlap & atomic SQLite state**: Tracks per-message `content_hash` revisions and idempotent watermarks so delayed syncs or edits never duplicate or get lost.
4. **Build-number gate & pre-LLM redaction**: Verifies `/Applications/WeChat.app` version/build before trusting table schemas, and masks passcodes, OTPs, ID/bank cards, residential room details, and secret URL parameters **before** writing `*.safe.md` / `*.safe.json` for AI consumption.

### Quick Start

#### Option A — Install as an Agent Skill

```bash
# Clone into your local skills directory (examples: ~/.agents/skills, ~/.codex/skills, ~/.claude/skills, ~/.workbuddy/skills)
git clone https://github.com/jolinechen/macos-wechat-ai-sync.git ~/.agents/skills/macos-wechat-ai-sync
```

Then tell your AI Agent:

> Run `macos-wechat-ai-sync`: execute `python3 scripts/wechat_daily_extract.py doctor` first, help me install any missing prerequisites per `SKILL.md`, pass `--self-test`, and summarize today's redacted WeChat digest (`*.safe.md`).

#### Option B — Zero-Install Prompt (For Non-Technical Users)

Paste this entire prompt into Codex / Claude Code / Antigravity / WorkBuddy:

> Please inspect and set up `https://github.com/jolinechen/macos-wechat-ai-sync`:
> 1. Fetch or clone the repo and read `SKILL.md`, strictly following all safety boundaries (read-only, never leak credentials, consume redacted views only);
> 2. Run `python3 scripts/wechat_daily_extract.py doctor` to diagnose my Mac environment, install missing `weflow-cli` dependencies, and verify `--self-test`;
> 3. Pause and ask me whenever my WeChat passphrase or login action is required;
> 4. Once ready, extract and summarize today's redacted WeChat daily digest (`*.safe.md`).

### Important Note Before You Start (macOS SIP & Passphrase)

- **Dependency setup & daily sync are automated (~2–3 minutes)** once Node.js and WeChat 4.x desktop are installed.
- **One-time macOS key prerequisite**: WeChat 4.x encrypts local SQLite databases with SQLCipher 4 and protects process memory via Hardened Runtime. Extracting your 64-char hex passphrase on a brand-new Mac via `weflow-cli capture-passphrase` requires **the user** to temporarily run `csrutil disable` in Recovery Mode during capture and immediately restore `csrutil enable` afterward.
  - If you already extracted your 64-char passphrase earlier (stored in `~/.wcdb-key-tool/wechat-passphrase.json` or `$WEFLOW_PASSPHRASE`), no SIP toggle is needed—setup completes in ~10 seconds.
  - **Multi-account tip**: Each WeChat account has its own passphrase. To read chats from a secondary account without its passphrase, simply merge-forward (`合并转发`) those messages to your main account and this pipeline will expand them cleanly.

### Main Commands & Outputs

```bash
# 0. Diagnose environment from scratch (pure Python stdlib, leaks zero secrets)
python3 scripts/wechat_daily_extract.py doctor

# 1. Run isolated synthetic regression tests (no live WeChat DB touched)
python3 scripts/wechat_daily_extract.py --self-test

# 2. Sync & export today's redacted digest (auto-switches into ~/.weflow-cli/venv)
python3 scripts/wechat_daily_extract.py sync --date "$(date +%F)" --strict-build

# 3. Backfill a specific date window (max 7 days per call)
python3 scripts/wechat_daily_extract.py sync --since 2026-12-10 --until 2026-12-15 --strict-build
```

Outputs are stored locally under `~/.weflow-cli/daily_state/` (`0700` permissions):
- `exports/YYYY-MM-DD.safe.md` — Markdown digest grouped by conversation + unreplied direct messages
- `exports/YYYY-MM-DD.safe.json` — Structured JSON for downstream workflows
- `state.sqlite3` & `runs/<run_id>/receipt.json` — Incremental watermarks, message revisions, and run receipts

### Repository Structure & Credits

```text
macos-wechat-ai-sync/
├── SKILL.md                          # Agent Skill entrypoint (triggers, safety rules, 0-to-1 workflow)
├── README.md                         # Bilingual documentation (中文 + English)
├── scripts/
│   └── wechat_daily_extract.py       # Single-file stdlib doctor + self-test + incremental extractor
├── .gitignore                        # Guards against committing local DBs, keys, or daily_state
└── LICENSE                           # MIT
```

- Built on top of [`zhuobichen/weflow-cli`](https://github.com/zhuobichen/weflow-cli) for macOS WeChat 4.x SQLCipher decryption (`nt_decrypt` / `nt_common`).
- License: [MIT](LICENSE).
