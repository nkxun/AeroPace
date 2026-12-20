"""Keep the documented demo and the skills used by the agent runnable."""

import os
import re
import unittest
from datetime import datetime
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import patch

import commute_agent
from data_clients import IST
from tools.validate_skills import errors, validate

ROOT = Path(__file__).resolve().parents[1]


class RepositoryTests(unittest.IsolatedAsyncioTestCase):
    def test_registered_skills_are_present(self):
        folder = ROOT / "skills"
        self.assertTrue(commute_agent.SKILLS)
        for name in commute_agent.SKILLS:
            with self.subTest(name=name):
                self.assertEqual(errors(folder / name / "SKILL.md"), [])

    def test_invalid_skills_fail_validation(self):
        with TemporaryDirectory() as temp, patch("builtins.print"):
            root = Path(temp)
            self.assertFalse(validate(root))
            md = root / "example" / "SKILL.md"
            md.parent.mkdir()
            self.assertFalse(validate(root))
            for fields in (
                "name: wrong\ndescription: Good",
                "name: example\ndescription:\nlicense: MIT",
                "name: example\nname: example\ndescription: Good",
            ):
                md.write_text(f"---\n{fields}\n---\n", encoding="utf8")
                self.assertFalse(validate(root))
            md.write_text("---\nname: example\ndescription: Good\n---\n", encoding="utf8")
            self.assertTrue(validate(root))

    def test_documented_paths_exist(self):
        readme = (ROOT / "README.md").read_text(encoding="utf8")
        for name in ["LICENSE", "requirements.txt", "app.py", "static/index.html", "fallback_lucknow.json"]:
            self.assertTrue((ROOT / name).is_file(), name)
        for link in re.findall(r"\]\(([^)]+)\)", readme):
            if "://" not in link and not link.startswith("#"):
                self.assertTrue((ROOT / link.split("#")[0]).exists(), link)

    async def test_readme_chat_examples(self):
        readme = (ROOT / "README.md").read_text(encoding="utf8")
        section = readme.split("## Ask AeroPace", 1)[1].split("\n## ", 1)[0]
        examples = [
            q for cell in re.findall(r"^\| ([^|]+)\|", section, re.M) for q in re.findall(r"`([^`]+)`", cell)
        ]
        now = datetime(2026, 1, 1, 12, 30, tzinfo=IST)
        skills = set()
        self.assertGreaterEqual(len(examples), 7)
        with patch.dict(os.environ, AEROPACE_OLLAMA="0"):
            for query in examples:
                with self.subTest(query=query):
                    intent = await commute_agent.interpret(query, now)
                    self.assertFalse(intent["needs_clarification"], intent)
                    skills.add(intent["skill"])
        self.assertEqual(skills, set(commute_agent.SKILLS))
