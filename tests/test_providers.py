import os
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from triage_copilot.ingest import load_fixture
from triage_copilot.labels import load_config
from triage_copilot.pipeline import run_cycle
from triage_copilot.providers import GeminiProvider, MockProvider, ProviderError, generation_config
from triage_copilot.quota import RateBudget
from triage_copilot.store import Store
from tests.test_labels import CONFIG, FIXTURE


class ProviderTests(unittest.TestCase):
    def test_generation_config_maps_budget_and_level(self):
        self.assertEqual(generation_config({"thinking_budget": 1024})["thinkingConfig"],
                         {"thinkingBudget": 1024})
        self.assertEqual(generation_config({"thinking_level": "high"})["thinkingConfig"],
                         {"thinkingLevel": "HIGH"})

    def test_gemini_request_auth_and_answer_accounting(self):
        data = {"candidates": [{"content": {"parts": [
            {"thought": True, "text": "internal"}, {"text": '{"type":"bug"}'}]}}],
            "usageMetadata": {"promptTokenCount": 90, "candidatesTokenCount": 12,
                              "thoughtsTokenCount": 42}}
        with patch("triage_copilot.providers._post_json", return_value=data) as post:
            result = GeminiProvider("test-key").generate("prompt", "gemini-2.5-pro", {"thinking_budget": 1024})
        url, headers, payload = post.call_args.args
        self.assertNotIn("test-key", url)
        self.assertEqual(headers["x-goog-api-key"], "test-key")
        self.assertEqual(payload["generationConfig"]["responseMimeType"], "application/json")
        self.assertEqual((result.text, result.prompt_tokens, result.output_tokens), ('{"type":"bug"}', 90, 54))

    def test_gemini_requires_key(self):
        with patch.dict(os.environ, clear=True), self.assertRaisesRegex(ProviderError, "GEMINI_API_KEY"):
            GeminiProvider()

    def test_pipeline_forwards_generation(self):
        config = load_config(CONFIG)
        with tempfile.TemporaryDirectory() as directory:
            store = Store(Path(directory) / "test.db")
            store.initialize()
            store.upsert_issues(load_fixture(FIXTURE)[:1])
            provider = MockProvider()
            with patch.object(provider, "generate", wraps=provider.generate) as generate:
                run_cycle(store, config, provider, RateBudget(10), "override")
        self.assertEqual(generate.call_count, 2)
        for call, group in zip(generate.call_args_list, config.groups):
            self.assertEqual(call.args[1:], ("override", group.generation))
