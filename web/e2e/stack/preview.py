"""A local preview for design work: the real harness and web UI with a made-up sample brain.

    python e2e/stack/preview.py [--port 4321]      (after `npm run build`)

Like the test stack (server.py), with two differences: the brain starts with a few dozen linked sample
notes, and no token is asked for. It only listens on 127.0.0.1 and holds nothing but invented notes.
"""

from __future__ import annotations

import argparse
import os
import subprocess
import sys
import threading
from http.server import ThreadingHTTPServer
from pathlib import Path

import server

FOLDERS = [
    ("projects/atlas", "Atlas", "A reading app that turns long documents into study plans."),
    ("projects/lantern", "Lantern", "A small focus timer with weekly reviews."),
    ("projects/brain", "Brain", "This second brain: vault, librarian and chat harness."),
]

# path, title, summary, body. Links are written the way agents write them: [[note-name]].
NOTES = [
    ("projects/atlas/atlas-goals.md", "Atlas goals", "What Atlas has to do by the spring release.",
     "Ship study plans for PDFs first. Owner: [[noor-adeyemi]]. Depends on [[spaced-repetition]] and [[pdf-extraction]]."),
    ("projects/atlas/atlas-scheduler.md", "Atlas scheduler", "How Atlas spreads reading over the days before a deadline.",
     "Works backwards from the exam date. Uses the intervals from [[spaced-repetition]]. See [[atlas-goals]]."),
    ("projects/atlas/atlas-pricing.md", "Atlas pricing", "One plan, paid yearly, free for one course.",
     "Decided in [[2026-11-18-pricing-call]] with [[jonas-weber]]. Follows [[pricing-principles]]."),
    ("projects/atlas/atlas-onboarding.md", "Atlas onboarding", "The first five minutes: add a course, drop a file, get a plan.",
     "Tested with three students, see [[2026-11-25-user-tests]]. Copy by [[mira-castell]]."),
    ("projects/lantern/lantern-timer.md", "Lantern timer", "One running timer, tied to one task, survives a reload.",
     "Built by [[tomas-ilves]]. The weekly numbers feed [[lantern-review]]."),
    ("projects/lantern/lantern-review.md", "Lantern review", "The weekly review screen: planned against done.",
     "Design by [[mira-castell]], after [[weekly-review-habit]]. Uses data from [[lantern-timer]]."),
    ("projects/lantern/lantern-offline.md", "Lantern offline mode", "Everything works without a connection; nothing leaves the device.",
     "See [[local-first]]. Raised by [[tomas-ilves]] in [[2026-12-02-planning]]."),
    ("projects/brain/brain-navigation.md", "Navigation over search", "Agents find notes by walking folder indexes, not by vector search.",
     "The core bet of the project, argued in [[index-trees]]. Compared with [[retrieval-notes]]."),
    ("projects/brain/brain-librarian.md", "Librarian", "The agent that files inbox documents into the right notes.",
     "Reads with [[pdf-extraction]], files by [[index-trees]]. Owner: [[noor-adeyemi]]."),
    ("projects/brain/brain-map.md", "Brain map", "A map of folders, notes and links in the web UI.",
     "Follows [[brain-navigation]]. Visual direction discussed in [[2026-12-06-design-review]] with [[mira-castell]]."),
    ("topics/spaced-repetition.md", "Spaced repetition", "Reviewing just before forgetting; intervals grow each time.",
     "Used by [[atlas-scheduler]]. Related: [[weekly-review-habit]]."),
    ("topics/pdf-extraction.md", "PDF extraction", "Getting clean text out of PDFs, and where it fails.",
     "Scans need OCR, which the [[brain-librarian]] does not have yet."),
    ("topics/index-trees.md", "Index trees", "Folders with one-line summaries at every level keep navigation cheap.",
     "Four levels of fifty entries reach millions of notes. Basis of [[brain-navigation]]."),
    ("topics/retrieval-notes.md", "Retrieval notes", "What embedding search is good at, and where it misleads.",
     "Kept as a fallback only. See [[brain-navigation]]."),
    ("topics/local-first.md", "Local-first software", "The app works on your device first; sync is optional.",
     "Shapes [[lantern-offline]]. Also why the brain is plain files."),
    ("topics/pricing-principles.md", "Pricing principles", "Simple, yearly, no feature gates on the core.",
     "Applied in [[atlas-pricing]]."),
    ("topics/weekly-review-habit.md", "Weekly review habit", "Twenty minutes every Friday: what was planned, what happened, what changes.",
     "Built into [[lantern-review]]."),
    ("people/noor-adeyemi.md", "Noor Adeyemi", "Product lead; owns Atlas and the librarian.",
     "Works on [[atlas-goals]] and [[brain-librarian]]."),
    ("people/mira-castell.md", "Mira Castell", "Designer; writes most interface copy.",
     "Designed [[lantern-review]] and reviews [[brain-map]]."),
    ("people/tomas-ilves.md", "Tomas Ilves", "Engineer; built the Lantern timer.",
     "Pushes for [[local-first]]."),
    ("people/jonas-weber.md", "Jonas Weber", "Advisor on pricing and sales.",
     "Joined [[2026-11-18-pricing-call]]."),
    ("areas/finances.md", "Finances", "Runway, yearly costs and what each product has to earn.",
     "Inputs for [[atlas-pricing]] and [[pricing-principles]]."),
    ("areas/health.md", "Health", "Sleep, training and the rule about no screens after eleven.", "Reviewed in [[weekly-review-habit]]."),
    ("areas/learning.md", "Learning", "What to study this quarter and how.",
     "Practised with [[spaced-repetition]]. Books are on the [[reading-list]]."),  # a link that leads nowhere
    ("areas/pricing-principles-draft.md", "Pricing principles", "An older take on how to price.",  # a second note
     "Superseded by the note in topics, see [[atlas-pricing]]."),                                  # with this title
    ("journal/2026-11-18-pricing-call.md", "Pricing call", "Call with Jonas: one yearly plan for Atlas.",
     "With [[jonas-weber]] and [[noor-adeyemi]]. Outcome in [[atlas-pricing]]."),
    ("journal/2026-11-25-user-tests.md", "User tests", "Three students tried the Atlas onboarding.",
     "Run by [[mira-castell]]. Changes in [[atlas-onboarding]]."),
    ("journal/2026-12-02-planning.md", "December planning", "What ships before the holidays.",
     "With [[noor-adeyemi]], [[tomas-ilves]] and [[mira-castell]]. Decided [[lantern-offline]] comes first."),
    ("journal/2026-12-06-design-review.md", "Design review", "Looked at a lab-instrument style for the brain map.",
     "With [[mira-castell]]. Affects [[brain-map]]."),
]


