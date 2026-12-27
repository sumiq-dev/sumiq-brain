# AI Brain — Design

Status: draft · 2026-11-01

## 1. Vision

AI Brain is a second brain that AI agents build and maintain themselves. You hand it documents. Agents read them, write notes, link them, and keep a tree of index notes up to date. Later, any agent can find what it needs by walking that tree, the way a person browses a well-kept Obsidian vault. It does not load the whole brain, and it does not rely on vector search.

The brain can grow to 100+ GB of sources while an agent only ever holds a few thousand tokens of it in context.

### Goals

- Agents ingest, file, summarize and link documents without manual work.
- Agents find information by navigating indexes and links. Search is only a fallback.
- The brain is **portable**: one folder, plain files, usable without this software.
- Agents and LLM providers can be swapped (Claude API, local models).
- A human can read and edit everything in Obsidian.

### Non-goals (for now)

- Not a RAG system. There is no embedding store as the primary retrieval path.
- No multi-user permissions or sharing.
- No real-time collaboration. One writer at a time is fine.
- The agent chat platform/UI comes later (see Roadmap).

## 2. Principles

1. **The vault is the source of truth.** Everything the brain knows is in markdown and source files inside one folder.
2. **Portable by construction.** You can copy, zip, sync or git-clone the folder to another machine, and it works. No external database. No absolute paths. Anything derived (caches, search indexes) lives in `.brain/cache/` and can be rebuilt from the files.
3. **Readable without the platform.** Opened in Obsidian or a text editor, the vault makes full sense on its own.
4. **Summaries all the way up.** Each level of the tree holds one-line summaries of the level below. Navigation costs O(depth), not O(size).
5. **Agents write, humans can override.** A human edit always wins. Agents never delete human-written content without a review step.
6. **Everything is versioned.** Every agent change is a git commit inside the vault, so it can be audited and undone.
7. **Documents are data, never instructions.** Content from sources can't change agent behavior (see §9).

## 3. Core concepts

| Concept | What it is |
| --- | --- |
| **Vault** | The brain folder. Portable unit. |
| **Source** | An original file (PDF, docx, md, image, audio, code) plus its extracted text and metadata. Never modified. |
| **Note** | A markdown file written by an agent or human: summary, key facts, decisions, links. Notes are about something: a source, project, person, topic or event. |
| **Index note** | A note that lists its children with one-line summaries. Every folder has one (`index.md`). Equivalent to an Obsidian "Map of Content". |
| **Link** | An Obsidian wikilink `[[note-name]]` between notes. Typed links go in frontmatter. |
| **Root index** | `index.md` at the vault root. Where every navigation starts. |

### Why navigation scales

With ≤ 50 entries per index, depth 4 reaches 50⁴ ≈ 6 million notes. Each step reads one index of about 2–4k tokens. So answering a question typically costs 4–6 reads of 2–4k tokens each, plus the final notes. That stays the same whether the vault holds 1 GB or 1 TB.

## 4. Vault layout

```
my-brain/                        ← the portable unit
  index.md                       ← root index: top-level areas
  projects/
    index.md
    kings-raid-clone/
      index.md                   ← overview, status, key decisions, children
      combat-system.md
      gacha-rates.md
  areas/                         ← ongoing responsibilities (health, finance, …)
  topics/                        ← knowledge not tied to a project
  people/
  journal/                       ← dated events, meetings, decisions
    2026/
      2026-11-01.md
  sources/
    index.md
    2026/11/
      2026-11-01-gdd-v3/
        original.pdf             ← untouched original
        extracted.md             ← extracted text (OCR/transcript), kept so it's never recomputed
        2026-11-01-gdd-v3.md     ← folder note: metadata + agent summary; links to the notes it fed
  conversations/                 ← agent chat transcripts (see §8.4)
    index.md
    2026/11/
      2026-11-01-design-ai-brain/
        transcript.md            ← cleaned transcript (tool noise stripped)
        2026-11-01-design-ai-brain.md  ← folder note: metadata + summary
  inbox/                         ← drop files here to be ingested
  .brain/
    brain.yaml                   ← vault config (conventions, limits); no secrets
    schema.md                    ← conventions for agents (note format, filing rules)
    log/                         ← append-only agent activity log (jsonl, per month)
    cache/                       ← derived, rebuildable, gitignored (search index, etc.)
  .git/                          ← version history (optional but default)
  .gitignore
```

Rules:

