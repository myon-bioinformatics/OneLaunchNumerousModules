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

    def test_online_then_warmed_offline_turtle(self):
        # Keep the original isolated cache and dial order; do not reuse a
        # pre-populated ambient tool cache to satisfy the cold online lane.
        # SPARQL/Cypher execution moved from ONTO to QueRyu (not a uv tool), so
        # this smoke stops at the Turtle that ONTO's exchange extra produces.
        with tempfile.TemporaryDirectory(prefix="onto-live-") as directory:
            root = Path(directory)
            dial = root / "dial"
            env = dict(os.environ, DIAL_FILE=str(dial),
                       UV_CACHE_DIR=str(root / "cache"), UV_TOOL_DIR=str(root / "tools"))
            env.pop("UV_OFFLINE", None)
            premise = json.dumps({"premises": [["OR", ["NOT", "cat"], "mammal"], "cat"],
                                  "conclusion": "mammal"}) + "\n"
            for mode in (3, 0, 1):
                with self.subTest(dial=mode):
                    dial.write_text(str(mode) + "\n", encoding="utf-8")
                    ttl = self.call_onto("otl", "entails", "-", "--ttl", env=env, stdin=premise)
                    self.assertIn("ot:verdict ot:entailed", ttl.stdout)


if __name__ == "__main__":
    unittest.main()
