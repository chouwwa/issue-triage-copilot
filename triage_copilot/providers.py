"""Deterministic classifier and optional HTTP model adapters."""

import json
import os
import re
from dataclasses import dataclass
from time import perf_counter
from typing import Protocol
from urllib.error import HTTPError, URLError
from urllib.parse import quote, urlsplit
from urllib.request import HTTPRedirectHandler, Request, build_opener


@dataclass(frozen=True)
class LLMResult:
    text: str
    model: str
    prompt_tokens: int
    output_tokens: int
    latency_ms: float


class Provider(Protocol):
    name: str
    def generate(self, prompt, model, options=None) -> LLMResult: ...


class ProviderError(RuntimeError):
    pass


class QuotaExceeded(ProviderError):
    pass


def estimate_tokens(text):
    return max(1, len(text) // 4)


class MockProvider:
    name = "mock"
    default_model = "heuristic-v1"

    def __init__(self, fail_on=None):
        self.fail_on = fail_on or {}
        self.calls = 0

    def generate(self, prompt, model, options=None):
        start = perf_counter()
        self.calls += 1
        failure = self.fail_on.get(self.calls)
        if failure == "quota":
            raise QuotaExceeded("Simulated quota limit")
        if failure == "error":
            raise ProviderError("Simulated provider error")
        header, remainder = prompt.split("\n<issue>\n", 1)
        text = remainder.split("\n</issue>", 1)[0].casefold()
        if re.search(r"\b(crash\w*|fails?|regression|incorrect)\b", text):
            kind = "bug"
        elif re.search(r"\b(documentation|docs|document|guide)\b", text):
            kind = "documentation"
        elif re.search(r"\b(add|support|please implement)\b", text):
            kind = "feature_request"
        else:
            kind = "question"
        stage = "needs_triage"
        for marker, value in (("awaiting release", "fix_pending_release"),
                              ("open for review", "fix_in_review"),
                              ("investigating", "investigating"),
                              ("reproduced", "investigating")):
            if marker in text:
                stage = value
                break
        version = re.search(r"\bv?\d+\.\d+(?:\.\d+)?(?:[-.][0-9A-Za-z]+)?\b",
                            remainder.split("\n</issue>", 1)[0])
        suggestions = {"type": kind, "triage_stage": stage,
                       "affected_version": version[0] if version else "N/A"}
        requested = header.splitlines()[1]
        result = {key: "unknown" if failure == "out_of_set" else value
                  for key, value in suggestions.items() if json.dumps(key) in requested}
        result["reason"] = "Deterministic issue-text rules"
        answer = "invalid JSON" if failure == "garbage" else json.dumps(result)
        return LLMResult(answer, model, estimate_tokens(prompt), estimate_tokens(answer),
                         (perf_counter() - start) * 1000)


class _NoRedirect(HTTPRedirectHandler):
    def redirect_request(self, *args, **kwargs):
        return None


def _post_json(url, headers, payload):
    request = Request(url, json.dumps(payload).encode(),
                      {"Content-Type": "application/json", **headers}, method="POST")
    try:
        with build_opener(_NoRedirect()).open(request, timeout=120) as response:
            return json.load(response)
    except HTTPError as exc:
        try:
            if exc.code == 429:
                raise QuotaExceeded("Provider returned HTTP 429") from None
            raise ProviderError(f"Provider returned HTTP {exc.code}") from None
        finally:
            exc.close()
    except (URLError, TimeoutError, ValueError) as exc:
        raise ProviderError(f"Provider request failed ({type(exc).__name__})") from None


def generation_config(options):
    result = {"responseMimeType": "application/json"}
    for source, target in (("temperature", "temperature"), ("max_output_tokens", "maxOutputTokens")):
        if source in options:
            result[target] = options[source]
    if "thinking_level" in options:
        result["thinkingConfig"] = {"thinkingLevel": options["thinking_level"].upper()}
    elif "thinking_budget" in options:
        result["thinkingConfig"] = {"thinkingBudget": options["thinking_budget"]}
    return result


class GeminiProvider:
    name = "gemini"

    def __init__(self, key=None):
        self.key = key or os.environ.get("GEMINI_API_KEY")
        if not self.key:
            raise ProviderError("GEMINI_API_KEY is required")

    def generate(self, prompt, model, options=None):
        start = perf_counter()
        url = ("https://generativelanguage.googleapis.com/v1beta/models/"
               f"{quote(model.removeprefix('models/'), safe='')}:generateContent")
        data = _post_json(url, {"x-goog-api-key": self.key}, {
            "contents": [{"parts": [{"text": prompt}]}],
            "generationConfig": generation_config(options or {}),
        })
        try:
            parts = data["candidates"][0]["content"]["parts"]
            answer = "".join(part.get("text", "") for part in parts if not part.get("thought"))
            usage = data.get("usageMetadata", {})
            return LLMResult(answer, data.get("modelVersion", model),
                             usage.get("promptTokenCount", 0),
                             usage.get("candidatesTokenCount", 0) + usage.get("thoughtsTokenCount", 0),
                             (perf_counter() - start) * 1000)
        except (KeyError, TypeError, IndexError, AttributeError):
            raise ProviderError("Gemini returned no usable response") from None


class OpenAICompatProvider:
    name = "openai"
    default_model = "gpt-4.1-mini"

    def __init__(self, key=None, base_url=None):
        self.key = key or os.environ.get("OPENAI_API_KEY")
        self.base_url = (base_url or os.environ.get("OPENAI_BASE_URL") or "https://api.openai.com/v1").rstrip("/")
        if not self.key:
            raise ProviderError("OPENAI_API_KEY is required")
        origin = urlsplit(self.base_url)
        if (not origin.hostname or origin.username or origin.query or origin.fragment
                or (origin.scheme != "https"
                    and not (origin.scheme == "http" and origin.hostname in ("localhost", "127.0.0.1", "::1")))):
            raise ProviderError("OPENAI_BASE_URL must use HTTPS or loopback HTTP")

    def generate(self, prompt, model, options=None):
        start = perf_counter()
        options = options or {}
        payload = {"model": model, "messages": [{"role": "user", "content": prompt}],
                   "response_format": {"type": "json_object"}}
        if "reasoning_effort" in options:
            payload["reasoning_effort"] = options["reasoning_effort"]
        elif "temperature" in options:
            payload["temperature"] = options["temperature"]
        if "max_output_tokens" in options:
            payload["max_completion_tokens"] = options["max_output_tokens"]
        data = _post_json(self.base_url + "/chat/completions", {"Authorization": f"Bearer {self.key}"}, payload)
        try:
            answer = data["choices"][0]["message"]["content"] or ""
            usage = data.get("usage") or {}
            return LLMResult(answer, data.get("model", model), usage.get("prompt_tokens", 0),
                             usage.get("completion_tokens", 0), (perf_counter() - start) * 1000)
        except (KeyError, TypeError, IndexError, AttributeError):
            raise ProviderError("Chat Completions returned no usable response") from None
