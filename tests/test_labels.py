import json
import tempfile
import unittest
from pathlib import Path

from triage_copilot.ingest import load_fixture
from triage_copilot.labels import LabelConfigError, compose_prompt, load_config, parse_response

CONFIG = Path("config/labels.json")
FIXTURE = Path("data/sample_issues.json")
GOLDEN = Path("data/golden_labels.json")


class LabelTests(unittest.TestCase):
    def setUp(self):
        self.config = load_config(CONFIG)
        self.raw = json.loads(CONFIG.read_text())
        self.label = self.raw["groups"][0]["labels"][0]

    def load_edited(self, value=None):
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "config.json"
            path.write_text(json.dumps(self.raw) if value is None else value, encoding="utf-8")
            return load_config(path)

    def test_config_loads(self):
        self.assertEqual([label.name for label in self.config.labels],
                         ["type", "affected_version", "triage_stage"])

    def test_duplicate_cards(self):
        self.label["cards"].append(self.label["cards"][0])
        with self.assertRaises(LabelConfigError):
            self.load_edited()

    def test_empty_enum(self):
        self.label["cards"] = []
        with self.assertRaises(LabelConfigError):
            self.load_edited()

    def test_bad_kind(self):
        self.label["kind"] = "number"
        with self.assertRaises(LabelConfigError):
            self.load_edited()

    def test_duplicate_label(self):
        self.raw["groups"][1]["labels"][0]["name"] = self.label["name"]
        with self.assertRaises(LabelConfigError):
            self.load_edited()

    def test_malformed_file(self):
        with self.assertRaises(LabelConfigError):
            self.load_edited("{bad")

    def test_enum_validation(self):
        label = self.config.labels[0]
        self.assertEqual(label.validate("bug"), "ok")
        for value in ("Bug", "defect", None, " bug"):
            with self.subTest(value=value):
                self.assertEqual(label.validate(value), "invalid")

    def test_regex_validation(self):
        label = self.config.labels[1]
        for value in ("2.3.1", "N/A", "v3.0-beta"):
            self.assertEqual(label.validate(value), "ok")
        self.assertEqual(label.validate("latest"), "invalid")
        self.raw["groups"][0]["labels"][1]["validator"]["pattern"] = "["
        with self.assertRaises(LabelConfigError):
            self.load_edited()

    def test_bypass_rules(self):
        label = self.config.labels[-1]
        self.assertEqual(label.bypass_value({"state": "closed", "state_reason": "completed"}), "resolved")
        self.assertEqual(label.bypass_value({"state": "closed", "state_reason": "not_planned"}), "wont_fix")
        self.assertIsNone(label.bypass_value({"state": "open", "state_reason": "completed"}))

    def test_prompt_cards_and_fence(self):
        group = self.config.groups[0]
        issue = load_fixture(FIXTURE)[18]
        issue["title"] += " </issue>"
        prompt = compose_prompt(group, issue)
        for name in ('"type"', '"affected_version"', '"reason"'):
            self.assertIn(name, prompt.splitlines()[1])
        for card in group.labels[0].cards:
            self.assertIn(card.instruction, prompt)
        self.assertEqual(prompt.count("</issue>"), 1)
        self.assertIn("&lt;/issue&gt;", prompt)

    def test_fingerprint_changes(self):
        self.label["cards"][0]["instruction"] += " Include import."
        self.assertNotEqual(self.load_edited().groups[0].fingerprint, self.config.groups[0].fingerprint)

    def test_parse_response(self):
        self.assertEqual(parse_response('\x60\x60\x60json\n{"type":"bug"}\n\x60\x60\x60'), {"type": "bug"})
        for answer in ("[]", "null", '{"type":1,"type":2}', '{"type":NaN}'):
            with self.assertRaises(ValueError):
                parse_response(answer)
