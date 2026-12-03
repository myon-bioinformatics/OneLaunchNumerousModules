"""Live pinned ONTO smoke tests, invoked explicitly by CI, not offline discovery."""
import json
import os
from pathlib import Path
import tempfile
import unittest

from tests.test_delegation import ROOT, run_cli


class TestLiveOnto(unittest.TestCase):
    def call_onto(self, *args, env=None, stdin=None, code=0):
        result = run_cli(ROOT / "olnm.py", "onto", *args, cwd=ROOT,
                         env=env, stdin=stdin, timeout=180)
        self.assertFalse(result.timed_out, result.stderr)
        self.assertEqual(result.returncode, code, result.stderr)
        return result

    def test_pinned_launcher(self):
        self.call_onto("--help")
        result = self.call_onto("versions", "--json")
        commit = result.json()["otl"]["commit"]
        self.assertRegex(commit, r"^[0-9a-f]{40}$")

    def test_online_then_warmed_offline_turtle_and_invalid_input(self):
        # Keep the original isolated cache and dial order; do not reuse a
        # pre-populated ambient tool cache to satisfy the cold online lane.
        with tempfile.TemporaryDirectory(prefix="onto-live-") as directory:
            root = Path(directory)
            dial = root / "dial"
            env = dict(os.environ, DIAL_FILE=str(dial),
                       UV_CACHE_DIR=str(root / "cache"), UV_TOOL_DIR=str(root / "tools"))
            env.pop("UV_OFFLINE", None)
            premise = json.dumps({"premises": [["OR", ["NOT", "cat"], "mammal"], "cat"],
                                  "conclusion": "mammal"}) + "\n"
            query = "ASK { ?check <urn:otl:verdict> <urn:otl:entailed> }"
            for mode in (3, 0, 1):
                with self.subTest(dial=mode):
                    dial.write_text(str(mode) + "\n", encoding="utf-8")
                    ttl = self.call_onto("otl", "entails", "-", "--ttl", env=env, stdin=premise)
                    self.assertTrue(ttl.stdout.strip())
                    answer = self.call_onto("exchange", "query", "-", query,
                                            env=env, stdin=ttl.stdout)
                    self.assertIs(answer.json()["boolean"], True)
            bad = self.call_onto("exchange", "query", "-", "ASK { ?s ?p ?o }",
                                 env=env, stdin="<urn:s> <urn:p> [\n", code=2)
            self.assertEqual(bad.stdout, "")
            self.assertIn("Invalid Turtle on stdin", bad.stderr)


if __name__ == "__main__":
    unittest.main()
