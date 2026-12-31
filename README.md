# sumiq-brain

**One plain-markdown second brain shared by all your AI agents — no vector DB.**

Stop losing track of what you built and what's next across **Claude Code**, **Codex**, **Antigravity**, and local models. `sumiq-brain` keeps one portable folder of plain linked markdown notes and folder indexes that agents update and navigate over MCP — or through its built-in web UI.

[Quickstart (30s)](#try-it-in-30-seconds) · [Visual Setup Guide](docs/SETUP.md) · [Connect Agents](#connect-your-agents-in-10-seconds) · [Full Guide](docs/GUIDE.md) · [Design](docs/DESIGN.md) · [Build Record (sumiq.dev)](https://sumiq.dev/output/sq-002) · **GPL-3.0**

![sumiq-brain Chat with clickable side-by-side notes](docs/images/chat-and-notes.png)

---

## Why plain markdown + folder indexes (instead of a vector DB)?

- **You actually own your memory:** One folder of plain `.md` files — edit it in any editor, back it up, or move machines by copying one folder.
- **Small context at any scale:** Agents navigate folder indexes with one-line summaries (`read_index` → `read_note` → `follow_links`), so context stays tiny even as your vault grows. SQLite FTS5 search is only a fallback, and every fallback logs a *miss* so the Gardener fixes the folder structure.
- **Reviewable & undoable:** Every agent edit is an atomic git commit with per-note diffs and one-click **Undo**. A human edit always wins.
- **Zero lock-in, zero telemetry:** Self-hosted in one container. Works with your existing **Claude**, **ChatGPT/Codex**, and **Google Antigravity** subscriptions, API keys, or local **Ollama** models — plus `local_only_paths` to keep finance/health strictly off cloud models.

---

## Try it in 30 seconds

Runs on **Windows, macOS (Apple Silicon & Intel), and Linux** — either as a **single all-in-one download** (no Docker required) or with **Docker**. Need step-by-step screenshots for every OS and Docker? See **[docs/SETUP.md](docs/SETUP.md)** (or the **[sumiq.dev Setup walkthrough](https://sumiq.dev/output/sq-002#setup)**).

### Option A — All-in-one app download (no Docker, no Python)

Download one file from **[GitHub Releases](https://github.com/sumiq-dev/sumiq-brain/releases/latest)** and double-click it:

- **Windows:** `sumiq-brain-windows.exe`
- **macOS (Apple Silicon):** `sumiq-brain-macos`
- **macOS (Intel):** `sumiq-brain-macos-intel`
- **Linux:** `sumiq-brain-linux`

Includes **Chat + Brain + MCP server + Web UI + direct local folder access + connector mode (`sumiq-brain connect`)** in one binary. First launch initializes `~/sumiq-brain/vault/` (plain markdown files) and opens **http://127.0.0.1:3000** with the guided tour automatically.

*(Binaries are currently unsigned — Windows SmartScreen "More info → Run anyway" or macOS Gatekeeper "Right-click → Open" / `chmod +x && xattr -d com.apple.quarantine` will ask once on first start. Prefer zero OS prompts? Use Docker below.)*

### Option B — Single Docker command (no `git clone` needed)

```bash
docker run -d --name sumiq-brain \
  -p 127.0.0.1:3000:8780 -p 127.0.0.1:8765:8765 \
  -e BRAIN_TOKEN=change-me-to-a-long-random-secret \
  -e BRAIN_HARNESS=true -e BRAIN_WATCH=true \
  -v "$PWD/sumiq-data/vault:/vault" \
  -v "$PWD/sumiq-data/config:/config" \
  -v "$PWD/sumiq-data/home:/home/brain" \
  ghcr.io/sumiq-dev/sumiq-brain:latest
```

Open **http://localhost:3000**, sign in with your `BRAIN_TOKEN`, and click **New here? Take a 1-minute guided tour →** (or open `http://localhost:3000/?tour=1`). Your plain markdown vault is in `./sumiq-data/vault/`.

> **What is `BRAIN_TOKEN`?** Just a private password **you choose yourself** (e.g. `openssl rand -hex 32`) — no account or API key from sumiq. In Docker it protects both the Web UI login and the MCP endpoint; in the standalone app it's auto-generated for you in `~/sumiq-brain/config/mcp_token.txt`.

### Option C — Full Docker Compose stack (adds private SearXNG web search + optional Ollama)

```bash
# Linux / macOS (or Windows Git Bash)
git clone https://github.com/sumiq-dev/sumiq-brain.git && cd sumiq-brain
cp .env.example .env            # set BRAIN_TOKEN (e.g. openssl rand -hex 32); on Linux also set PUID/PGID
mkdir -p data
docker compose up -d
```

<details>
<summary>Windows (PowerShell) commands</summary>

```powershell
git clone https://github.com/sumiq-dev/sumiq-brain.git; cd sumiq-brain
Copy-Item .env.example .env     # set BRAIN_TOKEN to a long random secret; leave PUID/PGID at 1000
New-Item -ItemType Directory -Force data | Out-Null
docker compose up -d
```

</details>

Update anytime with `docker compose pull && docker compose up -d` (or build from source with `docker compose up -d --build`).

---

## Connect your agents in 10 seconds

Open **Agents & MCP → MCP Servers** in the web UI for copy-paste setup snippets — or wire them directly:

```bash
# Claude Code (Streamable HTTP)
claude mcp add --transport http sumiq-brain http://127.0.0.1:8765/mcp --header "Authorization: Bearer <BRAIN_TOKEN>"

# Codex CLI or any local stdio MCP client (no Docker required if installed via pipx)
brain serve /path/to/vault
```

**Two-way MCP:** Connect external coding agents *into* your brain, and attach outbound MCP servers (browser, GitHub, APIs) *out* from the web UI with live connection testing and an **Everywhere** toggle.

![Two-way Agents & MCP dialog](docs/images/agents-mcp.png)

---

## Explore & maintain your vault

Browse your brain as a **3-pane Folders workspace** (collapsible tree, sortable summary cards, live side-by-side reader with clickable backlinks) or a color-coded **3D Map** — with **Light & Dark** themes and an 11-step interactive **Guided Tour**.

![3-pane Folders browser in Light theme](docs/images/brain-folders.png)

### What's included out of the box

| Capability | Details |
| --- | --- |
| **Models** | Claude subscription (`claude` CLI), ChatGPT subscription (`codex` CLI), Google Antigravity (`agy` CLI), Anthropic/OpenAI APIs, and local Ollama / OpenAI-compatible servers |
| **Auto-filing & inbox** | Drop PDFs, scans (local Tesseract OCR), Office docs, audio/video (local Whisper), or save any chat in one click — distilled into linked notes with git diffs & per-note Undo |
| **Self-maintaining Gardener** | Refreshes stale indexes, splits oversized folders, repairs broken links, and fixes navigation *misses* automatically (with optional duplicate merges & contradiction checks) |
| **Privacy & local-only paths** | `privacy.local_only_paths` blocks cloud models from reading, searching, or filing sensitive folders (finance, health) — enforced across chat, search, and MCP |
| **Daily workflow** | Hybrid voice input (native audio or auto-transcript), resumable bulk import with USD cost estimates, deterministic CSV bookkeeping ledger, and optional local-repo connector for Windows/macOS/Linux |

See **[docs/GUIDE.md](docs/GUIDE.md)** for KeePassXC secrets, host Ollama setup (Linux/Windows/macOS), bulk import, recipes, local connector binaries, CLI usage without Docker, and running tests.

---

## Built in the open

`sumiq-brain` (SQ-002) is the first open-source product from **[sumiq](https://sumiq.dev)** — built in the open to keep a live, shared overview across multiple AI agents and projects.

- **Project record & build log:** [sumiq.dev/output/sq-002](https://sumiq.dev/output/sq-002)
- **Tried it?** Open an [issue](https://github.com/sumiq-dev/sumiq-brain/issues) and tell us which agent you connected and where you got stuck — feedback directly shapes what gets built next.
- **License:** [GPL-3.0](LICENSE) · **Code Signing Policy:** [docs/CODE_SIGNING_POLICY.md](docs/CODE_SIGNING_POLICY.md)
