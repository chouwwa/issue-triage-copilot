"""Run the portfolio demo and print measured metrics for each labeling pass."""

import argparse
import json
from dataclasses import asdict
from pathlib import Path
from tempfile import TemporaryDirectory

from triage_copilot.ingest import load_fixture
from triage_copilot.labels import load_config
from triage_copilot.pipeline import run_cycle
from triage_copilot.providers import MockProvider
from triage_copilot.quota import RateBudget
from triage_copilot.store import Store

ROOT = Path(__file__).resolve().parents[1]


def demo(path):
    path.touch(exist_ok=False)
    store = Store(path)
    store.initialize()
    config = load_config(ROOT / "config/labels.json")
    issues = load_fixture(ROOT / "data/sample_issues.json")
    store.upsert_issues(issues)
    budget = RateBudget(1000)
    runs = []

    def run(name, provider):
        report = run_cycle(store, config, provider, budget)
        runs.append({"name": name, **asdict(report)})

    run("initial", MockProvider())
    run("unchanged", MockProvider())
    edited = {**issues[0], "body": issues[0]["body"] + " Confirmed on another machine."}
    store.upsert_issues([edited])
    run("one_issue_edited", MockProvider())
    edited["body"] += " Also reproduced with a clean profile."
    store.upsert_issues([edited])
    run("invalid_response", MockProvider({1: "out_of_set"}))
    flagged = next(issue for issue in store.issues() if issue["id"] == edited["id"])
    review = {key: {"value": label["value"], "flag": label["flag"]}
              for key, label in flagged["labels"].items() if label["flag"] == "invalid"}
    return {"provider": "mock", "cycles": runs, "review": {"issue": flagged["id"], "labels": review},
            "telemetry": store.telemetry()}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--db", type=Path, help="Keep the database at this new path for the dashboard")
    args = parser.parse_args()
    try:
        if args.db:
            result = demo(args.db)
        else:
            with TemporaryDirectory() as directory:
                result = demo(Path(directory) / "demo.db")
    except FileExistsError:
        parser.error("Choose a new database path")
    print(json.dumps(result, indent=2))


if __name__ == "__main__":
    main()