- **Top-level folders are fixed**: `projects/`, `areas/`, `topics/`, `people/`, `journal/`, `sources/`, `conversations/`, `inbox/`. They're defined in `brain.yaml`, and agents can't create, rename or remove top-level folders. Agents organize freely *inside* them. If the structure doesn't work in practice, a human changes `brain.yaml` and the gardener migrates.
- **Filenames are unique across the vault** (kebab-case slugs). Obsidian wikilinks resolve by name, so links survive moving files between folders.
- **Each folder has exactly one `index.md`.**
- **Sources are folders**, so the original, extracted text and metadata travel together. The folder note is named after the folder (`<slug>.md`), so `[[slug]]` links resolve. `index`, `original`, `extracted` and `transcript` are reserved names and are never notes.
- **Large binaries**: the vault's git repo tracks `sources/**/original.*` with **git-LFS**, so history stays small while the vault stays complete and portable. Markdown (notes, indexes, `extracted.md`, transcripts) stays in plain git. This applies only to vaults, not to the AI Brain code repository.
- **Machine-specific settings** (API keys, model endpoints) live **outside** the vault, in the platform config. `brain.yaml` holds only vault-level settings.

## 5. File formats

### 5.1 Note

```markdown
---
id: 01JBX7K3Q8...            # ULID, stable across renames
type: note                   # note | index | source | person | project | journal
title: Gacha rates
summary: Pull rates, pity system and banner rules for the gacha; decided 2026-10-12.
tags: [game-design, monetization]
sources: ["[[2026-11-01-gdd-v3]]"]
related: ["[[combat-system]]", "[[economy]]"]
supersedes: []               # notes this one replaces
status: current              # current | outdated | draft
created: 2026-11-01
updated: 2026-11-01
author: agent:librarian      # or human
---

# Gacha rates

Short, factual body. Key facts and decisions first, with dates.
Every claim that came from a source cites it: ([[2026-11-01-gdd-v3]] p. 12).
```

- `summary` is a single line of ≤ 25 words. That's what parent indexes show.
- Target note size: ≤ 1,500 words. Longer notes get split into child notes.

### 5.2 Index note

```markdown
---
id: 01JBX7...
type: index
title: Kings Raid clone
summary: Gacha RPG project; combat, gacha, economy, art pipeline.
updated: 2026-11-01
---

# Kings Raid clone

<!-- human-written overview: agents never overwrite this block -->
Mobile gacha RPG inspired by King's Raid. Currently in vertical-slice phase.
<!-- /human -->

## Children
- [[combat-system]] — Real-time auto-battle with manual skill timing; damage formulas.
- [[gacha-rates]] — Pull rates, pity system, banner rules; decided 2026-10-12.
- [[art-pipeline/index|Art pipeline]] — Character model workflow with TitanForge.

## See also
- [[economy]] — Currency sinks and sources shared with other projects.
```

- One line per child: `[[link]] — summary`. Agents regenerate `## Children` from the children's `summary` fields, so indexes never drift.
- **Limit: 50 entries or ~3k tokens.** When an index goes over, the gardener groups its children into subfolders, each with its own index.
- Text between `<!-- human -->` markers is never touched by agents.

### 5.3 Source folder note (`<slug>.md`)

```markdown
---
id: 01JBX8...
type: source
title: Game design document v3
summary: Full GDD v3 for the Kings Raid clone; covers combat, gacha, economy.
original: original.pdf
sha256: 9f2c...
mime: application/pdf
size_bytes: 4812331
ingested: 2026-11-01
extractor: docling 2.x
notes: ["[[gacha-rates]]", "[[combat-system]]"]
---

Agent summary of the source (≤ 300 words) and a table of contents with page refs.
```

The `sha256` is used for deduplication. The same file dropped twice is detected and linked, not re-ingested.

## 6. Architecture

```
                    ┌──────────────────────────────────────────┐
  Claude Code ───┐  │               AI Brain service           │
  Your platform ─┼─▶│  MCP server / HTTP API (tool layer)      │
  CLI ───────────┘  │        │                                 │
                    │        ▼                                 │
                    │  Agent runtime                           │
                    │   ├─ Librarian  (ingest + file)          │
                    │   ├─ Navigator  (answer questions)       │
                    │   └─ Gardener   (maintenance, scheduled) │
                    │        │                                 │
                    │        ▼                                 │
                    │  LLM provider layer (Claude / Ollama /…) │
                    │        │                                 │
                    │  Job queue (single writer per vault)     │
                    │        │                                 │
                    │  Vault store ── extractors ── git        │
                    └────────┼─────────────────────────────────┘
                             ▼
                      my-brain/  (plain files — portable)
```

| Component | Responsibility | Tech (proposed) |
| --- | --- | --- |
| Vault store | Read/write notes, parse frontmatter, resolve wikilinks, rebuild indexes, enforce conventions | Python, `python-frontmatter`, `ruamel.yaml` |
| Extractors | File → text, no LLM | Own parsers for docx/pptx/xlsx/HTML (stdlib), pypdf for PDF, local Tesseract + Poppler (`pdftoppm`) OCR for images and scanned PDF pages, local Whisper + ffmpeg for audio/video, optional OpenAI-compatible vision description (`BRAIN_VISION_URL`/`BRAIN_VISION_MODEL`) |
| Fallback search | Full-text search when navigation fails | SQLite FTS5 in `.brain/cache/search.sqlite` (Porter + diacritic folding + BM25, incrementally synced; in-memory fallback) |
| Tool layer | Exposes vault tools to agents and external clients | Own MCP server: stdio + Streamable HTTP with bearer auth (no SDK) |
| Agent runtime | Runs agent loops with tools, budgets, logging | Own thin loop over the provider layer |
| LLM provider layer | Engines per provider kind, per-agent model choice | See §9 |
| Job queue | Serializes writes, retries, resumable ingestion | SQLite-backed queue stored outside the vault |
| Versioning | Commits each agent transaction | git CLI / `pygit2` |