def seed(vault_path: Path) -> None:
    from aibrain.tools import Context, call
    from aibrain.vault import Vault

    vault, ctx = Vault(vault_path), Context(actor="agent:preview")
    for path, title, summary in FOLDERS:
        call(vault, "create_folder", {"path": path, "title": title, "summary": summary}, ctx)
    for body in ("See the full note later.", None):  # twice: the second pass can link to every note
        for path, title, summary, text in NOTES:
            call(vault, "write_note", {"path": path, "title": title, "summary": summary,
                                       "body": body or text, "type": "person" if path.startswith("people/") else "note"}, ctx)
    # Notes an agent reached only through search, for the list in the Gardener window: one it searched
    # for twice after looking through the folders, one where it searched straight away.
    for indexes, query, name in (((".", "projects", "projects/atlas"), "pricing advisor", "jonas-weber"),
                                 ((".", "topics"), "who knows about sales", "jonas-weber"),
                                 ((), "screens after eleven", "health")):
        asking = Context(actor="agent:navigator")
        for path in indexes:
            call(vault, "read_index", {"path": path}, asking)
        call(vault, "search", {"query": query}, asking)
        call(vault, "read_note", {"name": name}, asking)


ATLAS_MAP = """\
A reading app: it turns long documents into study plans. TypeScript, a small Node server and a React client.

## Run, test, build
- `npm run dev`: server and client with reload
- `npm test`: unit tests (vitest)

## Where things are
- `README.md`: what Atlas is and how to set it up
- `src/server/`: the API; `plan.ts` builds a study plan from a document
- `src/client/`: the React app; `Schedule.tsx` is the calendar of readings
- `src/shared/types.ts`: the types both sides use

## Conventions
- Dates are ISO strings everywhere; only the client formats them.
"""


