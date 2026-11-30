"""Command line entry point."""

import argparse
import json
import sqlite3
from dataclasses import asdict
from time import sleep

from .evals import run_eval, to_markdown
from .ingest import fetch_github_issues, load_fixture
from .labels import load_config
from .pipeline import run_cycle
from .providers import GeminiProvider, MockProvider, OpenAICompatProvider, ProviderError
from .quota import RateBudget
from .server import make_server
from .store import Store

PROVIDERS = {"mock": MockProvider, "gemini": GeminiProvider, "openai": OpenAICompatProvider}


def _parser():
    parser = argparse.ArgumentParser(description="Issue Triage Copilot")
    parser.add_argument("--db", default="triage.db")
    parser.add_argument("--config", default="config/labels.json")
    sub = parser.add_subparsers(dest="command", required=True)
    ingest = sub.add_parser("ingest")
    source = ingest.add_mutually_exclusive_group(required=True)
    source.add_argument("--fixture")
    source.add_argument("--github", metavar="OWNER/REPO")
    ingest.add_argument("--limit", type=int, default=50)
    label = sub.add_parser("label")
    label.add_argument("--rpm", type=int, default=10)
    label.add_argument("--tpm", type=int)
    label.add_argument("--loop", type=float, default=0, metavar="SECONDS")
    evaluate = sub.add_parser("eval")
    evaluate.add_argument("--fixture", default="data/sample_issues.json")
    evaluate.add_argument("--golden", default="data/golden_labels.json")
    for command in (label, evaluate):
        command.add_argument("--provider", choices=PROVIDERS, default="mock")
        command.add_argument("--model")
    serve = sub.add_parser("serve")
    serve.add_argument("--host", default="127.0.0.1")
    serve.add_argument("--port", type=int, default=8000)
    sub.add_parser("telemetry")
    return parser


def main():
    parser = _parser()
    args = parser.parse_args()
    store = Store(args.db)
    try:
        if args.command == "ingest":
            issues = (load_fixture(args.fixture) if args.fixture else
                      fetch_github_issues(args.github, args.limit))
            store.initialize()
            store.upsert_issues(issues)
            print(f"Ingested {len(issues)} issues")
            return 0
        if args.command == "telemetry":
            print(json.dumps(store.telemetry(), indent=2))
            return 0
        config = load_config(args.config)
        if args.command == "serve":
            store.issues()  # Fail before starting if ingest has not initialized the database.
            with make_server(args.host, args.port, store, config) as server:
                print(f"Serving on http://{args.host}:{server.server_port}", flush=True)
                server.serve_forever()
            return 0
        provider = PROVIDERS[args.provider]()
        if args.command == "eval":
            result = run_eval(config, provider, args.fixture, args.golden, args.model)
            print(to_markdown(result))
            return 1 if result["deferred"] or any(s["flagged"] for s in result["scores"].values()) else 0
        if args.loop < 0:
            raise ValueError("--loop must be nonnegative")
        budget = RateBudget(args.rpm, args.tpm)
        store.initialize()
        while True:
            report = run_cycle(store, config, provider, budget, args.model)
            print(json.dumps(asdict(report)), flush=True)
            if not args.loop:
                return 0
            sleep(args.loop)
    except KeyboardInterrupt:
        return 0
    except (OSError, ValueError, sqlite3.Error, ProviderError, KeyError) as exc:
        parser.exit(1, f"Error: {exc}\n")


if __name__ == "__main__":
    raise SystemExit(main())
