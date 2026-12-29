# sumiq-brain

A portable second brain and MCP hub that AI agents build and maintain themselves. Agents file
documents and conversations into an Obsidian-compatible folder of plain markdown notes and folder
indexes, then find things by navigating those indexes — no vector DB needed, and context stays small
no matter how big the brain gets.

Plug it directly into **Claude Code**, **Codex**, and **Antigravity** over MCP, or use its built-in
web UI (Chat, color-coded 3D Brain map, 3-pane Folders browser, Light/Dark theme, and an 11-step
interactive guided tour).

Project record: [sumiq.dev/output/sq-002](https://sumiq.dev/output/sq-002) · Design: [docs/DESIGN.md](docs/DESIGN.md) · Code Signing Policy: [docs/CODE_SIGNING_POLICY.md](docs/CODE_SIGNING_POLICY.md) · License: GPL-3.0

## Run it with Docker (5-minute quickstart)

Works on **Linux, macOS (Apple Silicon & Intel), and Windows** (Docker Desktop / WSL2).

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

*(On Windows and macOS Docker Desktop, leave `PUID=1000` and `PGID=1000` at their defaults. `docker compose up -d` pulls the pre-built multi-arch `ghcr.io/sumiq-dev/sumiq-brain:latest` image for `amd64`/`arm64`; update later with `docker compose pull && docker compose up -d`, or build locally with `docker compose up -d --build`.)*

This starts one container that:
- creates the brain in `./data/vault` on first start (plain files: open it in Obsidian, back it up, move it),
- writes default settings to `./data/config/config.yaml`,
- serves the brain over MCP at `http://<host>:8765/mcp` (bearer token required),
- serves the **web UI** at `http://localhost:3000` (reachable only from the host; sign in with `BRAIN_TOKEN`, then click **New here? Take a 1-minute guided tour →** or open `http://localhost:3000/?tour=1`).

Moving the brain to another machine means copying the repo's `data/` folder (or just `data/vault`).

### Keep the token in KeePassXC (optional)

Instead of writing `BRAIN_TOKEN` into `.env`, you can keep it in KeePassXC and start the stack with a
script that reads it from there. The token never touches the disk.

1. In KeePassXC, create an entry titled `AI Brain`. Let it generate a long random password; that's the
   token. Set its URL to `http://localhost:3000`, so KeePassXC-Browser fills it into the login page.
2. In `.env`, set `KEEPASS_DB=/path/to/your.kdbx` and leave `BRAIN_TOKEN` empty.
3. Start or restart with `./docker/up.sh` instead of `docker compose up -d`. It asks for your master
   password. `./docker/up.sh --check` only checks that the token can be read.

Other compose commands (`logs`, `exec`, `ps`, `down`) work as usual. After a reboot, the container
restarts with the token it was started with.

### Connect Claude Code, Antigravity, Codex (or any MCP client)

In the web UI, open **Agents & MCP → MCP Servers** for one-click copyable setup snippets (**Connect
your apps to sumiq-brain**), or run directly:

```bash
# Claude Code (Streamable HTTP)
claude mcp add --transport http sumiq-brain http://<host>:8765/mcp --header "Authorization: Bearer <BRAIN_TOKEN>"

# Local stdio (Codex CLI or any stdio MCP client)
brain serve /path/to/data/vault
```

Put the brain behind HTTPS (e.g. a reverse proxy) before exposing it to the internet.

## Models: subscription, API or open-weight

Agents get their model from `data/config/config.yaml`. Five provider kinds, mixable per agent:

| Kind | What you pay with | How |
| --- | --- | --- |
| `claude_code` | Claude subscription (Pro/Max) | Official Claude Code CLI, signed in with your account |
| `codex` | ChatGPT subscription (Plus/Pro) | Official Codex CLI, signed in with your account (its own shell tools are off; it uses the same approved tools as every agent) |
| `antigravity` | Google / Antigravity subscription (Gemini Neon, Carbon, Helium, Hydrogen, Orchestrator) | Official Antigravity CLI (`agy`), signed in with your Google account (built-in shell, file-write and URL tools are denied; it uses the same approved tools as every agent) |
| `anthropic` | Anthropic API key | Direct API calls |
| `openai` | OpenAI API key, or nothing for open-weight | OpenAI API or any compatible server: Ollama, vLLM, llama.cpp, LM Studio, OpenRouter |

Sign in to a subscription once, in the web UI under **Accounts** (bottom left):
- **Claude:** opens Anthropic's sign-in page; paste the code it shows back into the dialog.
- **ChatGPT (Codex):** shows a one-time code; enter it on OpenAI's page, and the dialog notices when you're done.
- **Antigravity:** opens Google's sign-in page; paste the authorization code (or callback URL) it shows back into the dialog.

The CLIs keep the login in `./data/home`, and this app never stores credentials. The terminal still works too:

```bash
docker compose exec -u brain brain claude                     # then /login
docker compose exec -u brain brain codex login --device-auth
docker compose exec -u brain brain agy login --no-browser     # Google sign-in
```

For Claude without an interactive login, put a token from `claude setup-token` in `.env` as
`CLAUDE_CODE_OAUTH_TOKEN`. API keys go in `.env` too (`ANTHROPIC_API_KEY`, `OPENAI_API_KEY`).
For local models: `docker compose --profile local up -d` starts Ollama next to the brain. If Ollama is
already installed on the machine, use it instead, with the models you pulled and your GPU:
- **Linux:** set `COMPOSE_PROFILES=host-ollama` in `.env`, and set the `local` provider's `base_url` in
  `data/config/config.yaml` to `http://ollama.internal:11434/v1`. Two small relays pass it on through a
  Unix socket, so Ollama stays on `127.0.0.1` and no firewall rule is needed.
- **Windows & macOS (Docker Desktop):** skip `COMPOSE_PROFILES=host-ollama` and set `base_url` directly
  to `http://host.docker.internal:11434/v1`.

Its models then appear in the model menu.

Subscriptions are used only through the vendors' own unmodified CLIs, which is how Anthropic and OpenAI
permit personal use. They are for your own use: if other people use your instance, each of them needs
their own sign-in or API key.

### Feed it documents

Drop files into `data/vault/inbox/`. The librarian picks them up within seconds. It stores the
original, extracts the text, reads it, and files what matters into the right notes. It updates
existing notes rather than duplicating them, links people and projects, and keeps the indexes current.

| Supported now | Optional / external |
| --- | --- |
| PDF (with text, plus local OCR fallback for scanned pages), images (PNG, JPEG, WebP, TIFF, BMP, GIF via local Tesseract OCR), audio/video transcripts (local Whisper + ffmpeg), Word (.docx), PowerPoint (.pptx), Excel (.xlsx), HTML, Markdown, text, code | Vision image descriptions (`BRAIN_VISION_URL` + `BRAIN_VISION_MODEL`) |

Files without extractable text are stored and listed but not read yet. Files that can't be added at
all move to `inbox/failed/` with an `.error.txt` explaining why. If the model provider is unavailable
(for example, not signed in yet), files are still stored, and filing resumes once it works again.
Without Docker: `brain ingest` (once) or `brain watch` (keep going).

### Try it

```bash
docker compose exec -u brain brain brain ask "What projects do I have?"
docker compose exec -u brain brain brain run "File everything in the inbox" --provider anthropic
```

`ask` uses a read-only agent; `run` uses an agent that may change the brain. `--provider` and `--model`
override the settings for one call.

## Security

- **Access:** every endpoint except `/health` needs the token. The web UI port is bound to localhost only.
- **Container privileges:** the container starts as root just long enough to match your host user, then runs unprivileged. All Linux capabilities except those few are dropped, and `no-new-privileges` is set.
- **Agents:** they can't leave their recipe's folders with file tools, can't fetch local or private network addresses, and need your approval for writes and commands. Shell commands still run as the container user, so review them before approving.
- **Local-only paths (`privacy.local_only_paths`):** configure glob patterns such as `["areas/finance/**", "areas/health/**"]` in `data/config/config.yaml` to keep sensitive areas strictly on local models (Ollama / local OpenAI-compatible servers). Cloud providers cannot read, search, outline, or write matching paths, conversations that read them cannot be switched to a cloud provider, and saved private conversations are filed only by a local provider.
- **What's in the image:** no npm and no pip, only the Node 24 runtime the CLIs need.
- **CVE checks:** Trivy for the image, `pip-audit` and `npm audit` for dependencies. At the last scan there were no known high or critical vulnerabilities with an available fix; the remaining findings are Debian base packages with no fix published yet. Re-check with:
  ```bash
  docker run --rm -v /var/run/docker.sock:/var/run/docker.sock aquasec/trivy image --severity HIGH,CRITICAL ghcr.io/sumiq-dev/sumiq-brain:latest
  ```

## Web UI & agent harness

Agents that use the brain as memory and, if their recipe allows, work on files, run commands and
use the web. Every agent has full access to the brain.

```bash
brain chat "What's the hard pity in my game?"                 # standard agent
brain chat "And who's our art lead?" --thread <id>            # continue a conversation
brain chat "Fix the failing test" --recipe coder              # use an agent recipe
brain harness                                                 # HTTP API for the web UI (127.0.0.1:8780)
brain recipe-example > ~/.config/ai-brain/recipes/coder.yaml  # create a recipe
```

In the web UI, the controls under the message box change the current conversation:
- **Model:** any configured provider and model. Providers you can't use right now are greyed out with the reason.
- **Thinking:** the model's effort level.
- **Access:** *Read only*, *Ask before changes* or *Full auto*, plus a Web toggle, and Files and Shell toggles for agents that have project folders. Under *Ask before changes*, approval prompts also offer per-conversation shortcuts (allow file edits or a specific command prefix for that chat) without switching to full auto.
- **Live terminal & repository changes:** `run_command` streams output live while running and stops immediately on **Stop** (both locally and on connected machines). Project chats show a **Changes** popover in the top bar with per-file git diffs and one-click per-file or full revert.
- **Agents, two-way MCP & bookkeeping:** open **Agents & MCP** in the sidebar. The **MCP Servers** tab separates **Connect your apps to sumiq-brain** (copyable inbound setup for Claude Code, Antigravity, Codex, and HTTP clients) from **External tool servers** (outbound stdio or Streamable HTTP MCP servers with `${ENV_VAR}` expansion, live **Test connection** tool discovery, and an **Everywhere** toggle). The **Agents** tab creates or edits custom agent setups (including one-click **Bookkeeper** and **Researcher** templates) without writing YAML, with optional deterministic **Bookkeeping ledger** tools (`ledger_record`, `ledger_query`, `ledger_delete`) backed by a git-versioned CSV (`areas/bookkeeping/ledger.csv`) using exact `Decimal` VAT/net/gross math.

**Web search works with every model.** Claude and ChatGPT models use their provider's own search. All
other models (Antigravity, local ones through Ollama, any OpenAI-compatible server) search through a private
[SearXNG](https://docs.searxng.org) that Docker Compose starts next to the brain: no account, no key,
and only the brain can reach it. The Web toggle switches search and page reading on or off for the
conversation. Without Docker, point `web.searxng_url` in the settings (or `BRAIN_SEARXNG_URL`) at a
SearXNG that has `json` in its `search.formats`.

**Sources.** An answer that used the web lists the pages it drew on as links under it: the pages the
agent read, and the search results it names. ChatGPT subscription models search on OpenAI's side and
report what they opened but not what a search found, so their sources are the pages they opened and the
links the answer itself cites.

**Notes in the chat.** A note the agent names (`[[note-name]]`) is a chip: click it and the note opens
beside the conversation. Links inside the note lead on, **Back** returns, and **Show on map** opens the
same note in the Brain view. The address keeps the open note, so a reload comes back to it.

**Attach files & hybrid voice input.** The paperclip in the message box, dropping files on it, or pasting attaches up to
10 files (25 MB each) to a message. Documents (PDF, Word, PowerPoint, Excel, HTML, text, code) are read
with the same extractors as the inbox, so every model gets their text; long ones are read in slices.
Images (PNG, JPEG, GIF, WebP, up to 5 MB) go to the model as images, which needs a model that can see.
In the conversation an image is shown small; a click opens it whole. The **microphone button** records
voice messages as 16 kHz WAV: audio-capable models (**Antigravity Gemini**, **OpenAI / local audio models**
such as `gpt-audio` or `gemma4`) receive the raw audio natively, while text-only models (**Claude**,
**Codex**) automatically use live browser dictation or server-side transcription (`whisper`, `faster-whisper`,
or `BRAIN_TRANSCRIBE_URL`). Audio attachments render with an inline player in the chat.

**Long chats & fast search.** API chat engines (`anthropic` and `openai`/Ollama) keep history
append-only for prompt caching until the conversation nears the model's context budget (default 160k for
Claude API, 100k for OpenAI, 32k for local servers; override with `context_tokens`), then automatically
compact older tool outputs and turns without breaking tool-call pairs. Vault scans are incremental by
file stat signature, and fallback search uses a rebuildable SQLite FTS5 index in `.brain/cache/search.sqlite`
with Porter stemming, diacritic folding, BM25 ranking, and folder paths in hits.
Attached files stay with the conversation, outside the brain, until you ask the agent to keep one
("file this in my brain").

**Save to brain.** Once a conversation has an answer, **Save to brain** in the top bar stores it in
`conversations/<year>/<month>/`: a cleaned transcript (what was said, one line per tool call, web
results with their addresses, recognizable secrets such as API keys and passwords replaced by
`[redacted]`). The librarian then files what is worth keeping (decisions, facts, todos, preferences)
into notes that cite the conversation, and adds a line to the day's journal. The top bar shows how far
that is and which notes it went into. After more messages, **Save new messages** brings the brain up to
date. If no model is available for the librarian, the transcript is still saved and filing is tried
again later (by the inbox watcher, or **File now**).
You can also ask for it in the chat ("save this conversation to my brain"): the agent then saves it
once its answer is complete, the same way as the button. In read-only access it can't.

When the librarian is done, the panel behind **In the brain** opens and lists what it changed: each
note it created, updated or removed, with the lines added and removed (click the numbers for the
difference). Each row has its own **Undo** button to take back a single note, and **Undo filing** puts
every note back as it was, in a new commit; the transcript stays, and the conversation is filed again
only when you press **File now**. A note that someone changed again after the filing is left as it is
and named. This reads the vault's git history, so it needs git in the vault. The day's journal line is
listed on its own and doesn't count as a note.

**Saving on its own.** By default, leaving a conversation of three messages or more that isn't (all) in
the brain shows a quiet question above the conversation: **Save** or **Not now** (asked again only when
the conversation has gone on). The platform settings change that:

```yaml
conversations:
  save: ask              # always | ask | never
  min_turns: 3           # shorter chats are left alone
  idle_minutes: 10       # with "always": saved after this long without a new message
  keep_transcript: true  # false: delete transcript.md once the librarian finishes distilling notes
```

With `always` a conversation is saved when you leave it, or after `idle_minutes` of quiet (so closing the
tab is enough). Only conversations answered since the harness started are saved this way: switching it
on never files a backlog of old chats. A recipe can set its own `save:`. Read-only conversations are
never saved without asking. The button and asking the agent work whatever the setting is.

**Gardener** (in the Brain view, bottom left) keeps the brain easy to navigate as it grows. A run starts from what
`brain check` finds plus navigated search misses. Folder indexes that are out of date are regenerated by code.
A model is only called when there is more to fix: it groups oversized indexes (notes or subfolders/source/conversation
folders, using `move_note` and `move_folder`), repairs broken links, shortens long summaries, and updates
summaries/links for notes found only by search. Notes with the same title are listed as proposals by default;
setting `gardener: {allow_merges: true}` (or running `brain garden --merge`) also consolidates tiny folders,
merges duplicates (rewriting incoming wikilinks), and checks overlapping notes for contradictions / `mark_outdated`.
The window shows what the last run changed, with the difference per note, and **Undo this run** puts it back;
what you took back is not fixed the same way again, and a problem it couldn't fix twice is left alone. It runs
every 24 hours (`gardener: {every_hours: 24}`, `0` for on demand), from **Run now**, or as `brain garden [--dry-run|--merge]`.

**Bulk import & media extraction.** `brain import <folder> --estimate` scans a folder recursively,
deduplicates by sha256 against the vault, and prints a token + USD cost estimate for the configured
librarian model. Without `--estimate`, it runs unattended with per-file checkpoints in `.brain/cache/bulk/`
so crashes or provider outages resume with `brain import --resume <batch-id>` (`--extract-only`, `--limit`,
`--max-cost` are supported). Audio/video files transcribe locally via `whisper` + `ffmpeg` when installed;
non-text images can optionally call a vision model via `BRAIN_VISION_URL` + `BRAIN_VISION_MODEL`.

The same window lists what was **found only by search**: notes an agent opened because a search turned
them up, when no folder index or link it had read led there. Each shows the search words, how often,
and where the agent had looked, so you can see where a summary or a folder falls short. It is recorded
by the tools themselves, for the chat, `brain ask` and outside clients alike; nothing in the brain is
changed because of it, and **Seen** takes a note off the list (`brain misses` prints it).

**Measuring navigation.** Write questions about your own notes into `.brain/questions.yaml` in the
vault, each with the note that answers it (`brain questions --example` prints the format). `brain
questions` puts each one to the navigator and reports whether it reached that note by navigating, in
how many reads (six or fewer passes, `--max-reads` changes that), or only through search, or not at
all. Every question is one agent run, so it costs model usage. It prints the last run's score next to
the new one, exits with 1 unless every question passed, and stays out of the miss log.

**Brain** (next to **Chat**, top left) gives you two ways to explore the vault:
- **3D Map:** a slowly turning constellation color-coded by top-level area, with a collapsible `Index ▾`, a **Links / Tree** toggle to switch ambient cross-links on or off, keyboard search, and **Gardener**. Click any point to inspect its links and **→ Open note** (or **Browse folder →**). With "reduce motion" set, there is no loading screen and the constellation stands still.
- **Folders:** a structured 3-pane workspace with a collapsible folder tree on the left, searchable and sortable note cards (with summaries, dates, and link counts) in the middle, and a live side-by-side reader with clickable backlinks and **Show on 3D map →** on the right.

On a phone the conversations open from **Threads** in the top bar.

Switch between **Light** and **Dark** themes anytime from the sidebar or Brain top bar (defaults to your system preference), and run or replay the 11-step **Guided Tour** from the **`?`** button, Settings, or `/?tour=1`.

Switching models within a provider keeps the conversation. Switching providers passes the earlier
messages to the new model as context.

**Projects** (bottom left in the chat) are folders of code an agent works on. Add one from the window:
a new empty repository, a folder that is already in the projects folder, or a clone of an `https://`
repository. The projects folder is `./data/workspaces` with Docker (`/workspaces` inside), and
`projects: {root: ...}` in the settings otherwise. Each project gets:

- **Its own conversations.** Pick the project under "Agent for new chats", or press **New chat** in the
  window. The agent can read, change and run things in that one folder and nowhere else; writes and
  commands need your approval as with any recipe (`git status`, `diff`, `log`, `branch` and `show` don't).
- **A place in the brain**, `projects/<name>`, for decisions and conventions.
- **Repository changes, commit & push.** Project chats show uncommitted files in the top bar with per-file
  unified diffs, per-file or full revert, inline git commit, and push (working both locally and over the
  connector). Setting `projects: {auto_refresh_commits: N}` automatically refreshes a project's code map
  in the background once it advances `N` commits past its last map.
- **A code map.** **Map** has an agent read the project and write a note that says what it is, how to
  run and test it, and where things are, one line per folder and key file. That run is a conversation
  you can watch; it can read the project and write to the brain, and can't change the code. Every
  conversation in the project starts with the map, so the agent goes to the right files instead of
  searching the folder, and it is told to correct the map when it moves things. The window shows how
  many commits were made since the map was written; **Refresh map** brings it up to date.

**Code on your own computer** is reached through the **connector**, a small program you run on that
computer. The app (in Docker, or on a server) can't see your folders, and mounting them would tie it to
one machine's paths. The connector instead does the file and command work where the files are.

**Option 1 — Standalone binary (no terminal needed):** download `sumiq-brain-connector` for **Windows**,
**macOS (Apple Silicon or Intel)**, or **Linux** from **Projects → Computers** in the web UI (or
[GitHub Releases](https://github.com/sumiq-dev/sumiq-brain/releases/latest)) and double-click it to pair
in your browser and register at login.

> **Unsigned binaries note:** The pre-built connector binaries are currently unsigned (free Windows CI
> signing via [SignPath Foundation](docs/CODE_SIGNING_POLICY.md) is in progress; Apple signing comes later). On first launch, Windows
> SmartScreen (*More info → Run anyway*) or macOS Gatekeeper (*Right-click → Open*, or
> `chmod +x ./sumiq-brain-connector-macos && xattr -d com.apple.quarantine ./sumiq-brain-connector-macos`)
> may ask you to confirm. If you prefer running from source instead, use Option 2 below.

**Option 2 — Install from source (`pipx` / CLI):**

```bash
pipx install git+https://github.com/sumiq-dev/sumiq-brain    # once; needs Python 3.11 or later
brain connect http://localhost:3000 --code ABCD-EFGH --background   # the code: Manage projects, Connect a computer
brain connect --stop                                         # end the background connector, also at login
brain connect                                                # without --background: connected while this runs
```

- **Any folder you can open** can then be picked in the app (Manage projects, "A folder on this
  machine", Where: your computer), by its normal path. That includes a USB stick or network drive while
  it is attached. Nothing is copied or mounted, and it works the same on Linux, macOS and Windows.
- **Git uses that computer's own sign-in**, so agents pull, commit and push exactly as you would there.
- **`--only ~/code`** (repeatable) limits what the app can reach on that computer to those folders.
- **The connection starts at your computer**, so no port is opened on it. The app gives each computer a
  token of its own when it is paired with the one-time code, and keeps only a hash of it. **Remove** in
  the Computers list cuts a computer off at once.
- **`--background`** keeps it connected without a terminal: it is started at once and at every login, and
  restarted if it stops (a systemd user service on Linux, a LaunchAgent on macOS, a Startup entry on
  Windows; only Linux has been run for real). What it shares (`--only`) is remembered.
- **While the connector isn't running**, projects on that computer say so and their tools fail with a
  clear message.

A project on a connected computer works like any other: its own conversations, its place in the brain,
its code map. What agents may do there is decided in the app (the project's folder, your approvals).
File tools stay inside the project's folder; a shell command you approve runs as you on that computer.

**GitHub for projects inside the app.** Projects that live in the app's own projects folder (new or
cloned ones) have no sign-in of yours. For those, sign in under **Accounts** (GitHub, with a one-time
code you enter on github.com). The sign-in is kept by the GitHub CLI in `data/home`; repositories cloned
over SSH are pulled and pushed over https with it, and commits get your GitHub name and no-reply address
unless git already has a name.

In every project the agent is told to commit when work is done and you want it kept, to push and pull
when you ask, and never to add itself as author.

**Remove** only takes the project off the list: the folder and the notes stay. Which folders are
projects is kept in `projects.yaml` next to the settings, not in the brain.

A recipe is a saved setup: instructions, model, which tools (files/shell/web), which project folders.
File tools can't leave the recipe's folders or read secrets. Writes and shell commands need your
approval, except commands you put on the recipe's allowlist. Shell commands run as your user, so
approve them with care. Conversations are stored in `~/.local/share/ai-brain/harness/`, separately
from the brain. The chat model comes from the `chat` agent entry in the settings (or `default`).

## Without Docker

```bash
python3 -m venv .venv && .venv/bin/pip install -e ".[providers]"
brain init ~/my-brain
brain serve ~/my-brain                         # MCP on stdio for a local client
BRAIN_TOKEN=... brain serve-http ~/my-brain    # MCP over HTTP
brain config-template > ~/.config/ai-brain/config.yaml
brain ask "..." --vault ~/my-brain             # add --fanout to search multiple branches in parallel
brain import ~/docs --vault ~/my-brain --estimate  # bulk import cost estimate (drop --estimate to run; --resume <id>)
brain check ~/my-brain                         # broken links, stale indexes, …
brain refresh ~/my-brain                       # regenerate indexes after editing in Obsidian
brain garden --vault ~/my-brain --dry-run      # what the gardener would tidy; --merge enables merges/consolidation
brain misses --vault ~/my-brain                # notes agents reached only through search, not by navigating
brain questions --vault ~/my-brain             # put your test questions to the navigator and count the reads
```

## Tools

| Read | Write |
| --- | --- |
| `conventions`, `read_index`, `read_note`, `read_source`, `follow_links`, `search`, `recent`, `list_inbox`, `check` | `create_folder`, `write_note`, `edit_note`, `link`, `move_note`, `move_folder`, `remove_folder`, `merge_notes`, `mark_outdated`, `refresh_index`, `add_source` |

Every write is atomic (rolled back on error), logged to `.brain/log/` and committed to the vault's git
repository under the agent's name.

## Tests and checks

CI (`.github/workflows/ci.yml`) runs all of this on every pull request, on every push to `main`, and
the security scans again every morning. The same commands work locally.

Backend (Python 3.11+):

```bash
python3 -m venv .venv && .venv/bin/pip install -e ".[dev]"
.venv/bin/ruff check .        # lint
.venv/bin/pytest              # tests
```

Web UI (Node 24, in `web/`):

```bash
npm ci
npm run lint                  # ESLint
npm run format:check          # Prettier (npm run format fixes)
npm run typecheck             # tsc, including the tests
npm test                      # unit tests (Vitest)
npm run build                 # production build into web/out
npm run test:e2e              # end-to-end tests (Playwright); first time: npx playwright install chromium
npm run audit                 # npm audit
```

For design work, `.venv/bin/python web/e2e/stack/preview.py` (after `npm run build`) serves the UI at
<http://127.0.0.1:4321> with a made-up sample brain and no token.

The end-to-end tests build the web UI and start the real harness with it (`web/e2e/stack/server.py`,
run with `.venv/bin/python` when that exists). Only the models are stand-ins: a scripted
OpenAI-compatible server, and fake `claude` and `codex` CLIs for the sign-in and subscription flows.
No real account or API key is used, and nothing leaves the machine. They cover signing in with the
token, chatting, conversations, models and access, tools and approvals, the subscription accounts,
the brain map and accessibility.
