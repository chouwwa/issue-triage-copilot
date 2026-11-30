"""Measure live Gemini labeling on the synthetic portfolio fixture."""

import argparse
import json
from dataclasses import asdict
from pathlib import Path
from tempfile import TemporaryDirectory
from time import sleep

from triage_copilot.evals import evaluate
from triage_copilot.ingest import load_fixture
from triage_copilot.labels import load_config
from triage_copilot.pipeline import run_cycle
from triage_copilot.providers import GeminiProvider, ProviderError
from triage_copilot.quota import RateBudget
from triage_copilot.store import Store

ROOT = Path(__file__).resolve().parents[1]
MODEL = "gemini-3.5-flash-lite"
GENERATION = {"thinking_level": "minimal", "max_output_tokens": 600}


class PacedBudget:
    """Wait for local RPM capacity; let a remote 429 terminate the pass."""

    def __init__(self, budget, wait=sleep):
        self.budget = budget
        self.wait = wait

    def can_spend(self, est_tokens=0):
        while not self.budget.can_spend(est_tokens):
            self.wait(self.budget.seconds_until_available() + .05)
        return True

    def record(self, tokens):
        self.budget.record(tokens)


def run_live(provider, budget):
    fixture = load_fixture(ROOT / "data/sample_issues.json")
    golden = json.loads((ROOT / "data/golden_labels.json").read_text())
    raw_config = json.loads((ROOT / "config/labels.json").read_text())
    for group in raw_config["groups"]:
        group.update(model=MODEL, generation=GENERATION)

    with TemporaryDirectory() as directory:
        config_path = Path(directory) / "live-labels.json"
        config_path.write_text(json.dumps(raw_config), encoding="utf-8")
        config = load_config(config_path)
        store = Store(Path(directory) / "live.db")
        store.initialize()
        store.upsert_issues(fixture)
        first = run_cycle(store, config, provider, budget)
        scores, mistakes = evaluate(store, golden, [label.name for label in config.labels])
        cycles = [{"name": "initial", **asdict(first)}]
        if not first.deferred and not first.fallback:
            unchanged = run_cycle(store, config, provider, budget)
            cycles.append({"name": "unchanged", **asdict(unchanged)})
            if not unchanged.model_calls and not unchanged.deferred:
                issue = fixture[0]
                issue["body"] += " The same crash occurs on a clean profile."
                store.upsert_issues([issue])
                edited = run_cycle(store, config, provider, budget)
                cycles.append({"name": "one_issue_edited", **asdict(edited)})
        return {
            "provider": provider.name,
            "requested_model": MODEL,
            "generation": GENERATION,
            "complete": (len(cycles) == 3 and cycles[2]["model_calls"] == len(config.groups)
                         and not cycles[2]["deferred"] and not cycles[2]["fallback"]),
            "cycles": cycles,
            "scores": scores,
            "mistakes": mistakes,
            "telemetry": store.telemetry(),
        }


def markdown(result):
    rows = [
        "# Live Gemini labeling",
        "",
        "Model: `" + result["requested_model"] + "`",
        "",
        "Run status: " + ("complete" if result["complete"] else "incomplete"),
        "",
        "| Cycle | Calls | Skipped | Bypassed | Deferred | Fallback |",
        "| --- | ---: | ---: | ---: | ---: | ---: |",
    ]
    for cycle in result["cycles"]:
        rows.append("| {name} | {model_calls} | {skipped} | {bypassed} | {deferred} | {fallback} |"
                    .format(**cycle))
    rows += ["", "| Baseline label | Correct | Total | Flagged |",
             "| --- | ---: | ---: | ---: |"]
    for name, score in result["scores"].items():
        rows.append(f"| {name} | {score['correct']} | {score['total']} | {score['flagged']} |")
    metric = result["telemetry"]
    p95 = metric["latency_ms_p95"]
    latency = f"{p95:.2f} ms" if p95 is not None else "unavailable"
    rows += [
        "",
        f"Provider-reported tokens: {metric['prompt_tokens']:,} prompt, {metric['output_tokens']:,} output.",
        f"Attempt p95 latency: {latency}. Fallback rate: {metric['fallback_rate']:.2%}.",
        "",
    ]
    return "\n".join(rows)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--rpm", type=int, choices=range(5, 11), default=8, metavar="5–10")
    parser.add_argument("--json", type=Path, help="Write a JSON metrics report")
    parser.add_argument("--markdown", type=Path, help="Write a Markdown metrics report")
    args = parser.parse_args()
    try:
        provider = GeminiProvider()
    except ProviderError as exc:
        parser.exit(1, f"Error: {exc}\n")
    result = run_live(provider, PacedBudget(RateBudget(args.rpm)))
    report = markdown(result)
    if args.json:
        args.json.write_text(json.dumps(result, indent=2) + "\n", encoding="utf-8")
    if args.markdown:
        args.markdown.write_text(report, encoding="utf-8")
    print(report)
    return 0 if result["complete"] else 1


if __name__ == "__main__":
    raise SystemExit(main())
