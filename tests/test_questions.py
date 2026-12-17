"""The question runner: every question goes to the navigator, the read tools write down its steps, and a
question passes when the right note was reached by navigating within the allowed reads."""

import json

import pytest

import aibrain.questions as questions
from aibrain import misses
from aibrain.engines import EngineError, Result, Task, ToolRunner
from aibrain.questions import Question, QuestionsError, judge
from aibrain.settings import Settings
from aibrain.tools import Context, call

SETTINGS = Settings.parse({"providers": {"p": {"kind": "anthropic", "api_key_env": "K"}},
                           "agents": {"default": {"provider": "p"}}})


@pytest.fixture
def brain(vault):
    with vault.transaction("agent:test", "write notes"):
        vault.write_note("topics/pity.md", "Pity", "Hard pity is at 90 pulls.", "Soft pity starts at 74. See [[rates]].")
        vault.write_note("areas/rates.md", "Rates", "Drop rates.", "The rate is 0.6%.")
        vault.write_note("areas/banners.md", "Banners", "Limited banners.", "A banner runs three weeks.")
    return vault


def navigator(scripts):
    """Stands in for the model: per question, the tool calls it makes and what it answers. The calls go
    through the real tools, with the trace the runner asked for."""
    def agent(role, prompt, vault, settings, provider=None, model=None, import_roots=None, job="", trace=None):
        assert role == "navigator" and job == questions.JOB and trace is not None
        calls, answer, *status = scripts[prompt]
        ctx = Context(actor="agent:navigator", job=job)
        ctx.trail.trace = trace
        for tool, args in calls:
            call(vault, tool, args, ctx)
        return Result(answer, status[0] if status else "done", len(calls), [t for t, _ in calls],
                      {"input_tokens": 100, "output_tokens": 10}, "p", "m")
    return agent


def ask(brain, monkeypatch, scripts, notes, **kw):
    monkeypatch.setattr(questions, "run_agent", navigator(scripts))
    asked = [Question(text, [brain.resolve(n) for n in notes[text]]) for text in scripts]
    return questions.run(brain, SETTINGS, asked, **kw)


def test_outcomes(brain, monkeypatch):
    scripts = {
        "When does soft pity start?": ([("read_index", {"path": "."}), ("read_index", {"path": "topics"}),
                                        ("read_note", {"name": "pity"})], "At 74 [[pity]]."),
        "When is hard pity?": ([("read_index", {"path": "."}), ("read_index", {"path": "topics"})],
                               "At 90 pulls, says [[pity]]."),  # the index line was enough
        "What is the drop rate?": ([("read_index", {"path": "."}), ("read_index", {"path": "projects"}),
                                    ("search", {"query": "drop rate"}), ("read_note", {"name": "rates"})],
                                   "0.6% [[rates]]."),
        "How long does a banner run?": ([("read_index", {"path": "."}), ("read_index", {"path": "topics"}),
                                         ("read_note", {"name": "pity"})], "The brain doesn't say."),
        "And the rate again?": ([("search", {"query": "rate"})], "0.6%, see [[rates]]."),  # from the snippet
        "Banners?": ([("read_index", {"path": "."})], "Ran out of turns.", "max_turns"),
    }
    notes = {"When does soft pity start?": ["pity"], "When is hard pity?": ["pity", "banners"],
             "What is the drop rate?": ["rates"], "How long does a banner run?": ["banners"],
             "And the rate again?": ["rates"], "Banners?": ["banners"]}
    seen = []
    report = ask(brain, monkeypatch, scripts, notes, progress=lambda n, row: seen.append((n, row["outcome"])))
    rows = {r["question"]: r for r in report["rows"]}
    assert (rows["When does soft pity start?"]["outcome"], rows["When does soft pity start?"]["reads"]) == ("navigated", 3)
    assert (rows["When is hard pity?"]["outcome"], rows["When is hard pity?"]["reads"]) == ("navigated", 2)
    drop = rows["What is the drop rate?"]
    assert (drop["outcome"], drop["reads"], drop["searches"]) == ("searched", 3, 1)
    assert drop["opened"] == ["index.md", "projects/index.md", "areas/rates.md"]
    assert (rows["How long does a banner run?"]["outcome"], rows["How long does a banner run?"]["reads"]) == ("not-found", 3)
    assert rows["And the rate again?"]["outcome"] == "searched"
    assert rows["Banners?"]["outcome"] == "failed" and rows["Banners?"]["status"] == "max_turns"
    assert (report["passed"], report["total"], report["model"]) == (2, 6, "p/m")
    assert report["outcomes"] == {"navigated": 2, "too-many-reads": 0, "searched": 2, "not-found": 1, "failed": 1}
    assert report["usage"] == {"input_tokens": 600, "output_tokens": 60}
    assert seen == [(n, r["outcome"]) for n, r in enumerate(report["rows"], 1)]
    assert misses.load(brain) == []  # test runs stay out of the miss log
    assert [r["passed"] for r in questions.previous(brain)] == [2]


