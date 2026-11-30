"""Validate and persist changed groups within a per-process quota."""

import hashlib
import json
from dataclasses import dataclass
from time import perf_counter

from .labels import (FLAG_BYPASS, FLAG_INVALID, FLAG_MISSING, FLAG_OK, SUCCESS,
                     compose_prompt, parse_response)
from .providers import ProviderError, QuotaExceeded, estimate_tokens

HASH_FIELDS = ("title", "body", "state", "state_reason", "comments_count")


@dataclass
class CycleReport:
    issues: int = 0
    skipped: int = 0
    bypassed: int = 0
    deferred: int = 0
    model_calls: int = 0
    ok: int = 0
    fallback: int = 0
    prompt_tokens: int = 0
    output_tokens: int = 0
    quota_exhausted: bool = False


def input_hash(issue, group, provider=None, model=None):
    fields = {field: issue[field] for field in HASH_FIELDS}
    if provider is not None:
        fields["provider"] = provider
        fields["model"] = model
        fields["prompt_version"] = 1
    encoded = json.dumps(fields, sort_keys=True, separators=(",", ":"))
    return hashlib.sha256(f"{group.fingerprint}|{encoded}".encode()).hexdigest()[:16]


def _classify(provider, prompt, model, options, pending):
    start = perf_counter()
    try:
        response = provider.generate(prompt, model, options)
    except ProviderError as exc:
        status = "quota" if isinstance(exc, QuotaExceeded) else "error"
        results = {label.name: (str(exc), FLAG_MISSING, "") for label in pending}
        return status, model, results, 0, 0, (perf_counter() - start) * 1000

    try:
        payload = parse_response(response.text)
    except ValueError:
        status = "unparseable"
        results = {label.name: ("Response was not a JSON object", FLAG_INVALID, "") for label in pending}
    else:
        reason = payload.get("reason", "")
        reason = reason[:400] if isinstance(reason, str) else ""
        expected = {label.name for label in pending} | {"reason"}
        extra = payload.keys() - expected
        results = {}
        for label in pending:
            if label.name not in payload:
                results[label.name] = ("Label missing from response", FLAG_MISSING, "")
            elif extra:
                results[label.name] = ("Unexpected response keys", FLAG_INVALID, "")
            else:
                value = payload[label.name]
                results[label.name] = (value, label.validate(value), reason)
        status = "ok" if all(flag == FLAG_OK for _, flag, _ in results.values()) else "invalid"
    return (status, response.model, results, response.prompt_tokens,
            response.output_tokens, response.latency_ms)


def run_cycle(store, config, provider, budget, model=None):
    issues = store.issues()
    report = CycleReport(issues=len(issues))
    provider_name = getattr(provider, "name", type(provider).__name__)
    for queued in issues:
        for group in config.groups:
            requested_model = model or getattr(provider, "default_model", group.model)
            with store.group_transaction(queued["id"]) as (conn, issue, labels):
                digest = input_hash(issue, group, provider_name, requested_model)
                if all(labels.get(label.name, {}).get("input_hash") == digest
                       and labels[label.name]["flag"] in SUCCESS for label in group.labels):
                    report.skipped += 1
                    continue
                results, pending = {}, []
                for label in group.labels:
                    value = label.bypass_value(issue)
                    if value is None:
                        pending.append(label)
                    else:
                        results[label.name] = (value, FLAG_BYPASS, "Matched repository state rule")
                if not pending:
                    store.save_group_result(conn, issue["id"], group.name, "rule", digest, results, "bypass")
                    report.bypassed += 1
                    continue
                prompt = compose_prompt(group, issue, pending)
                estimate = estimate_tokens(prompt) + 200
                if report.quota_exhausted or not budget.can_spend(estimate):
                    report.quota_exhausted = True
                    report.deferred += 1
                    continue
                status, actual_model, predicted, prompt_tokens, output_tokens, latency = _classify(
                    provider, prompt, requested_model, group.generation, pending)
                results.update(predicted)
                budget.record(prompt_tokens + output_tokens or estimate)
                store.save_group_result(conn, issue["id"], group.name, actual_model, digest,
                                        results, status, prompt_tokens, output_tokens, latency)
                report.model_calls += 1
                report.prompt_tokens += prompt_tokens
                report.output_tokens += output_tokens
                if status == "ok":
                    report.ok += 1
                else:
                    report.fallback += 1
                if status == "quota":
                    report.quota_exhausted = True
    return report
