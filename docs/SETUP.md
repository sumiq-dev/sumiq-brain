# sumiq-brain — Step-by-Step Visual Setup Guide (v0.3.1 / Mark 1)

Get **sumiq-brain** running in under 2 minutes on **Windows**, **macOS (Apple Silicon & Intel)**, **Linux**, or **Docker (self-hosted)** — then connect **Claude Code**, **Codex**, and **Google Antigravity** to the same live plain-markdown vault.

> **Prefer watching?** The 52-second setup walkthrough video is on the **[sumiq.dev/output/sq-002 Setup tab](https://sumiq.dev/output/sq-002#setup)**.

---

## Choose how you want to run it

| Option | Best for | Requirements | OS security prompt? |
| --- | --- | --- | --- |
| **Option A — All-in-one standalone app** | Fastest local start on a laptop/desktop | None (no Docker, no Python) | Once on first start (unsigned binary) |
| **Option B — Docker (`docker run` or Compose)** | Home servers, NAS, Raspberry Pi, zero OS prompts, bundled SearXNG + Ollama | Docker Desktop / Docker Engine | None |

> **What is `BRAIN_TOKEN`?** It is **your own private password** that locks access to your self-hosted brain (you do **not** sign up for an account or get it from sumiq or any cloud provider).
> - **Standalone app:** auto-generated on first launch and saved to `~/sumiq-brain/config/mcp_token.txt` (printed in the startup window). Used only as the Bearer token when connecting external MCP apps like Claude Code or Antigravity to `http://127.0.0.1:8765/mcp` (localhost Web UI needs no login unless you pass `--require-token`).
> - **Docker / self-hosted:** **invent any long random secret yourself** (e.g. `openssl rand -hex 32` or a password manager like KeePassXC) and set it as `BRAIN_TOKEN`. That single secret protects both your Web UI login (`http://localhost:3000`) and your MCP endpoint (`http://127.0.0.1:8765/mcp`).

---

## Step 1 — Download (Option A) or Pull Image (Option B)

For the standalone all-in-one app, open **[GitHub Releases (`latest`)](https://github.com/sumiq-dev/sumiq-brain/releases/latest)** and pick your platform:

- **Windows (10/11):** `sumiq-brain-windows.exe`
- **macOS (Apple Silicon M1–M4):** `sumiq-brain-macos`
- **macOS (Intel):** `sumiq-brain-macos-intel`
- **Linux (`x86_64`):** `sumiq-brain-linux`

![GitHub Releases showing all standalone OS packages](images/setup/setup-01-github-releases.png)

*(If you're using Docker, skip downloading binaries and jump straight to [Option B — Self-Hosting with Docker](#option-b--self-hosting-with-docker).)*

---

## Option A — Standalone All-in-One App (No Docker, No Python)

Each single executable bundles the **Vault**, **MCP server (`:8765`)**, **Inbox watcher**, **Web UI (`:3000`)**, **direct local folder access**, and **connector mode (`connect`)**.

### Windows (10 / 11)
1. Double-click **`sumiq-brain-windows.exe`**.
2. Because the binary is currently unsigned (see [Code Signing Policy](CODE_SIGNING_POLICY.md)), Windows SmartScreen will prompt once — click **More info → Run anyway**.
3. Your browser opens **`http://127.0.0.1:3000/?tour=1`** automatically (no login needed on localhost).
   - Vault: `%USERPROFILE%\sumiq-brain\vault\`
   - Config: `%USERPROFILE%\sumiq-brain\config\config.yaml`
   - MCP Bearer token: `%USERPROFILE%\sumiq-brain\config\mcp_token.txt`

Optional custom folder or ports in PowerShell:
```powershell
.\sumiq-brain-windows.exe --data-dir "$HOME\my-brain" --port 3000 --mcp-port 8765
```

### macOS (Apple Silicon & Intel)
1. Pick **`sumiq-brain-macos`** (Apple Silicon) or **`sumiq-brain-macos-intel`** (Intel).
2. Either **Right-click → Open** in Finder (confirm Gatekeeper once), or run in Terminal:
   ```bash
   chmod +x ~/Downloads/sumiq-brain-macos
   xattr -d com.apple.quarantine ~/Downloads/sumiq-brain-macos
   ~/Downloads/sumiq-brain-macos
   ```
3. Your browser opens **`http://127.0.0.1:3000/?tour=1`**, with your vault in `~/sumiq-brain/vault/` and MCP token in `~/sumiq-brain/config/mcp_token.txt`.

### Linux (`x86_64`)
```bash
curl -fL -o sumiq-brain https://github.com/sumiq-dev/sumiq-brain/releases/latest/download/sumiq-brain-linux
chmod +x sumiq-brain
./sumiq-brain
```
*(Already running something on port `3000` or `8765`? Pass `--port 3100 --mcp-port 8865 --data-dir ~/my-brain` on a single line.)*

![Standalone startup terminal output showing Web UI, MCP URL, Vault path, and Claude Code setup snippet](images/setup/setup-02-standalone-launch.png)

---

## Option B — Self-Hosting with Docker

Runs unprivileged (`setpriv`), supports both **`linux/amd64` and `linux/arm64`**, triggers zero OS security warnings, and keeps all data as plain files on your host disk.

### B1. Single `docker run` command (no `git clone` needed)

**Linux / macOS:**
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

**Windows (PowerShell):**
```powershell
docker run -d --name sumiq-brain `
  -p 127.0.0.1:3000:8780 -p 127.0.0.1:8765:8765 `
  -e BRAIN_TOKEN=change-me-to-a-long-random-secret `
  -e BRAIN_HARNESS=true -e BRAIN_WATCH=true `
  -v "${PWD}\sumiq-data\vault:/vault" `
  -v "${PWD}\sumiq-data\config:/config" `
  -v "${PWD}\sumiq-data\home:/home/brain" `
  ghcr.io/sumiq-dev/sumiq-brain:latest
```

### B2. Full Docker Compose stack (adds private SearXNG web search + optional Ollama)

**Linux / macOS (or Windows Git Bash):**
```bash
git clone https://github.com/sumiq-dev/sumiq-brain.git && cd sumiq-brain
cp .env.example .env            # set BRAIN_TOKEN (e.g. openssl rand -hex 32); on Linux also set PUID/PGID
mkdir -p data
docker compose up -d
```

**Windows (PowerShell):**
```powershell
git clone https://github.com/sumiq-dev/sumiq-brain.git; cd sumiq-brain
Copy-Item .env.example .env     # set BRAIN_TOKEN to a long random secret; leave PUID/PGID at 1000
New-Item -ItemType Directory -Force data | Out-Null
docker compose up -d
```

Upgrade anytime with `docker compose pull && docker compose up -d`. Add bundled local Ollama with `docker compose --profile local up -d`.

![Docker quickstart and Docker Compose launch commands with healthy status](images/setup/setup-03-docker-launch.png)

Open **`http://localhost:3000`** and sign in with the **`BRAIN_TOKEN`** secret you chose above (it's your own local password — standalone app skips this prompt on localhost unless started with `--require-token`):

![sumiq-brain token sign-in screen in Docker mode](images/setup/setup-04-docker-signin.png)

---

## Step 3 — First Launch & 11-Step Guided Tour

On first launch, `sumiq-brain` opens the interactive **Guided Tour** (`http://127.0.0.1:3000/?tour=1`) so you can see Chat, Folders, 3D Map, Save/Undo, Gardener, and MCP in under a minute:

![First launch opening the interactive Guided Tour](images/setup/setup-05-first-launch-tour.png)

---

## Step 4 — Connect Your Models

Open **Accounts** (bottom-left sidebar) to sign in with your existing **Claude**, **ChatGPT / Codex**, or **Google Antigravity** subscriptions — or edit `config/config.yaml` to use Anthropic/OpenAI API keys or local **Ollama**.

- **Docker:** official `claude`, `codex`, and `agy` CLIs are bundled in the image.
- **Standalone app:** subscription sign-in uses the official `claude`, `codex`, or `agy` CLI installed on your machine; API keys and local Ollama work directly out of the box.

![Accounts dialog for signing in with Claude, ChatGPT, Google Antigravity, and GitHub](images/setup/setup-accounts.png)

---

## Step 5 — Connect Claude Code, Codex & Antigravity (10 Seconds)

Open **Agents & MCP → MCP Servers** in the web UI for copy-paste snippets pre-filled with your token — or run directly:

```bash
# 1. Claude Code (Streamable HTTP — token is printed at startup or in config/mcp_token.txt)
claude mcp add --transport http sumiq-brain http://127.0.0.1:8765/mcp \
  --header "Authorization: Bearer <BRAIN_TOKEN>"

# 2. Codex CLI or any local stdio MCP client (use ./sumiq-brain or .\sumiq-brain-windows.exe if not on PATH)
sumiq-brain serve ~/sumiq-brain/vault

# 3. Connect a second computer's local coding repos back to your main brain
sumiq-brain connect
```

- **Google Antigravity (`agy`):** add a Streamable HTTP MCP server for `http://127.0.0.1:8765/mcp` with header `Authorization: Bearer <BRAIN_TOKEN>` (ready-to-copy JSON is inside **Agents & MCP**).

![Two-way Agents and MCP dialog for inbound coding agents and outbound MCP tool servers](images/agents-mcp.png)

---

## Step 6 — Your Vault Is Plain Markdown on Disk

Your entire second brain is a standard folder of plain markdown notes and git commits — no proprietary database:

- **Standalone app:** `~/sumiq-brain/vault/` (Windows: `%USERPROFILE%\sumiq-brain\vault\`)
- **Docker (`docker run`):** `./sumiq-data/vault/`
- **Docker Compose:** `./data/vault/`

Open, read, edit, or back up that folder with any text or markdown editor (or standard git/file sync tools). Human edits always win.

![Freshly initialized plain-markdown vault folder tree and root index.md](images/setup/setup-06-vault-folder.png)

---

## Quick Troubleshooting

- **`Address already in use` on port `3000` or `8765`:** Pass free ports on one line: `./sumiq-brain --port 3100 --mcp-port 8865 --data-dir ~/my-brain` (or change host port mappings in Docker, e.g. `-p 127.0.0.1:3100:8780 -p 127.0.0.1:8865:8765`).
- **macOS Gatekeeper won't open the binary:** Run `chmod +x ~/Downloads/sumiq-brain-macos && xattr -d com.apple.quarantine ~/Downloads/sumiq-brain-macos`, or use Docker.
- **Linux Docker file ownership:** Set `PUID=$(id -u)` and `PGID=$(id -g)` in `.env` and run `mkdir -p data` before `docker compose up -d`.
- **Advanced setup (KeePassXC, host Ollama, recipes, bookkeeping, tests):** See **[docs/GUIDE.md](GUIDE.md)**.