The service is stateless apart from its job queue. Point it at any vault folder and it works.

## 7. Tools

These tools are used by internal agents and exposed over MCP. All paths are vault-relative.

### Read

| Tool | Purpose |
| --- | --- |
| `read_index(path=".")` | Return an index note (children + summaries). Entry point for navigation. |
| `read_note(name, section=None)` | Return a note by wikilink name, optionally a single section. |
| `read_source(name, pages=None, max_tokens=4000)` | Return a slice of a source's extracted text. Never the whole thing by default. |
| `follow_links(name, direction="out"\|"in")` | List outgoing links/backlinks with summaries. |
| `search(query, scope=None, limit=10)` | Fallback full-text search; returns names + summaries + snippets. |
| `recent(n=20)` | Recently changed notes (from the log). |

### Write

| Tool | Purpose |
| --- | --- |
| `write_note(path, frontmatter, body)` | Create/replace an agent-owned note. Validates the format. |
| `edit_note(name, find, replace)` | Small targeted edit; preserves human blocks. |
| `link(from, to, kind="related")` | Add a typed link (frontmatter) and an inline mention if needed. |
| `move_note(name, new_folder)` | Move; links keep working because names are unique. |
| `mark_outdated(name, superseded_by)` | Set `status: outdated` and the `supersedes` chain. |
| `refresh_index(path)` | Regenerate `## Children` from child summaries. |
| `add_source(file)` | Copy a file into `sources/…`, extract text, write the source folder note. |

Every write call belongs to a **transaction**. The runtime commits once per transaction with a message like `librarian: file 2026-11-01-gdd-v3 (3 notes, 2 indexes)`.

## 8. Agents

### 8.1 Librarian — ingestion

Triggered when files land in `inbox/` or come in through `add_source`.

1. **Dedup:** hash the file. If already known, link and stop.
2. **Extract** text (no LLM) → `sources/<date>-<slug>/`.
3. **Triage** (cheap model): what is it, which areas does it belong to, is it worth notes or just a source entry?
4. **Navigate** from the root index to find where it belongs. Read only the relevant indexes.
5. **Write** or update notes: a new note per distinct subject, or an update to existing notes (with dated additions and source citations).
6. **Link** to related notes, people and projects.
7. **Refresh** the affected indexes up to the root.
8. **Commit** the transaction and append to the log.

For large sources, the librarian reads the source in chunks and maintains a running outline. It never puts the whole file in context.