def test_too_many_reads_and_the_limit(brain, monkeypatch):
    calls = [("read_index", {"path": p}) for p in (".", "projects", "people", "journal", "areas", "topics")]
    scripts = {"Soft pity?": (calls + [("read_note", {"name": "pity"})], "74 [[pity]].")}
    notes = {"Soft pity?": ["pity"]}
    [row] = ask(brain, monkeypatch, scripts, notes)["rows"]
    assert (row["outcome"], row["reads"]) == ("too-many-reads", 7)
    [row] = ask(brain, monkeypatch, scripts, notes, max_reads=7)["rows"]
    assert row["outcome"] == "navigated"
    assert [r["passed"] for r in questions.previous(brain)] == [0, 1]


def test_a_summary_only_counts_when_the_answer_cites_the_note(brain):
    question = Question("Hard pity?", ["topics/pity.md"])
    steps = [{"open": "topics/index.md", "index": True, "by_search": False, "shows": ["topics/pity.md"]}]
    assert judge(question, steps, "90 pulls, see [[pity]].")["outcome"] == "navigated"
    assert judge(question, steps, "90 pulls, see [[topics/pity|Pity]].")["outcome"] == "navigated"
    assert judge(question, steps, "I think 90 pulls.")["outcome"] == "not-found"
    assert judge(question, [], "No idea.") == {"outcome": "not-found", "reads": 0, "all_reads": 0,
                                               "searches": 0, "opened": []}
    assert judge(Question("?", ["topics/index.md"]), [], "see [[topics/index|Topics]]")["outcome"] == "not-found"


def test_an_unreachable_provider_stops_the_run(brain, monkeypatch):
    def down(*a, **k):
        raise EngineError("provider 'p': set K")
    monkeypatch.setattr(questions, "run_agent", down)
    with pytest.raises(EngineError):
        questions.run(brain, SETTINGS, [Question("?", ["topics/pity.md"])])
    assert questions.previous(brain) == []


def test_loading_questions(brain, tmp_path):
    with pytest.raises(QuestionsError, match="no questions at"):
        questions.load(brain)
    (brain.root / questions.FILE).write_text(questions.EXAMPLE.replace("gacha-pity", "pity")
                                             .replace("[jonas-weber, 2026-11-18-pricing-call]", "[rates, areas/banners]"))
    assert questions.load(brain) == [
        Question("When does hard pity kick in?", ["topics/pity.md"]),
        Question("Who advises us on pricing, and what did we agree in the last call?",
                 ["areas/rates.md", "areas/banners.md"])]
    other = tmp_path / "q.yaml"
    for text, message in (("- question: x\n  note: nowhere\n", "question 1: there is no note 'nowhere'"),
                          ("- note: pity\n", "question 1: needs a `question`"),
                          ("- question: x\n", "question 1: needs a `note`"),
                          ("- question: x\n  note: pity\n  answer: y\n", "unknown field\\(s\\) answer"),
                          ("question: x\n", "must be a list"), ("- [", "not valid YAML")):
        other.write_text(text)
        with pytest.raises(QuestionsError, match=message):
            questions.load(brain, other)


