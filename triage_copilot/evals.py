"""Score a fresh run against expected labels."""

import json
from pathlib import Path
from tempfile import TemporaryDirectory

from .ingest import load_fixture
from .labels import SUCCESS
from .pipeline import run_cycle
from .quota import RateBudget
from .store import Store


def evaluate(store, golden, label_names):
    issues = {issue["id"]: issue for issue in store.issues()}
    scores, mistakes = {}, []
    for name in label_names:
        total = correct = flagged = 0
        for issue_id, expected in golden.items():
            if name not in expected:
                continue
            total += 1
            actual = issues.get(issue_id, {}).get("labels", {}).get(name, {})
            needs_review = actual.get("flag") not in SUCCESS
            matched = not needs_review and actual.get("value") == expected[name]
            flagged += needs_review
            correct += matched
            if not matched:
                mistakes.append({"issue": issue_id, "label": name, "expected": expected[name],
                                 "actual": actual.get("value"), "flag": actual.get("flag", "missing")})
        scores[name] = {"total": total, "correct": correct, "flagged": flagged,
                        "accuracy": round(correct / total, 3) if total else 0}
    return scores, mistakes


def run_eval(config, provider, fixture, golden, model=None):
    expected = json.loads(Path(golden).read_text(encoding="utf-8"))
    with TemporaryDirectory() as directory:
        store = Store(Path(directory) / "eval.db")
        store.initialize()
        store.upsert_issues(load_fixture(fixture))
        report = run_cycle(store, config, provider, RateBudget(10**6), model)
        scores, mistakes = evaluate(store, expected, [label.name for label in config.labels])
        return {"provider": provider.name, "scores": scores, "mistakes": mistakes,
                "telemetry": store.telemetry(), "deferred": report.deferred}


def to_markdown(result):
    lines = [f"Provider: {result['provider']}", "",
             "| Label | Correct | Total | Flagged | Accuracy |",
             "| --- | ---: | ---: | ---: | ---: |"]
    for name, item in result["scores"].items():
        lines.append(f"| {name} | {item['correct']} | {item['total']} | "
                     f"{item['flagged']} | {item['accuracy']:.1%} |")
    metrics = result["telemetry"]
    tokens = metrics["prompt_tokens"] + metrics["output_tokens"]
    lines.extend(["", f"{metrics['model_calls']} calls · {metrics['fallback_rate']:.1%} fallback · "
                  f"{tokens:,} {'estimated ' if result['provider'] == 'mock' else ''}tokens · "
                  f"{result['deferred']} deferred"])
    for item in result["mistakes"]:
        lines.append(f"- {item['issue']} / {item['label']}: expected {item['expected']!r}, "
                     f"got {item['actual']!r} ({item['flag']})")
    return "\n".join(lines)