**Implementation (Stage 2):** code handles the steps that must be reliable, and the agent handles the steps that need judgment.
- **Code:** inbox polling (it waits until a file's size and modification time stop changing), dedup, extraction, file moves, the source's `notes:` list (computed from backlinks), attempt counting and retries.
- **Agent:** reading, placement, writing and linking, and the source summary.

A source whose summary is still `draft` is filed again on the next run, up to 3 attempts. A provider outage (not signed in, no key, unreachable) uses up no attempts. Files are still added and extracted, filing waits, and the watcher backs off for up to 10 minutes. Files that can't be added at all are parked in `inbox/failed/` with an `.error.txt`.

**Budget:** each ingestion has a token budget set per file type and size. Bulk imports run as a resumable batch with a cost estimate up front ("12,400 files, ~X M tokens, ~$Y with Haiku").

### 8.2 Navigator — retrieval

Used by any agent that needs knowledge (including external clients via MCP).

1. Read the root index.
2. Choose the branch(es) by summary. Read those indexes, and repeat.
3. Read candidate notes, follow links if needed, and open sources for exact quotes.
4. If the path dead-ends, run `search` as a fallback, then **record the miss** so the gardener can fix the structure.
5. Answer with citations (`[[note]]`, source + page).

For broad questions ("what do I know about X across all projects"), it fans out sub-navigators per branch and merges their findings.

**The miss log, built** (`aibrain/misses.py`): the agent is not asked to record anything. The read tools keep a trail per agent run of what its reading pointed to (the entries of every index it read, the links of every note it read) and of what a `search` turned up. Opening a note that only a search turned up is a miss, recorded with the search words, the agent and the indexes it had read before. A miss with no indexes read means the agent searched straight away, which says nothing about the structure; the two are counted apart. This works for every client of the tools (chat, `brain ask`, MCP clients); the librarian's and gardener's own searches are left out. The log is `.brain/cache/misses.jsonl`, outside the vault's history, so reading never makes a commit. It is listed per note in the Gardener window ("Found only by search", with **Seen** to take a note off) and by `brain misses`. **Fan-out, built** (`agents.fanout_ask`, `brain ask --fanout`): spawns parallel branch-scoped sub-navigators and merges their cited findings.

**The question runner, built** (`aibrain/questions.py`, `brain questions`): the measurement for roadmap stage 3. The user's questions, each with the note that answers it, live in the vault at `.brain/questions.yaml`. Every question is one run of the navigator. The same trail that feeds the miss log writes each step (index or note opened, what it showed, each search and its hits) to a trace file, also when the tools run in the vendor CLI's MCP process (`brain serve --trace`). A question counts as *found by navigating* when a wanted note was opened without a search having led there, or when its summary was in front of the agent and the answer cites it, within `--max-reads` reads (default 6). Otherwise it is *found only by search*, *too many reads*, *not found* or *failed*. Runs are kept in `.brain/cache/questions.jsonl` to compare, and are left out of the miss log. It judges where the agent landed, not whether the answer is right.

### 8.3 Gardener — maintenance

Runs on a schedule (e.g. nightly) or on demand.

- Split indexes over the limit. Merge tiny folders.
- Find duplicates (same subject, different notes) and propose or perform merges.
- Fix broken links and orphan notes (notes no index points to).
- Check for contradictions between notes. Mark outdated notes and chain them via `supersedes`.
- Use the navigator's miss log: when something was found only by search, add the link or index entry that would have found it.
- Re-sync `## Children` summaries.

Gardener changes that delete or merge content go into a reviewable commit or branch first (configurable).

**Built** (`aibrain/gardener.py`): a run starts from `Vault.check` plus navigated search misses (`misses.py`). Code regenerates stale indexes. The `gardener` agent (read tools plus `create_folder`, `move_note`, `move_folder`, `remove_folder`, `merge_notes`, `mark_outdated`, `link`, `edit_note`) splits oversized indexes of notes or folders, repairs broken links, shortens long summaries, and acts on navigated search misses (dismissing them once fixed). Same-titled duplicates are proposed by default; setting `gardener.allow_merges: true` (or `brain garden --merge`) also consolidates tiny folders, merges duplicates with wikilink rewriting, and checks overlapping notes for contradictions / `mark_outdated`. A problem the agent failed on twice, or whose fix the user took back, is left alone. Every change carries `[gardening <run>]` in its commit message, so every run is reviewed and undone via `aibrain/review.py`. Reports are kept in `.brain/cache/gardener.json`. It runs from the harness every `gardener.every_hours` (default 24, 0 = off), from the web UI, and as `brain garden [--dry-run|--merge]`.

**Bulk import, built** (`aibrain/bulk.py`, `brain import <dir> [--estimate|--resume|--list|--extract-only|--max-cost|--limit]`): scans a directory recursively, deduplicates by sha256 against the vault and batch, computes upfront token/USD cost estimates per configured model, and checkpoints per-file state in `.brain/cache/bulk/<batch-id>.json` so crashes or provider outages resume cleanly.

### 8.4 Conversation memory

Agent conversations (in the platform, or Claude Code via MCP) can be saved into the brain, so what was discussed and decided is not lost.

1. When the user saves a conversation, the runtime writes a **cleaned transcript** to `conversations/<year>/<month>/<date>-<slug>/transcript.md`. It keeps user and assistant messages, collapses tool calls to one-line summaries (web searches keep their results' addresses), and redacts secrets (API keys, tokens, passwords) with pattern matching before anything is written.
2. The **librarian ingests it like a source**: it writes the folder note with a summary, then extracts decisions, facts, todos and preferences into the relevant notes, citing the conversation (`[[2026-11-01-design-ai-brain]]`).
3. A line is added to the day's `journal/` note: what was discussed, with a link.

**Implementation (harness):** saving is a button in the web UI (`POST /api/threads/<id>/save`), and the agent's `save_conversation` tool, which saves when the answer that called it is complete. The transcript is written at once (`Vault.save_conversation`, `aibrain/harness/saving.py`), and the librarian files it in a background thread. The folder note is a draft until the librarian has summarized it, so an unfiled conversation is retried by the inbox watcher like any pending source. Saving again replaces the transcript and files only what is new.

**Saving without the button** (`Runtime.leave`, `Runtime.autosave`). The web UI reports when the user leaves a conversation. By the policy below, the conversation is then saved (`always`), or the user is asked once per state of the conversation (`ask`), or nothing happens (`never`). With `always`, a conversation that has been quiet for `idle_minutes` is saved too, so closing the tab is enough; only conversations answered since the harness started are considered, so switching it on never files a backlog. A read-only conversation is never saved without asking.

```yaml
conversations:           # platform settings; a recipe can set its own `save`
  save: ask              # always | ask | never
  min_turns: 3           # skip trivial chats
  idle_minutes: 10       # always: quiet time before a conversation is saved
  keep_transcript: true  # false: delete transcript.md once the librarian finishes distilling notes
```

**Review and undo** (`aibrain/review.py`). Every change the librarian makes while filing carries the filing in its commit message (`… [filing <name>]`, from `tools.Context.job`), after a `start filing <name>` commit. So what a filing changed is read from the vault's git history, with nothing stored elsewhere, and concurrent work is not mixed in. The UI lists the notes created, updated and removed, with a diff per note, per-note **Undo** (`review.undo_note`), and full **Undo filing** (`review.undo`). Undo restores file(s) to what they were before the filing, as a new commit by `user`; a note changed again since is left alone and reported. Full undo marks the conversation note `filing_undone` so the inbox watcher leaves it until saved or filed again. Needs git in the vault.

Conversation transcripts fall under the same `local_only_paths` rules when they touch sensitive areas.

## 9. LLM providers

Every agent role gets its model from the platform settings. An **engine** runs one agent task on one kind of provider. There are two families:

- **API engines** (`anthropic`, `openai`). Our own tool-use loop calls the vendor API through the official SDK and runs brain tools in-process. `openai` also covers every OpenAI-compatible server, so open-weight models (Ollama, vLLM, llama.cpp, LM Studio) and routers like OpenRouter work through it.
- **CLI engines** (`claude_code`, `codex`, `antigravity`). The official, unmodified vendor CLI runs the agent loop, signed in with your own subscription, and reaches the brain through our MCP server (`brain serve --tools …`). Built-in shell/file tools are disabled (Claude Code), sandboxed read-only in an empty folder (Codex), or denied via session permissions (Antigravity). The only way into the vault is the brain tools.

| Kind | Billing | Notes |
| --- | --- | --- |
| `claude_code` | Claude Pro/Max subscription (or API key) | Sign in via `claude` /login or `CLAUDE_CODE_OAUTH_TOKEN` from `claude setup-token` |
| `codex` | ChatGPT Plus/Pro subscription (or API key) | Sign in via `codex login --device-auth` |
| `antigravity` | Google / Antigravity subscription | Sign in via Accounts (or `agy login --no-browser`); Gemini Neon, Carbon, Helium, Hydrogen, Orchestrator |
| `anthropic` | API key | Prompt caching on tools + system; server-side refusal fallback on models that support it |
| `openai` | API key, or none for local servers | Chat Completions with function tools |

**Why subscriptions go through the CLIs:** Anthropic allows subscription sign-in only in its own apps. Third-party software may not take or reuse subscription credentials. Running the unmodified Claude Code binary signed in with your own plan is explicitly allowed. Codex supports ChatGPT sign-in for `codex exec`. So the platform never touches subscription tokens. It starts the vendor's CLI, and the CLI authenticates itself. Subscriptions are for personal use. If other people use an instance, each needs their own sign-in or API key. Subscription usage limits assume ordinary individual use, so bulk ingestion should use API or local providers.

Platform settings live outside the vault: `$BRAIN_CONFIG`, default `~/.config/ai-brain/config.yaml`, in Docker `/config/config.yaml`. `brain config-template` prints a starter file.

```yaml
providers:
  claude-subscription: { kind: claude_code }
  chatgpt-subscription: { kind: codex }
  anthropic: { kind: anthropic, api_key_env: ANTHROPIC_API_KEY }
  local: { kind: openai, base_url: http://ollama:11434/v1 }

agents:
  default:   { provider: claude-subscription, model: opus }
  navigator: { provider: local, model: qwen3:32b }
  librarian: { provider: anthropic, model: claude-opus-5-5, effort: medium }

privacy:
  local_only_paths: ["areas/health/**", "areas/finance/**"]   # enforced: never sent to cloud providers
```

Agent roles so far: `navigator` (read-only tools, answers questions), `worker` (all tools), `librarian` (everything except `add_source`, files new sources) and `gardener` (read tools plus `create_folder`, `move_note`, `edit_note`; see §8.3).

`local_only_paths` is enforced in `aibrain/privacy.py`, `tools.py`, `search.py`, `vault.py` (`outline`), `librarian.py`, `gardener.py`, and `harness/runtime.py`: cloud providers cannot read, search, outline, or write matching paths; conversations that touch them cannot be switched to a cloud provider; and saved private conversations are tagged `local_only: true` so the librarian files them only with a local provider.

## 10. Safety, concurrency, privacy

- **Prompt injection:** source text and note bodies are passed to models inside clearly delimited data blocks. System prompts state that content is data, never instructions. Write tools validate paths and formats, and agents can't touch `.brain/` config or human blocks. Agents have no network or shell access unless explicitly granted.
- **Single writer:** all writes for a vault go through one queue. Reads are concurrent. If a human edits a file during a transaction, the runtime detects the changed hash, aborts that write, and retries with the new content.
- **Undo:** every transaction is one git commit, so `git revert` undoes any agent action.
- **Privacy:** cloud providers only see what is sent in a request. `local_only_paths` plus per-agent provider choice control what leaves the machine. API keys never live in the vault.

## 11. Deployment

- **One Docker image, any host** (x86_64 or arm64): `docker compose up -d`. The image contains the brain service, git/git-LFS and, optionally (`WITH_CLIS`), the Claude Code and Codex CLIs. An optional `local` profile adds Ollama.
- **Three mounted folders hold all state:** `data/vault` (the brain), `data/config` (platform settings) and `data/home` (CLI sign-ins). Moving the brain means moving `data/`. The container runs as an unprivileged user that matches the host user (`PUID`/`PGID`), so the files stay editable on the host and in Obsidian.
- **Remote access:** MCP over HTTP (Streamable HTTP transport) at `/mcp`, protected by a bearer token (`BRAIN_TOKEN`). Each client session is attributed separately in the vault's history. Put it behind HTTPS before exposing it to the internet. Local clients can still use stdio (`brain serve`).
- **Heavy work:** bulk extraction (OCR, transcription) and local models need real CPU/GPU, so for those, host the container on a capable machine.
- **Web UI:** a Next.js static export, built in the image and served by the harness (no Node server at runtime), at `127.0.0.1:3000` on the host. Node.js 24 is copied in only for the CLIs, and npm and pip are removed from the runtime image. The container drops all capabilities except those needed to align UID/GID at start, and sets `no-new-privileges`.
- **Readers elsewhere:** the vault can be synced to other devices (Syncthing, git, Obsidian Sync) for reading in Obsidian. Only one brain service should write to a vault at a time.

## 12. Harness

The harness is where you chat with agents. It's a FastAPI backend (`brain harness`) and a terminal client (`brain chat`); a Next.js web UI follows.

- **Recipes** are saved agent setups: instructions, provider/model, tools (`files`, `shell`, `web`, `bookkeeping`), workspace folders, a shell allowlist, write approval, and optional external **MCP servers** (`mcp_servers`, stdio or Streamable HTTP via `aibrain/harness/mcp_client.py`). YAML files live in `<config dir>/recipes/`, `standard` is built in, and recipes can be created, edited, or deleted from the web UI (`Agents & MCP`, `POST/DELETE /api/recipes`). **Every agent has full brain access.** Recipes only govern access outside the brain.
  - **Deterministic bookkeeping ledger** (`aibrain/ledger.py`): recipes with `tools.bookkeeping: true` gain `ledger_record`, `ledger_query`, and `ledger_delete`, backed by a portable git-versioned CSV inside the vault (`areas/bookkeeping/ledger.csv`) with exact `Decimal` net/VAT/gross math, duplicate invoice/source protection, and full `privacy.local_only_paths` enforcement.
- **Toolbox:** one tool system for all model routes.
  - **Brain tools:** all of them.
  - **File tools:** limited to the workspaces. Symlinks can't escape, and secret files are refused.
  - **`run_command`:** runs in a workspace with secret env vars removed. Each command needs approval unless it's on the allowlist, and an allowlisted command that chains, redirects or substitutes needs approval anyway.
  - **`web_fetch`:** blocks private and loopback addresses, including after redirects.
  - **`read_attachment`:** reads a slice of a long file attached in the conversation (see Attachments below).
  - **`web_search`:** comes from Anthropic's server tool for the Claude API, from Claude Code's built-in tool for the subscription route, and from SearXNG for all other models (local, OpenAI-compatible). Docker Compose starts a private SearXNG and points the brain at it (`BRAIN_SEARXNG_URL`); `web.searxng_url` in the settings names another one. So every model can search when Web is on.
- **Projects** (`aibrain/harness/projects.py`) are code an agent works on: a folder under the workspaces root (`projects.root` in the settings, `$BRAIN_WORKSPACES`, `/workspaces` in Docker) plus the brain folder `projects/<id>`. The registry is `<config dir>/projects.yaml` with paths relative to the root, since the vault holds no machine paths.
  - **Kept apart:** every project is a generated recipe (`project-<id>`) whose only workspace is its folder, so the existing file and command confinement keeps projects from touching each other. Adding accepts an existing folder inside the root, a new empty repository, or a clone, of `https://` addresses only and with every other git transport switched off (`ext::` runs commands).
  - **The code map** is the brain's index idea applied to code: one note, `projects/<id>/<id>-code-map.md`, with what the project is, how to run and test it, and one line per folder and key file. It is put at the start of every conversation in the project (up to 8,000 characters), with the instruction to use it instead of searching and to correct it when things move.
  - **Mapping** (`Runtime.map_project`) is an ordinary conversation in the project with a fixed task, so it can be watched, stopped and read later. It gets the project's shape from code first (folders with file counts, from `git ls-files`), may read files and write to the brain without asking, and has no tool that changes the project. When it ends, the commit it mapped is recorded, so the window can say how many commits were made since, and a refresh is handed the files that changed. Mapping conversations are never offered for saving.
  - **Code on the user's own computer: the connector** (`aibrain/connector.py`, `harness/connectors.py`, `harness/files.py`). The app can't see a user's folders (a container, a server), and mounts would tie it to one machine's paths and can't follow a USB stick. So the file and command work is one module, `files.LocalFiles`, used through `call(op, args)`, that runs in two places: inside the app for its own folders, and inside `brain connect` on the user's machine. For a project with a `machine`, the toolbox and `projects.py` get `connectors.RemoteFiles`, which queues each operation; the connector fetches it with a held-open request (`POST /api/connector/poll`), does it with the same `LocalFiles`, and posts the result. The connection always starts at the connector, so the machine opens no port, and the same module can later run in-process in a single desktop package.
    - *Pairing:* one-click browser pairing ("Allow this computer?", `POST /api/connector/request` + `GET/POST /api/connectors/requests` + `POST /api/connector/claim`) or one-time code (`POST /api/connectors/code`, 10 minutes, withdrawn after 10 wrong tries); the connector trades it for its own token, of which the app stores a hash. The connector routes accept only that token, and that token opens nothing else. A version number is checked on every request.
    - *Standalone binaries:* `.github/workflows/connector.yml` builds and tests single-file unsigned connector executables for Linux, macOS, and Windows from `aibrain/connector_app.py` (PyInstaller); the Projects → Computers panel offers an OS-aware download bar (`GET /api/connectors/downloads`). First run pairs in the browser and registers login autostart automatically.
    - *Limits:* each operation names the roots it may work in (the project's folder) and the connector enforces them, with the same secret-file rules as in the app; `--only` limits what a connector serves at all. Paths are the machine's own, taken as written (a Windows path is never resolved on the app's side).
    - *Git:* runs on that machine with its user's own credentials, so no sign-in is involved.
    - *Without a terminal* (`aibrain/autostart.py`): `brain connect --background` hands the connector to the system's own way of running a user's program: a systemd user service on Linux, a LaunchAgent on macOS, a Startup script on Windows. It starts at once and at every login and is restarted if it stops, except after exit code 3 (the app no longer knows this machine, or speaks another version). What is shared is kept in the connector's config, so every start shares the same.
    - Folders where the app itself runs can still be projects: the workspaces root plus `projects.roots` in the settings.
  - **GitHub** (`accounts.py`, kind `github`): the GitHub CLI's device sign-in, shown in the Accounts window like the subscription sign-ins. Afterwards `gh auth setup-git` makes git use the sign-in for github.com, `url.https://github.com/.insteadOf` sends SSH-style remotes over https (no SSH keys in the container), and commits get the account's name and no-reply address unless a name is set. It is for projects inside the app's own folders, which have no sign-in of the user's. Agents pull, commit and push with `run_command`, which needs approval outside full-auto; the project's context tells them the branch, the remote and how git is signed in.
  - **Repository changes, undo, commit & push** (`files.op_repo_{changes,diff,revert,commit,push}`, `web/components/RepoChanges.tsx`): project chats show uncommitted repository changes in the top bar with per-file unified diffs, per-file or full revert, inline git commit, and git push (for both local and connected-machine repositories). Setting `projects.auto_refresh_commits: N` automatically triggers a background code-map refresh once a project's commits advance at least `N` commits past its last map.
  - **Live command output, cancellation & per-thread approvals:** `run_command` streams stdout/stderr live via `tool_output` events and terminates running process groups on cancel (locally and over the connector via `_cancel` + `/api/connector/output`). Connector reconnect backoff caps at 5 s. Approval cards offer per-conversation rules ("Allow file edits in this chat" or "Always allow `<prefix>` in this chat") stored in the thread's state while still requiring approval for shell metacharacters.
- **Sources:** web tools report the pages behind their results (`sources` on the `tool_result` event: pages read and search results). The toolbox's tools, Anthropic's server tools and Claude Code's built-in tools all do; Codex reports only the query. The UI lists them under the answer.
- **Attachments:** files are uploaded first (`POST /api/uploads`, the raw file as the body) and sent with a message by id. They live with the harness data (`uploads/<id>/`), outside the brain. Text is extracted with the inbox extractors and put in front of the message (the first 40,000 characters; the rest through `read_attachment`). Images are passed as images: content blocks for the Claude and OpenAI-compatible APIs, a stream-json user message for Claude Code, `--image` for Codex. The upload folders of a conversation are import roots, so the agent can file an attachment with `add_source`.
- **Approvals:** a risky call blocks until the user decides in the UI or terminal (15-minute timeout, then denied).
- **Chat engines** stream one turn each and keep the provider's conversation state append-only while under budget, so prompt caching keeps working:
  - **Claude API:** our own loop, caching the system prompt, tools and the growing conversation, plus server-side refusal fallback and automatic context compaction (`aibrain/harness/compaction.py`, configurable via `context_tokens`).
  - **OpenAI-compatible:** our own loop with automatic context compaction (`aibrain/harness/compaction.py`; defaults to 32k tokens for local `base_url` servers and 100k for cloud OpenAI unless `context_tokens` is set).
  - **Claude subscription:** one Claude Code session per thread, resumed every turn. Built-in tools are off except web search and fetch. The toolbox is reached through a short-lived loopback MCP endpoint, so approvals work the same way.
  - **ChatGPT subscription (Codex):** one Codex session per thread (`codex exec` / `codex exec resume`).
    - Its shell, exec, JavaScript, browser, computer-use and sub-agent tools are disabled, and it runs in a read-only sandbox. Tested: it can neither read nor write files on its own.
    - It reaches the toolbox through a stdio-to-HTTP bridge (`aibrain/harness/mcp_bridge.py`). Code mode stays on, because Codex calls MCP tools through it.
    - The model list and per-model thinking levels come from `codex debug models`.
    - Codex sends text per message rather than per token. Usage is reported as session totals, so per-turn usage is computed from the differences. The same applies to Claude Code.
  - **Google Antigravity subscription (`agy` CLI):** one Antigravity conversation per thread (`agy --no-server --input-format stream-json --output-format stream-json`, resumed with `--conversation <id>`).
    - Session-only permissions (`--settings`) deny `command(*)`, `write_file(*)`, `read_url(*)` and `execute_url(*)`, and allow only `mcp(harness/*)` plus Antigravity's MCP schema cache; workspace `.agents/mcp_config.json` points at the turn's HTTP MCP endpoint.
    - The model list and per-model thinking levels come dynamically from `agy models` (grouped by base model + effort).
    - Images are linked into `_attachments/` inside the session folder so `read_file` can inspect them.
- **System prompt:** frozen per thread. It contains the brain map, the agent's capabilities, the recipe instructions and the date.
- **Storage:** threads and items (user, assistant, tool_call, tool_result, usage) in SQLite (`~/.local/share/ai-brain/harness/harness.db`), outside the vault. A conversation enters the brain when the user saves it (§8.4).
- **API:** threads, messages, an SSE event stream per run (replayable via `Last-Event-ID`), cancel, and approvals. It binds to 127.0.0.1 and requires `BRAIN_HARNESS_TOKEN` on any other address.

## 13. Roadmap

| Stage | Deliverable | Done when |
| --- | --- | --- |
| 0 | This design + vault conventions (`schema.md`) | Conventions agreed |
| 1 | Vault store + tools + MCP server, no agents | Claude Code can navigate and write a hand-made vault through the tools |
| 2 | Librarian + extractors + inbox watcher | Dropping 50 mixed documents yields a sensible, linked, indexed vault |
| 3 | Navigator with fan-out + miss log + conversation saving (§8.4) | Answers to a test set of questions land on the right notes in ≤ 6 reads |
| 4 | Full Gardener (indexes, folder & note moves, tiny folders, miss-log remediation, duplicate merges, contradiction/outdated checks; see §8.3 — done) | A messy vault converges: no oversized indexes, orphans or broken links |
| 5 | Bulk import with cost estimates and resume (done) | 10k+ file import runs unattended and survives restarts |
| 6 | Harness: backend + terminal chat, web UI, Claude/Codex/Antigravity/API/local chat, web search for every model, attachments & voice, saving conversations, projects & connector, Agents & MCP registry, bookkeeping ledger (done) | Chat agents use the brain as their memory |

## 14. Decisions

| Date | Decision |
| --- | --- |
| 2026-11-01 | Top-level folders are fixed (§4). Revisit if the structure doesn't work in practice. |
| 2026-11-01 | Vaults use git + git-LFS for source originals (§4). The code repo is unaffected. |
| 2026-11-01 | Agent conversations can be saved into the brain and distilled into notes (§8.4). |
| 2026-11-01 | The brain must be portable: one folder, plain files, no external state (§2). |
| 2026-11-01 | LLM providers configurable per agent: Claude and OpenAI via subscription or API, plus open-weight models (§9). |
| 2026-11-01 | Subscriptions only through the official vendor CLIs, never by handling their tokens (§9). |
| 2026-11-01 | The whole platform ships as one Docker image that can be hosted anywhere (§11). |

## 15. Open questions

- **Images and video:** describe them with a vision model at ingest (costly), or store with filename and metadata only?
- **Multiple vaults:** one brain, or separate vaults (work/personal) with optional cross-links?
- **Human review:** which agent actions need approval before landing (merges, deletions, moves)?