def seed_projects(paths: dict) -> None:
    """One project with a code map (Atlas, which the sample notes are about), next to the folder of code
    that is not a project yet."""
    from aibrain.harness.projects import Projects
    from aibrain.tools import Context, call
    from aibrain.vault import Vault

    atlas = paths["workspaces"] / "atlas"
    for path, text in (("README.md", "# Atlas\n\nTurns long documents into study plans.\n"),
                       ("package.json", '{"name": "atlas", "scripts": {"dev": "node src/server", "test": "vitest"}}\n'),
                       ("src/server/plan.ts", "export function plan() {}\n"),
                       ("src/client/Schedule.tsx", "export function Schedule() { return null; }\n"),
                       ("src/shared/types.ts", "export type Reading = { day: string };\n")):
        (atlas / path).parent.mkdir(parents=True, exist_ok=True)
        (atlas / path).write_text(text, encoding="utf-8")
    for args in (("init", "-q"), ("add", "-A"), ("commit", "-qm", "Start Atlas")):  # a repository of its own
        subprocess.run(["git", "-C", str(atlas), "-c", "user.name=Preview", "-c", "user.email=preview@example.com",
                        *args], capture_output=True)
    vault = Vault(paths["vault"])
    projects = Projects(vault, paths["workspaces"], paths["config"] / "projects.yaml")
    project = projects.add("Atlas", folder="atlas")
    call(vault, "write_note", {"path": project.map_note, "title": "Atlas code map",
                               "summary": "Where things are in the Atlas code.", "body": ATLAS_MAP},
         Context(actor="agent:preview"))
    projects.record_map(project.id, "")


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--port", type=int, default=4321)
    args = parser.parse_args()
    if not (server.WEB / "out" / "index.html").is_file():
        print("web/out is missing: run `npm run build` first", file=sys.stderr)
        return 1
    server.STATE = server.WEB / "e2e" / ".preview"  # its own folder: the tests can run next to it

    search = server.serve(server.ScriptedSearch, "scripted-search")  # web_search works in the preview too
    model = ThreadingHTTPServer(("127.0.0.1", 0), server.ScriptedModel)
    model.daemon_threads = True
    threading.Thread(target=model.serve_forever, daemon=True).start()
    paths = server.prepare(f"http://127.0.0.1:{model.server_port}/v1", name="sumiq")
    seed(paths["vault"])
    seed_projects(paths)

    for name in ("BRAIN_TOKEN", "BRAIN_HARNESS_TOKEN"):
        os.environ.pop(name, None)
    os.environ.update({"BRAIN_HARNESS_DIR": str(paths["harness"]), "BRAIN_RECIPES": str(paths["config"] / "recipes"),
                       "BRAIN_WEB_DIR": str(server.WEB / "out"), "E2E_CLI_STATE": str(paths["cli"]),
                       "BRAIN_SEARXNG_URL": f"http://127.0.0.1:{search.server_port}",
                       "GIT_CONFIG_GLOBAL": str(paths["cli"] / "gitconfig")})
    from aibrain.cli import main as brain

    print(f"preview: http://127.0.0.1:{args.port}/?view=brain", file=sys.stderr, flush=True)
    server.connect_machine(args.port, None, paths["code"], name="Sample laptop")
    return brain(["harness", "--vault", str(paths["vault"]), "--config", str(paths["config"] / "config.yaml"),
                  "--host", "127.0.0.1", "--port", str(args.port)])


if __name__ == "__main__":
    sys.exit(main())
