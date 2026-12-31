# sumiq-brain — Complete Guide & Reference

Full operational, configuration, and developer documentation for **sumiq-brain**. For the quick overview and 30-second quickstart, see [README.md](../README.md). For screenshot-by-screenshot installation on Windows, macOS, Linux, and Docker, see [docs/SETUP.md](SETUP.md). For architecture and design principles, see [docs/DESIGN.md](DESIGN.md).

---

## Standalone All-in-One Packages (No Docker Required)

Every [GitHub Release](https://github.com/sumiq-dev/sumiq-brain/releases/latest) ships one self-contained executable per OS that bundles the vault, MCP HTTP/stdio server, librarian inbox watcher, FastAPI harness, Next.js web UI, direct local folder access, and connector mode:

- **Windows:** `sumiq-brain-windows.exe`
- **macOS (Apple Silicon):** `sumiq-brain-macos`
- **macOS (Intel):** `sumiq-brain-macos-intel`
- **Linux:** `sumiq-brain-linux`

### First run & folder layout

Double-click the file (or run it from a terminal). On first launch it initializes `~/sumiq-brain/` (override with `--data-dir` or `BRAIN_DATA_DIR`), starts MCP on `http://127.0.0.1:8765/mcp` and the Web UI on `http://127.0.0.1:3000`, and opens your browser automatically:

- `~/sumiq-brain/vault/` — plain markdown vault (git-versioned)
- `~/sumiq-brain/config/config.yaml` — provider & agent settings
- `~/sumiq-brain/config/mcp_token.txt` — auto-generated Bearer token for MCP HTTP clients (`0600` on POSIX)
- `~/sumiq-brain/workspaces/` and `~/sumiq-brain/harness/` — cloned repos & chat history

The local web UI on `127.0.0.1:3000` opens without a login prompt by default (pass `--require-token` to require `mcp_token.txt` in the browser too). MCP HTTP on `:8765` always requires the Bearer token.

### Useful flags & built-in subcommands

```bash
sumiq-brain --port 3000 --mcp-port 8765 --data-dir ~/my-brain   # custom ports/folder
sumiq-brain --no-browser                                         # headless start
sumiq-brain serve ~/sumiq-brain/vault                            # stdio MCP server (Codex / local MCP clients)
sumiq-brain connect http://<host>:3000                           # connector mode (link a second computer)
sumiq-brain ask "..." --vault ~/sumiq-brain/vault                # any `brain` CLI subcommand works too
```

> **Unsigned binaries note:** Pre-built executables are currently unsigned (see [Code Signing Policy](CODE_SIGNING_POLICY.md)). On first start, Windows SmartScreen (*More info → Run anyway*) or macOS Gatekeeper (*Right-click → Open*, or `chmod +x ./sumiq-brain-macos && xattr -d com.apple.quarantine ./sumiq-brain-macos`) will ask once to confirm.

---

## Docker Compose & KeePassXC

The full Docker Compose stack starts `sumiq-brain` (MCP on `:8765`, Web UI on `127.0.0.1:3000`) alongside a private **SearXNG** instance for web search and optional **Ollama** profiles.

```bash
# Linux / macOS (or Windows Git Bash)
git clone https://github.com/sumiq-dev/sumiq-brain.git && cd sumiq-brain
cp .env.example .env                 # set BRAIN_TOKEN (openssl rand -hex 32); on Linux also set PUID/PGID (id -u / id -g)
mkdir -p data                        # create it yourself so it's owned by you, not root
docker compose up -d
```

On **Windows (PowerShell)**:

```powershell
git clone https://github.com/sumiq-dev/sumiq-brain.git; cd sumiq-brain
Copy-Item .env.example .env          # set BRAIN_TOKEN (any 32+ char random string, or run `openssl rand -hex 32` in Git Bash)
New-Item -ItemType Directory -Force data | Out-Null
docker compose up -d
```

- On Windows and macOS Docker Desktop, leave `PUID=1000` and `PGID=1000` at their defaults.
- `docker compose up -d` pulls the pre-built multi-arch (`linux/amd64` + `linux/arm64`) `ghcr.io/sumiq-dev/sumiq-brain:latest` image by default.
- Update later with `docker compose pull && docker compose up -d`, or build locally with `docker compose up -d --build`.
- Moving the brain to another machine means copying `./data/` (or just `./data/vault/`).

### Keep the token in KeePassXC (optional)

Instead of writing `BRAIN_TOKEN` into `.env`, you can keep it in KeePassXC and start the stack with `./docker/up.sh` so the token never touches disk:

1. In KeePassXC, create an entry titled `AI Brain`, generate a long random password, and set its URL to `http://localhost:3000` (so KeePassXC-Browser fills the login page).
2. In `.env`, set `KEEPASS_DB=/path/to/your.kdbx` and leave `BRAIN_TOKEN` empty.
3. Start or restart with `./docker/up.sh` instead of `docker compose up -d` (`./docker/up.sh --check` tests reading the token without starting containers).

---

## Models: Subscription, API, or Open-Weight

Agents get their model from `data/config/config.yaml`. Five provider kinds, mixable per agent:

| Kind | What you pay with | How |
| --- | --- | --- |
| `claude_code` | Claude subscription (Pro/Max) | Official Claude Code CLI, signed in with your account |
| `codex` | ChatGPT subscription (Plus/Pro) | Official Codex CLI, signed in with your account (its own shell tools are off; it uses the same approved tools as every agent) |
| `antigravity` | Google / Antigravity subscription (Gemini Neon, Carbon, Helium, Hydrogen, Orchestrator) | Official Antigravity CLI (`agy`), signed in with your Google account (built-in shell, file-write and URL tools are denied; it uses the same approved tools as every agent) |
| `anthropic` | Anthropic API key | Direct API calls |
| `openai` | OpenAI API key, or nothing for open-weight | OpenAI API or any compatible server: Ollama, vLLM, llama.cpp, LM Studio, OpenRouter |

Sign in to a subscription once in the web UI under **Accounts** (bottom left):
- **Claude:** opens Anthropic's sign-in page; paste the code back into the dialog.
- **ChatGPT (Codex):** shows a one-time code; enter it on OpenAI's page, and the dialog detects completion.
- **Antigravity:** opens Google's sign-in page; paste the authorization code (or callback URL) back into the dialog.

The CLIs keep the login in `./data/home`, and this app never stores credentials. Terminal sign-in also works:

```bash
docker compose exec -u brain brain claude                     # then /login
docker compose exec -u brain brain codex login --device-auth
docker compose exec -u brain brain agy login --no-browser     # Google sign-in
```

For Claude without interactive login, put a token from `claude setup-token` in `.env` as `CLAUDE_CODE_OAUTH_TOKEN`. API keys go in `.env` (`ANTHROPIC_API_KEY`, `OPENAI_API_KEY`).

### Local models (Ollama)

- **Bundled container:** `docker compose --profile local up -d` starts Ollama next to the brain.
- **Host Ollama on Linux:** set `COMPOSE_PROFILES=host-ollama` in `.env`, and set the `local` provider's `base_url` in `data/config/config.yaml` to `http://ollama.internal:11434/v1` (relayed over a Unix socket so Ollama stays on `127.0.0.1` with no firewall rules).
- **Host Ollama on Windows & macOS (Docker Desktop):** skip `COMPOSE_PROFILES=host-ollama` and set `base_url` directly to `http://host.docker.internal:11434/v1`.

Subscriptions are used only through the vendors' unmodified official CLIs for personal use; if multiple people use an instance, each user needs their own sign-in or API key.

---

## Feeding Documents & Media

Drop files into `data/vault/inbox/`. The librarian picks them up within seconds, stores the original, extracts text, updates or creates linked notes, and refreshes folder indexes.

| Supported out of the box | Optional / external |
| --- | --- |
| PDF (text + local Tesseract/Poppler OCR fallback for scanned pages), images (PNG, JPEG, WebP, TIFF, BMP, GIF via local Tesseract OCR), audio/video transcripts (local Whisper + ffmpeg), Word (`.docx`), PowerPoint (`.pptx`), Excel (`.xlsx`), HTML, Markdown, text, code | Vision image descriptions (`BRAIN_VISION_URL` + `BRAIN_VISION_MODEL`) |

Files that cannot be added move to `inbox/failed/` with an `.error.txt`. If the configured model provider is temporarily unavailable, files are still stored and filing resumes once it is back. Without Docker: `brain ingest` (once) or `brain watch` (continuous).

### Bulk import with cost estimates & resume

```bash
brain import ~/docs --vault ~/my-brain --estimate   # sha256 dedup + token & USD estimate
brain import ~/docs --vault ~/my-brain              # resumable unattended import (.brain/cache/bulk/)
brain import --resume <batch-id> --vault ~/my-brain # resume after crash or outage
```

Supports `--extract-only`, `--limit`, and `--max-cost`, plus the web UI **Bulk Import** tab in Settings.

---

## Security & Privacy

- **Access:** Every endpoint except `/health` requires `BRAIN_TOKEN`. The web UI port binds to `127.0.0.1` only. Put the MCP port behind HTTPS (reverse proxy) before exposing it outside your network.
- **Container privileges:** Starts as root only long enough to align UID/GID (`PUID`/`PGID`), then drops privileges via `setpriv` with `no-new-privileges:true` and dropped Linux capabilities.
- **Agent sandboxing:** File tools cannot leave their recipe/project folders, web fetch blocks private/local network addresses, and writes/shell commands require your approval (with per-conversation allow shortcuts under *Ask before changes*).
- **Local-only paths (`privacy.local_only_paths`):** Add glob patterns such as `["areas/finance/**", "areas/health/**"]` in `data/config/config.yaml` (or Settings UI) to keep sensitive areas strictly on local models (Ollama / local OpenAI-compatible servers). Cloud providers cannot read, search, outline, or write matching paths; conversations that touch them cannot switch to a cloud provider; and saved private chats are filed only by a local provider.
- **Minimal image & CVE scanning:** No `npm` and no `pip` inside the runtime image. Scanned daily by Trivy, `pip-audit`, and `npm audit`. Re-check anytime:
  ```bash
  docker run --rm -v /var/run/docker.sock:/var/run/docker.sock aquasec/trivy image --severity HIGH,CRITICAL ghcr.io/sumiq-dev/sumiq-brain:latest
  ```

---

## Web UI, Agents, Two-Way MCP & Bookkeeping

### Chat controls & features
- **Model & Thinking:** Pick any configured provider/model and effort level. Switching models within a provider keeps the session; switching providers hands the conversation context to the new model.
- **Access:** *Read only*, *Ask before changes*, or *Full auto*, plus Web, Files, and Shell toggles.
- **Web search for every model:** Claude and Codex use their built-in search; all other models (Antigravity, Ollama, OpenAI-compatible) use the bundled private SearXNG container (`web.searxng_url` / `BRAIN_SEARXNG_URL`).
- **Clickable notes:** Any `[[note-name]]` cited by an agent opens side-by-side beside the chat, with internal link navigation, **Back**, and **Show on map**.
- **Attachments & Hybrid Voice Input:** Attach up to 10 files (25 MB each) or images (5 MB each). The **microphone button** records 16 kHz WAV: audio-capable models (Antigravity Gemini, OpenAI/local audio models) receive raw audio natively, while text-only models (Claude, Codex) automatically use live browser dictation or server-side transcription (`whisper`, `faster-whisper`, or `BRAIN_TRANSCRIBE_URL`).
- **Context compaction & FTS5 search:** API engines keep history append-only for prompt caching until nearing context limits (default 160k Claude API, 100k OpenAI, 32k local; override with `context_tokens`), then compact older turns safely. Vault scans are incremental by file stat signature, with a rebuildable SQLite FTS5 cache in `.brain/cache/search.sqlite`.

### Agents, Two-Way MCP & Bookkeeping
Open **Agents & MCP** in the sidebar:
- **MCP Servers tab:** Separates **Connect your apps to sumiq-brain** (copyable inbound snippets for Claude Code, Antigravity, Codex, and HTTP clients) from **External tool servers** (outbound stdio or Streamable HTTP MCP servers with `${ENV_VAR}` expansion, live **Test connection** tool discovery, and an **Everywhere** toggle).
- **Agents tab:** Create/edit agent setups (including **Bookkeeper** and **Researcher** templates) without writing YAML. Optional deterministic **Bookkeeping ledger** tools (`ledger_record`, `ledger_query`, `ledger_delete`) write to a git-versioned CSV (`areas/bookkeeping/ledger.csv`) using exact Python `Decimal` VAT/net/gross math.

### Saving conversations, Review & Undo
- Click **Save to brain** (or ask the agent in chat) to archive a secret-redacted transcript to `conversations/<year>/<month>/`, distill linked notes, and append a journal line.
- Inspect exact diffs behind **In the brain**, with per-note **Undo** and full **Undo filing**.
- Configure automatic saving in `data/config/config.yaml`:
  ```yaml
  conversations:
    save: ask              # always | ask | never
    min_turns: 3           # shorter chats are left alone
    idle_minutes: 10       # with "always": saved after this long without a new message
    keep_transcript: true  # false: delete transcript.md once the librarian finishes distilling notes
  ```

### Gardener, Miss Log & Navigation Benchmark
- **Gardener** (Brain view, bottom left, or `brain garden [--dry-run|--merge]`): Regenerates stale indexes, splits oversized folders (`move_note`, `move_folder`), repairs broken links, shortens long summaries, and updates notes found only via search. Opt-in `--merge` (or UI toggle) consolidates tiny folders, merges duplicates (rewriting incoming links), and checks for contradictions / `mark_outdated`. Every run shows diffs and supports **Undo this run**.
- **Miss log (`brain misses`):** Automatically logs whenever an agent only found a note through fallback search instead of navigating folder indexes, so you and the Gardener can fix weak summaries or links.
- **Navigation benchmark (`brain questions`):** Put test questions in `.brain/questions.yaml` (`brain questions --example`) to measure whether the navigator reaches the right note in ≤ 6 reads without fallback search.

### Brain view, Themes & Guided Tour
- **3D Map:** Color-coded area clusters, collapsible `Index ▾`, **Links / Tree** toggle, keyboard search, and reduced-motion support.
- **Folders:** 3-pane workspace with collapsible folder tree, searchable/sortable summary cards, and live side-by-side reader with clickable backlinks.
- **Light / Dark theme** switch and **11-step interactive Guided Tour** (`?` button, Settings, or `/?tour=1`).

---

## Local Coding Projects & Connector (Optional)

**Projects** (bottom left in Chat) attach code folders so agents can work inside a repo with its own conversations, `projects/<name>` brain folder, an agent-maintained **Code Map** (with optional `projects.auto_refresh_commits`), live streaming command output, and inline git diff/revert/commit/push UI.

For folders inside the container (`./data/workspaces`), sign in under **Accounts → GitHub** so agents can pull/push over HTTPS.

### Connecting folders on your own computer (`sumiq-brain-connector`)

Because Docker is isolated from host folders, the optional **connector** runs on your computer and executes approved file/git/shell actions where your repos live (using your machine's own git credentials, with no inbound port opened):

- **Option 1 — Standalone binary (no terminal needed):** Download `sumiq-brain-connector` for **Windows**, **macOS (Apple Silicon or Intel)**, or **Linux** from **Projects → Computers** in the web UI or [GitHub Releases](https://github.com/sumiq-dev/sumiq-brain/releases/latest), then double-click to pair in your browser and enable login autostart.
  > **Unsigned binaries note:** The optional connector binaries are currently unsigned (see [Code Signing Policy](CODE_SIGNING_POLICY.md)). Windows SmartScreen (*More info → Run anyway*) or macOS Gatekeeper (*Right-click → Open*, or `chmod +x ./sumiq-brain-connector-macos && xattr -d com.apple.quarantine ./sumiq-brain-connector-macos`) may ask to confirm on first launch. Use Option 2 if you prefer running from source.
- **Option 2 — Install from source (`pipx`):**
  ```bash
  pipx install git+https://github.com/sumiq-dev/sumiq-brain
  brain connect http://localhost:3000 --code ABCD-EFGH --background   # get code in Projects -> Connect a computer
  brain connect --only ~/code                                         # optional: restrict accessible folders
  brain connect --stop                                                # stop background connector & autostart
  ```

---

## Without Docker (CLI)

```bash
python3 -m venv .venv && .venv/bin/pip install -e ".[providers,harness]"
brain init ~/my-brain
brain serve ~/my-brain                             # MCP over stdio (Codex / local MCP clients)
BRAIN_TOKEN=... brain serve-http ~/my-brain        # MCP over Streamable HTTP
brain config-template > ~/.config/ai-brain/config.yaml
brain ask "..." --vault ~/my-brain                 # add --fanout to search branches in parallel
brain run "File everything in the inbox" --vault ~/my-brain
brain chat "What's next on my project?"            # interactive CLI chat
brain harness                                      # HTTP API + web UI (127.0.0.1:8780)
brain check ~/my-brain                             # broken links, stale indexes
brain refresh ~/my-brain                           # regenerate indexes after editing files directly on disk
brain garden --vault ~/my-brain --dry-run          # preview gardener fixes (--merge enables merges)
brain misses --vault ~/my-brain                    # fallback search misses
brain questions --vault ~/my-brain                 # navigation benchmark
```

### MCP Tools

| Read | Write |
| --- | --- |
| `conventions`, `read_index`, `read_note`, `read_source`, `follow_links`, `search`, `recent`, `list_inbox`, `check` | `create_folder`, `write_note`, `edit_note`, `link`, `move_note`, `move_folder`, `remove_folder`, `merge_notes`, `mark_outdated`, `refresh_index`, `add_source` |

Every write is atomic (rolled back on error), logged to `.brain/log/`, and committed to the vault's git repository.

---

## Tests & Local Development

CI (`.github/workflows/ci.yml`) runs all checks on every PR and push to `main`, plus daily CVE/image scans.

**Backend (Python 3.11+):**
```bash
python3 -m venv .venv && .venv/bin/pip install -e ".[dev]"
.venv/bin/ruff check .
.venv/bin/pytest
```

**Web UI (Node 24, inside `web/`):**
```bash
npm ci
npm run lint                  # ESLint
npm run format:check          # Prettier (npm run format fixes)
npm run typecheck             # tsc
npm test                      # Vitest unit tests
npm run build                 # production static export into web/out
npm run test:e2e              # Playwright E2E (first time: npx playwright install chromium)
npm run audit                 # npm audit
```

For UI design work without a live model or token, run `.venv/bin/python web/e2e/stack/preview.py` (after `npm run build`) and open `http://127.0.0.1:4321`.