def test_the_tools_write_the_trace_for_both_kinds_of_engine(brain, tmp_path):
    trace = tmp_path / "trace.jsonl"
    runner = ToolRunner(brain, Task("navigator", "", "", ["read_index", "search", "follow_links"],
                                    job="questions", trace=str(trace)), [])
    runner.run("read_index", {"path": "topics"})
    runner.run("search", {"query": "rate"})
    runner.run("follow_links", {"name": "rates", "direction": "in"})
    steps = [json.loads(line) for line in trace.read_text().splitlines()]
    assert steps[0] == {"open": "topics/index.md", "index": True, "by_search": False, "shows": ["topics/pity.md"]}
    assert steps[1]["search"] == "rate" and "areas/rates.md" in steps[1]["hits"]
    assert steps[2] == {"open": "areas/rates.md", "index": False, "by_search": True, "shows": []}
    assert steps[3] == {"shown": ["areas/index.md", "topics/pity.md"]}  # its folder index and the note linking to it

    from aibrain.engines import ClaudeCodeEngine  # the vendor CLIs reach the tools through `brain serve`
    spec = SETTINGS.agent("navigator")
    args = ClaudeCodeEngine(spec, brain)._serve_args(Task("navigator", "", "", ["read_index"], job="questions",
                                                          trace=str(trace)))
    assert args[args.index("--trace") + 1] == str(trace) and args[args.index("--job") + 1] == "questions"


def test_questions_command(brain, tmp_path, monkeypatch, capsys):
    from aibrain.cli import main
    config = tmp_path / "config.yaml"
    config.write_text("providers: {p: {kind: anthropic, api_key_env: K}}\nagents: {default: {provider: p}}\n")
    base = ["questions", "--vault", str(brain.root), "--config", str(config)]
    assert main(["questions", "--vault", str(brain.root), "--example"]) == 0
    assert "- question:" in capsys.readouterr().out
    assert main(base) == 1
    assert "no questions at" in capsys.readouterr().err

    (brain.root / questions.FILE).write_text("- question: Soft pity?\n  note: pity\n- question: Rate?\n  note: rates\n")
    scripts = {"Soft pity?": ([("read_index", {"path": "topics"}), ("read_note", {"name": "pity"})], "74 [[pity]]."),
               "Rate?": ([("read_index", {"path": "."}), ("search", {"query": "rate"}),
                          ("read_note", {"name": "rates"})], "0.6% [[rates]].")}
    monkeypatch.setattr(questions, "run_agent", navigator(scripts))
    assert main(base) == 1
    out = capsys.readouterr().out
    assert "  1/2  found by navigating (2 reads): Soft pity?" in out
    assert "  2/2  found only by search (2 reads): Rate?" in out
    assert "wanted areas/rates.md; opened index.md, areas/rates.md; searched 1x" in out
    assert "1 of 2 found by navigating in 6 reads or fewer\n1 found only by search" in out

    scripts["Rate?"] = ([("read_index", {"path": "areas"}), ("read_note", {"name": "rates"})], "0.6% [[rates]].")
    assert main(base) == 0
    assert "2 of 2 found by navigating in 6 reads or fewer (last run: 1 of 2)" in capsys.readouterr().out
    assert main(base + ["--json"]) == 0
    assert json.loads(capsys.readouterr().out)["passed"] == 2

    def down(*a, **k):
        raise EngineError("provider 'p': set K")
    monkeypatch.setattr(questions, "run_agent", down)
    assert main(base) == 1
    assert "error: provider 'p': set K" in capsys.readouterr().err
