"""Live pinned provider smoke and read-only workflow fleet tests, explicitly invoked by CI."""
import json
import os
import sys
from pathlib import Path
import tempfile
from concurrent.futures import ThreadPoolExecutor
from time import perf_counter_ns
import unittest

from tests.test_delegation import ROOT, run_cli
from tests.cli_support import cli_args, utf8_child_env


class TestLiveOnto(unittest.TestCase):
    def call_onto(self, *args, env=None, stdin=None, code=0, cwd=ROOT):
        env = dict(os.environ if env is None else env)
        for key in ("GH_TOKEN", "GITHUB_TOKEN"):
            env.pop(key, None)
        result = run_cli(ROOT / "olnm.py", "onto", *args, cwd=cwd,
                         env=env, stdin=stdin, timeout=180)
        self.assertFalse(result.timed_out or result.output_limited, result.stderr)
        self.assertEqual(result.returncode, code, result.stderr)
        return result

    def test_cross_provider_workflow_evidence_via_olnm(self):
        """Real fixed-SHA tools, actual stdin/Node/cache operations, warmed offline."""
        from hashlib import sha256
        with tempfile.TemporaryDirectory(prefix="olnm-providers-") as directory:
            root = Path(directory)
            dial = root / "dial"
            env = dict(os.environ, DIAL_FILE=str(dial), UV_CACHE_DIR=str(root / "uv-cache"),
                       UV_TOOL_DIR=str(root / "uv-tools"), OLNM_HOME=str(root / "state"))
            for key in ("GH_TOKEN", "GITHUB_TOKEN", "UV_OFFLINE", "MAKIMONO_LOG"):
                env.pop(key, None)
            def call(*args, stdin=None, code=0):
                result = run_cli(ROOT / "olnm.py", *args, cwd=root, env=env, stdin=stdin, timeout=180)
                self.assertFalse(result.timed_out or result.output_limited, result.stderr)
                self.assertEqual(result.returncode, code, result.stdout + result.stderr)
                return result

            universe = ["identity", "output", "corruption", "timeout"]
            sets = {"A": ["identity", "output"], "B": ["corruption", "timeout"],
                    "redundant": ["identity"]}
            trace = "".join(json.dumps({"event": "tools/call", "outcome": outcome}) + "\n"
                            for outcome in ("success", "error", "unknown"))
            trace_request = json.dumps({"schema": "lab-execution/1", "operation": "trace_summary",
                                        "input": {"jsonl": trace}})
            cold_cover = cold_incomplete = None
            completed_modes = []
            for mode in (3, 0):
                with self.subTest(dial=mode):
                    dial.write_text(str(mode) + "\n", encoding="utf-8")
                    # Hold declaration order constant across the cold/warm transition.
                    # Vary only order within the warmed offline lane.
                    request = json.dumps({"universe": universe, "candidate_sets": sets})
                    cover = call("pythdragoras", "set-cover", stdin=request).json()
                    if mode == 3:
                        cold_cover = cover
                    else:
                        self.assertIsNotNone(cold_cover, "cold cover baseline was not observed")
                        self.assertEqual(cover, cold_cover)
                        reversed_request = json.dumps({"universe": universe,
                            "candidate_sets": dict(reversed(list(sets.items())))})
                        self.assertEqual(call("pythdragoras", "set-cover", stdin=reversed_request).json(), cover)
                    self.assertEqual((cover["cover"], cover["method"], cover["complete"]),
                                     (["A", "B"], "exact", True))
                    self.assertEqual(cover["uncovered"], [])
                    incomplete_sets = {f"s{i:02}": ["identity", "outside"] for i in range(18)}
                    incomplete = call("pythdragoras", "set-cover", stdin=json.dumps({
                        "universe": ["identity", "missing"], "candidate_sets": incomplete_sets,
                    })).json()
                    if mode == 3:
                        cold_incomplete = incomplete
                    else:
                        self.assertIsNotNone(cold_incomplete, "cold incomplete baseline was not observed")
                        self.assertEqual(incomplete, cold_incomplete)
                        reversed_request = json.dumps({"universe": ["identity", "missing"],
                            "candidate_sets": dict(reversed(list(incomplete_sets.items())))})
                        self.assertEqual(call("pythdragoras", "set-cover", stdin=reversed_request).json(), incomplete)
                    self.assertEqual((incomplete["cover"], incomplete["uncovered"],
                                      incomplete["method"], incomplete["complete"]),
                                     (["s00"], ["missing"], "exact", False))
                    facts = {"covered": sorted({x for name in cover["cover"] for x in sets[name]}),
                             "selected": cover["cover"], "uncovered": incomplete["uncovered"]}
                    conditions = {"coverage": {"col": "covered", "op": "covers_nonempty", "value": universe},
                                  "empty": {"col": "covered", "op": "covers_nonempty", "value": []},
                                  "unobserved": {"col": "actual_ci", "op": "==", "value": True},
                                  "reordered_set": {"col": "selected", "op": "set_equals", "value": ["B", "A"]},
                                  "reordered_sequence": {"col": "selected", "op": "sequence_equals", "value": ["B", "A"]},
                                  "repeated_sequence": {"col": "selected", "op": "sequence_equals", "value": ["A", "B", "A"]},
                                  "missing_sequence": {"col": "unobserved_selection", "op": "sequence_equals", "value": []},
                                  "uncovered_empty": {"col": "uncovered", "op": "sequence_equals", "value": []}}
                    verdicts = call("pythdragoras", "conditions",
                                    stdin=json.dumps({"facts": facts, "conditions": conditions})).json()
                    self.assertEqual(verdicts, {"coverage": True, "empty": False, "unobserved": None,
                                                "reordered_set": True, "reordered_sequence": False,
                                                "repeated_sequence": False, "missing_sequence": None,
                                                "uncovered_empty": False})
                    observed = call("makimono", "portable-execution", stdin=trace_request).json()
                    self.assertEqual(observed["metrics"]["tool_calls"], 3)
                    self.assertEqual(observed["metrics"]["error"], 1)
                    self.assertEqual(observed["metrics"]["unknown_outcome"], 1)
                    self.assertEqual(observed["provenance"]["input_sha256"], sha256(trace.encode()).hexdigest())
                    self.assertFalse(observed["model_inference_performed"])
                    self.assertIn("JSONL log archive", call("makimono", "jsonl-log-archive", "--help").stdout)

                    # Cache the actual provider output, independently hash the
                    # expected bytes, and recover exactly those bytes.
                    source = root / "receipt.bin"
                    raw = json.dumps(observed, ensure_ascii=False).encode("utf-8")
                    source.write_bytes(raw)
                    digest = sha256(raw).hexdigest()
                    cache = root / "cache"
                    prefix = ("cacherecycle", "cache", "--directory", cache)
                    receipt = call(*prefix, "put", source).json()
                    self.assertEqual(receipt, {"key": digest, "sha256": digest, "size": len(raw)})
                    restored = root / "restored.bin"
                    restored.unlink(missing_ok=True)
                    get = ("get", digest, "--sha256", digest, "--size", str(len(raw)))
                    call(*prefix, *get, "--out", restored)
                    self.assertEqual(restored.read_bytes(), raw)
                    rejected = root / "rejected.bin"
                    call(*prefix, "get", digest, "--sha256", "0" * 64,
                         "--size", str(len(raw)), "--out", rejected, code=1)
                    self.assertFalse(rejected.exists())
                    if mode == 0:
                        # Mutate actual CCCC storage in the isolated warmed lane.
                        # Keep the source and previous restored output as decoys.
                        entry = cache / (digest + ".ccz")
                        stored = entry.read_bytes()
                        self.assertGreater(len(stored), 1)
                        entry.unlink()
                        missing = call(*prefix, *get, "--out", rejected, code=1)
                        self.assertFalse(missing.stdout.strip())
                        self.assertFalse(entry.exists())
                        self.assertFalse(rejected.exists())
                        truncated = stored[:-1]
                        entry.write_bytes(truncated)
                        corrupt = call(*prefix, *get, "--out", rejected, code=1)
                        self.assertFalse(corrupt.stdout.strip())
                        self.assertFalse(rejected.exists())
                        self.assertEqual(entry.read_bytes(), truncated)
                        entry.write_bytes(stored)
                        call(*prefix, *get, "--out", rejected)
                        self.assertEqual(rejected.read_bytes(), raw)
                        self.assertEqual(entry.read_bytes(), stored)
                        self.assertEqual(source.read_bytes(), raw)
                        self.assertEqual(restored.read_bytes(), raw)
                    completed_modes.append(mode)
            # A failed subTest does not abort the loop; never emit a success
            # receipt for a missing or failed lane.
            self.assertEqual(completed_modes, [3, 0])
            print("OLNM_PROVIDER_EVIDENCE " + json.dumps({
                "providers": ["PythDRagoras", "MAKIMONO", "CaChereCyCle"],
                "cold_online": True, "warm_offline": True, "cover_candidates": 3,
                "cover_selected": 2, "actual_ci_verdict": None,
                "cover_order_and_cache_controls": 3,
                "verified_cache_roundtrip": True, "cache_wrong_digest_rejected": True,
                "cache_missing_rejected": True, "cache_corruption_rejected": True,
                "cache_restored_exactly": True,
            }, sort_keys=True), flush=True)

    def test_taxontoy_installed_assets_ignore_cwd_decoy(self):
        """Exercise the real pinned wheel, not only a simulated site-packages tree."""
        from hashlib import sha256

        with tempfile.TemporaryDirectory(prefix="olnm-taxontoy-") as directory:
            root = Path(directory).resolve()
            dial = root / "dial"
            env = dict(os.environ, DIAL_FILE=str(dial), OLNM_HOME=str(root / "state"),
                       UV_CACHE_DIR=str(root / "cache"), UV_TOOL_DIR=str(root / "tools"))
            for key in ("GH_TOKEN", "GITHUB_TOKEN", "UV_OFFLINE", "ONTO_ROOT", "OLNM_CHECKOUTS"):
                env.pop(key, None)

            def call(*args, cwd=root, code=0):
                result = run_cli(ROOT / "olnm.py", "taxontoy", *args, cwd=cwd,
                                 env=env, timeout=180)
                self.assertFalse(result.timed_out or result.output_limited, result.stderr)
                self.assertEqual(result.returncode, code, result.stdout + result.stderr)
                return result

            dial.write_text("3\n", encoding="utf-8")
            baseline = call("validate", "--json").json()
            self.assertIs(baseline["ok"], True)
            # TaxOntOy deliberately reports paths relative to cwd when possible.
            # Compare physical identity, not the presentation of the receipt.
            def canonical(report, cwd):
                item = report["inputs"][0]
                item["path"] = str((cwd / item["path"]).resolve())
                return report

            baseline = canonical(baseline, root)
            source = Path(baseline["inputs"][0]["path"])
            self.assertTrue(source.is_relative_to(root))
            self.assertEqual(source.name, "otl-relations.toon")
            raw = source.read_bytes()
            self.assertEqual(sha256(raw).hexdigest(), baseline["inputs"][0]["sha256"])

            # Hold the provider revision and command constant while changing
            # cwd and introducing a conflicting filename.
            moved = root / "relocated 日本語"
            moved.mkdir()
            decoy = moved / source.name
            decoy.write_text("{broken", encoding="utf-8")
            dial.write_text("0\n", encoding="utf-8")
            self.assertEqual(canonical(call("validate", "--json").json(), root), baseline)
            self.assertEqual(canonical(call("validate", "--json", cwd=moved).json(), moved), baseline)
            self.assertNotEqual(decoy.read_bytes(), raw)
            # An explicit broken input must not fall back to the shipped table.
            rejected = call("validate", decoy.name, "--json", cwd=moved, code=1)
            self.assertFalse(rejected.stdout.strip())
            self.assertEqual(source.read_bytes(), raw)
            self.assertEqual(decoy.read_text(encoding="utf-8"), "{broken")
            self.assertEqual(canonical(call("validate", "--json", cwd=moved).json(), moved), baseline)

    def test_pinned_launcher(self):
        with tempfile.TemporaryDirectory(prefix="olnm-pinned-") as directory:
            root = Path(directory)
            env = dict(os.environ, OLNM_HOME=str(root / "state"),
                       DIAL_FILE=str(root / "dial"), UV_CACHE_DIR=str(root / "cache"),
                       UV_TOOL_DIR=str(root / "tools"))
            env.pop("UV_OFFLINE", None)
            self.call_onto("--help", env=env)
            result = self.call_onto("versions", "--json", env=env)
            commit = result.json()["otl"]["commit"]
            self.assertEqual(commit, "2c0d12bdcb80258c261bf13849728b9a6891bde3")

    def test_graph_order_survives_path_and_identifier_changes(self):
        """Real pinned ONTO CLI: isolated files, coordinated renames, cold/warm cache."""
        with tempfile.TemporaryDirectory(prefix="olnm-graph-") as directory:
            root = Path(directory)
            dial = root / "dial"
            env = dict(os.environ, DIAL_FILE=str(dial), OLNM_HOME=str(root / "state"),
                       UV_CACHE_DIR=str(root / "cache"), UV_TOOL_DIR=str(root / "tools"))
            env.pop("UV_OFFLINE", None)
            dial.write_text("3\n", encoding="utf-8")
            source = root / "graph.json"
            graph = {"nodes": [{"id": name} for name in ("a", "b", "c")],
                     "edges": [{"source": a, "target": b, "relation": "depends"}
                               for a, b in (("a", "b"), ("b", "c"), ("a", "c"))]}
            original = json.dumps(graph).encode("utf-8")
            source.write_bytes(original)
            expected = {"order": ["a", "b", "c"], "cycle": None}
            baseline = self.call_onto("order", source, env=env, cwd=root).json()
            self.assertEqual(baseline, expected)
            # First change cache state without changing the dial or input.
            self.assertEqual(self.call_onto("order", source, env=env, cwd=root).json(),
                             baseline, "warm online")
            dial.write_text("0\n", encoding="utf-8")
            self.assertEqual(self.call_onto("order", source, env=env, cwd=root).json(),
                             baseline, "warm offline")
            moved = root / "relocated 日本語"
            moved.mkdir()
            renamed_file = root / "renamed graph.json"
            relocated_file = moved / source.name
            candidate = moved / renamed_file.name
            for copy in (renamed_file, relocated_file, candidate):
                copy.write_bytes(original)
            # Hold the warm offline environment constant: independent factors,
            # then the original combined relative-path case.
            for factor, path, cwd in (
                ("cwd", source, moved),
                ("filename", renamed_file, root),
                ("placement", relocated_file, root),
                ("combined", candidate.name, moved),
            ):
                with self.subTest(factor=factor):
                    self.assertEqual(self.call_onto("order", path, env=env, cwd=cwd).json(),
                                     baseline)
            names = {"a": "z", "b": "x", "c": "y"}
            renamed = {"nodes": [{"id": names[row["id"]]} for row in graph["nodes"]],
                       "edges": [dict(row, source=names[row["source"]], target=names[row["target"]])
                                 for row in graph["edges"]]}
            candidate.write_text(json.dumps(renamed), encoding="utf-8")
            self.assertEqual(self.call_onto("order", candidate.name, env=env, cwd=moved).json(),
                             {"order": ["z", "x", "y"], "cycle": None})
            # Each removal starts from the same renamed graph, not the
            # previous mutant. All three nodes remain present in the edges.
            for removed, expected_order in (
                (("z", "y"), ["z", "x", "y"]),
                (("z", "x"), ["x", "z", "y"]),
            ):
                with self.subTest(removed_edge=removed):
                    reduced = dict(renamed, edges=[
                        row for row in renamed["edges"]
                        if (row["source"], row["target"]) != removed])
                    self.assertEqual(len(reduced["edges"]), 2)
                    candidate.write_text(json.dumps(reduced), encoding="utf-8")
                    self.assertEqual(self.call_onto("order", candidate.name, env=env, cwd=moved).json(),
                                     {"order": expected_order, "cycle": None})
            # Cycle injection starts from the unremoved graph.
            renamed["edges"].append({"source": "y", "target": "z", "relation": "depends"})
            candidate.write_text(json.dumps(renamed), encoding="utf-8")
            invalid = self.call_onto("order", candidate.name, env=env, cwd=moved).json()
            self.assertEqual(invalid["order"], [])
            cycle = invalid["cycle"]
            self.assertTrue(cycle)
            self.assertEqual(cycle[0], cycle[-1])
            self.assertIn("z", cycle)
            self.assertIn("y", cycle)
            edges = {(row["source"], row["target"]) for row in renamed["edges"]}
            self.assertTrue(all(pair in edges for pair in zip(cycle, cycle[1:])))
            # Same path and warm offline provider cache: neither an absent
            # input nor truncated JSON may replay the previous observation.
            # All earlier copies contain valid input. Remove them too so a
            # hidden fallback to a previous filename cannot satisfy stdin.
            self.assertEqual(source.read_bytes(), original)
            graph_paths = (source, renamed_file, relocated_file, candidate)
            candidate.unlink()
            # A missing explicit path must fail even when other valid graph
            # files are still present; an ambient fallback is not a recovery.
            absent_with_decoys = self.call_onto("order", candidate.name, env=env, cwd=moved, code=2)
            self.assertFalse(absent_with_decoys.stdout.strip())
            self.assertFalse(candidate.exists())
            for path in graph_paths[:-1]:
                self.assertEqual(path.read_bytes(), original)
                path.unlink()
            absent = self.call_onto("order", candidate.name, env=env, cwd=moved, code=2)
            self.assertFalse(absent.stdout.strip())
            # The same declared bytes delivered via stdin are independent of
            # the removed file and must not fall back to an ambient path.
            self.assertEqual(self.call_onto("order", "-", env=env, cwd=moved,
                                            stdin=original.decode("utf-8")).json(), baseline)
            self.assertFalse(any(path.exists() for path in graph_paths))
            # A second, different valid input must not replay the first result.
            renamed["edges"].pop()  # remove the previously injected cycle
            self.assertEqual(self.call_onto("order", "-", env=env, cwd=moved,
                                            stdin=json.dumps(renamed)).json(),
                             {"order": ["z", "x", "y"], "cycle": None})
            self.assertFalse(any(path.exists() for path in graph_paths))
            invalid_stdin = self.call_onto("order", "-", env=env, cwd=moved,
                                           stdin=original[:-1].decode("utf-8"), code=2)
            self.assertFalse(invalid_stdin.stdout.strip())
            self.assertFalse(any(path.exists() for path in graph_paths))
            candidate.write_bytes(original[:-1])
            truncated = self.call_onto("order", candidate.name, env=env, cwd=moved, code=2)
            self.assertFalse(truncated.stdout.strip())
            # Recover the declared input at that same path; the earlier cycle
            # and input failures must not poison a subsequent valid run.
            candidate.write_bytes(original)
            self.assertEqual(self.call_onto("order", candidate.name, env=env, cwd=moved).json(),
                             expected)
            self.assertEqual(candidate.read_bytes(), original)
            self.assertFalse(any(path.exists() for path in graph_paths[:-1]))

    def test_online_then_warmed_offline_turtle(self):
        # Keep the original isolated cache and dial order; do not reuse a
        # pre-populated ambient tool cache to satisfy the cold online lane.
        # SPARQL/Cypher execution moved from ONTO to QueRyu (not a uv tool), so
        # this smoke stops at the Turtle that ONTO's exchange extra produces.
        with tempfile.TemporaryDirectory(prefix="onto-live-") as directory:
            root = Path(directory)
            dial = root / "dial"
            env = dict(os.environ, DIAL_FILE=str(dial), OLNM_HOME=str(root / "state"),
                       UV_CACHE_DIR=str(root / "cache"), UV_TOOL_DIR=str(root / "tools"))
            env.pop("UV_OFFLINE", None)
            premise = json.dumps({"premises": [["OR", ["NOT", "cat"], "mammal"], "cat"],
                                  "conclusion": "mammal"}) + "\n"
            for mode in (3, 0, 1):
                with self.subTest(dial=mode):
                    dial.write_text(str(mode) + "\n", encoding="utf-8")
                    ttl = self.call_onto("otl", "entails", "-", "--ttl", env=env, stdin=premise)
                    self.assertIn("ot:verdict ot:entailed", ttl.stdout)


@unittest.skipUnless(os.environ.get("OLNM_FLEET_AUDIT") == "1",
                     "explicit read-only fleet audit; not repeated in the push lane")
class TestLiveWorkflowFleet(unittest.TestCase):
    def setUp(self):
        temporary = tempfile.TemporaryDirectory(prefix="olnm-workflow-fleet-")
        self.addCleanup(temporary.cleanup)
        self.root = Path(temporary.name)
        self.nagoya = ROOT / ".olnm-live/nagoyaction/nagoyaction.py"
        self.xprobe = ROOT / ".olnm-live/xprobe/xprobe.py"
        self.ghi = cli_args.load_vendored("olnm_live_fleet_ghi", ROOT / ".olnm-live/ghi/gh_identity.py")
        self.env = utf8_child_env(dict(os.environ, NAGOYACTION=str(self.nagoya),
                                       OLNM_HOME=str(self.root / "state"), DIAL_FILE=str(self.root / "dial")))
        # Repository discovery alone needs the read credential, never a child runner.
        for key in ("GH_TOKEN", "GITHUB_TOKEN"):
            self.env.pop(key, None)
        self.assertTrue(self.nagoya.is_file() and self.xprobe.is_file())

    def invoke(self, script, *args, cwd=None):
        result = run_cli(script, *args, python_options=("-S", "-B"),
                         cwd=cwd or self.root, env=self.env, timeout=120)
        self.assertFalse(result.timed_out or result.output_limited, result.stderr)
        return result

    def inspect(self, target, *prefix):
        result = self.invoke(ROOT / "olnm.py", *prefix, "--rfp", "--root", target,
                             "--xprobe-source", self.xprobe, cwd=target)
        report = result.json()
        self.assertEqual(report["schema"], "nagoyaction-rfp-workflow/1")
        self.assertEqual(result.returncode, 0 if report["ok"] else 1, result.stderr)
        self.assertEqual(report["ok"], not report["findings"])
        return report

    def test_completion_dependencies_and_component_mutations(self):
        """Verify single completion dispatch and route-specific deletion contracts."""
        import inspect
        import olnm

        probe = cli_args.load_vendored("olnm_live_xprobe", self.xprobe)
        functions = ("main", "_completion", "_yourself_completion", "build_parser",
                     "calc", "calculate")
        graph = {
            "nodes": [{"id": name, "type": "Function"} for name in functions],
            "edges": [{"source": name, "relation": "calls", "target": ref["name"]}
                      for name in functions
                      for ref in probe.python_call_references(
                          inspect.getsource(getattr(olnm, name)), names=functions)],
        }

        def evaluate(provider, args, payload):
            result = run_cli(ROOT / "olnm.py", provider, *args, cwd=self.root,
                             env=self.env, stdin=json.dumps(payload), timeout=180)
            self.assertFalse(result.timed_out or result.output_limited)
            self.assertEqual(result.returncode, 0, result.stderr)
            return result.json()

        report = evaluate("onto", ("dependencies", "-", "--relation", "calls"), graph)
        helper = "_yourself_completion"
        self.assertIsNone(report["cycle"])
        # Three mutually exclusive routes share one lexical dispatch.
        self.assertEqual(report["duplicates"], [])
        self.assertEqual(report["redundant"], [{"source": "main", "target": "build_parser",
                                               "path": ["main", "_completion", "build_parser"]}])

        executions = []

        from functools import partial

        def observe_route(workspace, paths, *, args, stdin, expected, normalize, observations):
            source = paths["olnm.py"]
            env = dict(self.env, HOME=str(workspace), OLNM_HOME=str(workspace / "state"),
                       DIAL_FILE=str(workspace / "dial"))
            result = run_cli(source, *args, cwd=workspace, env=env, stdin=stdin,
                             python_options=("-I", "-S", "-B"), timeout=15)
            observations.append(result)
            self.assertTrue(result.executed and not result.timed_out and not result.output_limited)
            self.assertEqual([p for p in workspace.rglob("*") if p.is_file()], [source])
            if result.returncode:
                raise ChildProcessError(result.returncode)
            self.assertEqual(result.stderr, "")
            self.assertEqual(normalize(result.stdout), expected)
            return result.stdout.encode()

        observe = partial(observe_route, args=("complete", "--", "olnm", "run", "yourself", "--format", ""),
                          stdin=None, expected=["json", "markdown", "text"],
                          normalize=str.splitlines, observations=executions)
        same = {"olnm.py": "olnm.py"}
        combined = {"files": same, "python_renames": {"olnm.py": {
            helper: "_mutation_completion", "calc": "_mutation_stdin_calc",
            "calculate": "_mutation_argument_calc"}}}
        private_rename = {"files": same, "python_renames": {"olnm.py": {helper: "_format_hints"}}}
        *receipts, completion_rename = probe.relocation_probe_batch(ROOT, [
            {"files": {"olnm.py": "移設 先/tool.py"}},
            private_rename,
            {"files": same, "python_deletions": {"olnm.py": ["calc"]}},
            {"files": same, "python_deletions": {"olnm.py": ["calculate"]}},
            {"files": same, "python_deletions": {"olnm.py": [helper]}},
            combined,
        ], observe=observe)
        self.assertEqual([r["baseline_reused"] for r in receipts], [False, True, True, True, True])
        trials = dict(zip(("move", "rename", "remove_calc", "remove_calculate", "remove"),
                          receipts, strict=True))
        for receipt in trials.values():
            self.assertIs(receipt["candidate_attempted"], True, receipt)
            self.assertNotEqual(receipt["baseline_snapshot_sha256"], receipt["candidate_snapshot_sha256"])
            self.assertEqual(receipt["baseline_snapshot_sha256"], trials["move"]["baseline_snapshot_sha256"])
            self.assertEqual(receipt["baseline_sha256"], trials["move"]["baseline_sha256"])
        self.assertEqual(trials["remove"]["error_type"], "ChildProcessError")
        self.assertRegex(executions[-2].stderr.splitlines()[-1],
                         r"^NameError: name '_yourself_completion' is not defined\b")
        # A deletion surviving completion is not a globally removable API.
        # Observe the separate calculator contract with its own baseline.
        calc_executions = []
        argument_executions = []

        observe_calc = partial(observe_route, args=("calc",), stdin="sqrt(81)\n",
                               expected="9.0", normalize=str.strip, observations=calc_executions)
        deletion_names = ("calc", "calculate", helper)
        deletion_trials = [{"files": same, "python_deletions": {"olnm.py": [name]}}
                           for name in deletion_names]
        *calc_receipts, calc_rename = probe.relocation_probe_batch(
            ROOT, [*deletion_trials, combined], observe=observe_calc)
        self.assertEqual(len(calc_receipts), 3)
        calc_receipt = calc_receipts[0]
        self.assertEqual(calc_receipt["error_type"], "ChildProcessError")
        self.assertEqual(len(calc_executions), 5)
        self.assertRegex(calc_executions[1].stderr.splitlines()[-1],
                         r"^NameError: name 'calc' is not defined\b")
        # The argument route has a different arithmetic contract and baseline.
        # Reuse its own baseline, not the stdin baseline.
        observe_arguments = partial(observe_route, args=("calc", "6", "mul", "7"), stdin=None,
                                    expected="42", normalize=str.strip, observations=argument_executions)
        *argument_receipts, argument_rename = probe.relocation_probe_batch(
            ROOT, [*deletion_trials, combined], observe=observe_arguments)
        self.assertEqual(len(argument_receipts), 3)
        self.assertEqual(argument_receipts[1]["error_type"], "ChildProcessError")
        self.assertEqual(len(argument_executions), 5)
        self.assertRegex(argument_executions[2].stderr.splitlines()[-1],
                         r"^NameError: name 'calculate' is not defined\b")

        completion_deletions = [trials[key] for key in ("remove_calc", "remove_calculate", "remove")]
        for route in (calc_receipts, argument_receipts):
            self.assertEqual([r["baseline_reused"] for r in route], [False, True, True])
            for reference, receipt in zip(completion_deletions, route, strict=True):
                self.assertIs(receipt["candidate_attempted"], True, receipt)
                for key in ("baseline_snapshot_sha256", "candidate_snapshot_sha256"):
                    self.assertEqual(receipt[key], reference[key])
                self.assertNotEqual(receipt["candidate_snapshot_sha256"], receipt["baseline_snapshot_sha256"])
        self.assertEqual(len({r["candidate_snapshot_sha256"] for r in completion_deletions}), 3)
        # Same source snapshot is not the same observer output or baseline cache.
        self.assertEqual(len({completion_deletions[0]["baseline_sha256"],
                              calc_receipts[0]["baseline_sha256"],
                              argument_receipts[0]["baseline_sha256"]}), 3)
        renames = (completion_rename, calc_rename, argument_rename)
        for receipt, baseline in zip(renames, (receipts[0], calc_receipts[0], argument_receipts[0]), strict=True):
            self.assertIs(receipt["baseline_reused"], True)
            self.assertIs(receipt["candidate_attempted"], True)
            for key in ("baseline_snapshot_sha256", "baseline_sha256"):
                self.assertEqual(receipt[key], baseline[key])
            self.assertNotEqual(receipt["candidate_snapshot_sha256"], receipt["baseline_snapshot_sha256"])
        self.assertEqual(len({r["candidate_snapshot_sha256"] for r in renames}), 1)
        self.assertNotIn(completion_rename["candidate_snapshot_sha256"],
                         {r["candidate_snapshot_sha256"] for r in completion_deletions})
        # The public name-based call API is a separate contract: coordinated
        # lexical renames preserve the calc subcommand but not external names.
        public_calls = {}
        public_exits = []
        public_statuses = []
        public_names = ("calc", "calculate")
        single_renames = [
            {"files": same, "python_renames": {"olnm.py": {name: combined["python_renames"]["olnm.py"][name]}}}
            for name in public_names
        ]
        single_snapshots = None
        for name, args, expected in (
            ("calc", ("sqrt(81)",), ["9.0"]),
            ("calculate", ("6", "mul", "7"), ["42", "0"]),
        ):
            rows = []
            observe_public = partial(
                observe_route, args=("call", name, json.dumps(args)), stdin=None,
                expected=expected, normalize=str.splitlines, observations=rows)
            private, *singles, renamed = probe.relocation_probe_batch(
                ROOT, [private_rename, *single_renames, combined], observe=observe_public)
            candidates = (private, *singles, renamed)
            self.assertEqual(len(rows), 5)
            self.assertEqual([r["baseline_reused"] for r in candidates], [False, True, True, True])
            for receipt in candidates:
                self.assertIs(receipt["candidate_attempted"], True, receipt)
                self.assertEqual(receipt["baseline_snapshot_sha256"], trials["rename"]["baseline_snapshot_sha256"])
                self.assertEqual(receipt["baseline_sha256"], private["baseline_sha256"])
                self.assertNotEqual(receipt["candidate_snapshot_sha256"], receipt["baseline_snapshot_sha256"])
            for receipt, reference in ((private, trials["rename"]), (renamed, completion_rename)):
                self.assertEqual(receipt["candidate_snapshot_sha256"], reference["candidate_snapshot_sha256"])
            snapshots = tuple(r["candidate_snapshot_sha256"] for r in singles)
            self.assertEqual(len({r["candidate_snapshot_sha256"] for r in candidates}), 4)
            if single_snapshots is None:
                single_snapshots = snapshots
            else:
                self.assertEqual(snapshots, single_snapshots)
            targeted = public_names.index(name)
            for receipt, row in ((singles[targeted], rows[2 + targeted]), (renamed, rows[-1])):
                self.assertEqual(receipt["error_type"], "ChildProcessError")
                self.assertEqual(row.stdout, "")
                self.assertIn(f"no function {name!r}", row.stderr)
                self.assertNotIn("Traceback", row.stderr)
            public_calls[name] = {"private_rename": private, "public_name_rename": renamed,
                                  "single_name_renames": dict(zip(public_names, singles, strict=True)),
                                  "classification": "declared_public_name_contract"}
            public_exits.append([row.returncode for row in rows])
            public_statuses.append([r["status"] for r in candidates])

        facts = {"public_exits": public_exits, "public_statuses": public_statuses,
                 "exits": [r.returncode for r in executions[:-1]],
                 "statuses": [r["status"] for r in trials.values()],
                 "calc_exits": [r.returncode for r in calc_executions[:-1]],
                 "calc_status": calc_receipt["status"],
                 "calc_statuses": [r["status"] for r in calc_receipts],
                 "argument_exits": [r.returncode for r in argument_executions[:-1]],
                 "rename_exits": [rows[-1].returncode for rows in
                                  (executions, calc_executions, argument_executions)],
                 "rename_statuses": [r["status"] for r in renames],
                 "argument_statuses": [r["status"] for r in argument_receipts],
                 "calc_callers": [edge["source"] for edge in graph["edges"] if edge["target"] == "calc"],
                 "calculate_callers": [edge["source"] for edge in graph["edges"] if edge["target"] == "calculate"]}
        conditions = {
            "exact": {"col": "exits", "op": "sequence_equals", "value": [0, 0, 0, 0, 0, 1]},
            "effects": {"col": "statuses", "op": "sequence_equals",
                        "value": ["pass", "pass", "pass", "pass", "deletion_failed"]},
            "calc_exits": {"col": "calc_exits", "op": "sequence_equals", "value": [0, 1, 0, 0]},
            "calc_effects": {"col": "calc_statuses", "op": "sequence_equals",
                             "value": ["deletion_failed", "pass", "pass"]},
            "calc_required": {"col": "calc_status", "op": "==", "value": "deletion_failed"},
            "argument_exits": {"col": "argument_exits", "op": "sequence_equals", "value": [0, 0, 1, 0]},
            "argument_effects": {"col": "argument_statuses", "op": "sequence_equals",
                                 "value": ["pass", "deletion_failed", "pass"]},
            "calc_callers": {"col": "calc_callers", "op": "sequence_equals", "value": ["main"]},
            "calculate_callers": {"col": "calculate_callers", "op": "sequence_equals", "value": ["main"]},
            "rename_exits": {"col": "rename_exits", "op": "sequence_equals", "value": [0, 0, 0]},
            "rename_effects": {"col": "rename_statuses", "op": "sequence_equals",
                               "value": ["pass", "pass", "pass"]},
            "public_exits": {"col": "public_exits", "op": "sequence_equals",
                             "value": [[0, 0, 1, 0, 1], [0, 0, 0, 1, 1]]},
            "public_effects": {"col": "public_statuses", "op": "sequence_equals",
                               "value": [["pass", "relocated_failed", "pass", "relocated_failed"],
                                         ["pass", "pass", "relocated_failed", "relocated_failed"]]},
            "all_survive": {"col": "statuses", "op": "set_equals", "value": ["pass"]},
            "unknown": {"col": "other_routes", "op": "==", "value": True},
        }
        verdicts = evaluate("pythdragoras", ("conditions",), {"facts": facts, "conditions": conditions})
        self.assertEqual(verdicts, {"exact": True, "effects": True, "all_survive": False,
                                    "calc_exits": True, "calc_required": True, "calc_effects": True, "unknown": None,
                                    "argument_exits": True, "argument_effects": True,
                                    "calc_callers": True, "calculate_callers": True,
                                    "rename_exits": True, "rename_effects": True,
                                    "public_exits": True, "public_effects": True})
        self.assertEqual(len(executions), 7)
        print("OLNM_COMPLETION_EVIDENCE " + json.dumps({
            "dependencies": report, "graph": graph, "trials": trials, "calc_contract": calc_receipt,
            "argument_contracts": argument_receipts, "stdin_contracts": calc_receipts,
            "combined_rename": dict(zip(("completion", "stdin", "arguments"), renames, strict=True)),
            "public_calls": public_calls, "facts": facts, "verdicts": verdicts,
        }, sort_keys=True), flush=True)

    def test_parent_fleet_query_via_olnm(self):
        parent = ROOT / ".olnm-live/parent"
        self.env["OLNM_FLEET_ROOT"] = str(parent)
        graph = self.root / "fleet.jsonld"
        # Explicit local fixture: no remote graph fetch or repository execution.
        graph.write_text(json.dumps({"@graph": [
            {"@id": "ONTO/", "@type": "Repository", "repositoryId": 1,
             "category": "target", "revision": "a" * 40},
        ]}), encoding="utf-8")
        args = ("query", "who", "ONTO", "--graph", graph, "--format", "json")
        direct = self.invoke(parent / "tools/vendor_fleet_plan.py", *args)
        delegated = self.invoke(ROOT / "olnm.py", "fleet", *args)
        self.assertEqual((direct.returncode, delegated.returncode), (0, 0), delegated.stderr)
        self.assertEqual(direct.json(), delegated.json())
        self.assertEqual(delegated.json()["rows"][0]["repository"], "ONTO")

        # Use an isolated inventory, not the provider checkout's live fleet.
        # The canonical serializer owns JSONL placement identities.
        from unittest.mock import patch
        fixture = self.root / "parent fixture"
        initialized = cli_args.run_command(cli_args.Command(("git", "init", "-q", str(fixture))),
                                           env=self.env, timeout=15)
        self.assertEqual(initialized.returncode, 0, initialized.stderr)
        owner = "myon-bioinformatics/"
        missing = "missing-fixture"
        source = {"repository": owner + "source-fixture", "source": "source.py",
                  "destination": "vendor/source.py"}
        with patch.object(sys, "path", [str(parent / "tools"), *sys.path]), patch.dict(sys.modules):
            consumers = cli_args.load_vendored("olnm_live_parent_consumers", parent / "tools/vendor_consumers.py")
            registry = consumers.dumps_jsonl({"schema": "vendor-consumers/1", "consumers": [
                {"repository": owner + missing, "lock": "vendor.lock.json", "entries": [source]},
            ]})
        (fixture / "vendor-consumers.jsonl").write_text(registry, encoding="utf-8")
        (fixture / "child-heads.json").write_text(json.dumps({"schema": "child-heads/1", "ref": "main",
            "heads": {owner + missing: {"sha": "a" * 40, "repository_id": 1}}}), encoding="utf-8")
        (fixture / "vendor-catalog.json").write_text(json.dumps({"schema": "vendor-catalog/1", "tools": [
            {"repository": source["repository"], "source": source["source"],
             "commit": "a" * 40, "reason": "synthetic fixture"},
        ]}), encoding="utf-8")
        common = ("test", "--root", fixture, "--checkouts", self.root / "absent checkouts",
                  "--format", "json", "--check")
        for listing in ((), ("--list",)):
            with self.subTest(list_only=bool(listing)):
                args = (*common, "--repos", missing, *listing)
                direct = self.invoke(parent / "tools/vendor_fleet_plan.py", *args)
                delegated = self.invoke(ROOT / "olnm.py", "fleet", *args)
                self.assertEqual((direct.returncode, delegated.returncode), (1, 1), delegated.stderr)
                observed = delegated.json()
                compared = [[{key: value for key, value in row.items() if key != "checked_at"}
                             for row in result.json()["rows"]] for result in (direct, delegated)]
                self.assertEqual(*compared)
                self.assertEqual(len(observed["rows"]), 1)
                row = observed["rows"][0]
                self.assertEqual((row["repository"], row["status"], row["argv"]), (missing, "unavailable", []))
                self.assertIsNone(row["revision"])
                self.assertNotIn("summary", row)
                self.assertEqual(observed["counts"]["unavailable"], 1)
                self.assertEqual(observed["counts"]["success"], 0)

                args = (*common, "--repos", "unknown-fixture", *listing)
                direct = self.invoke(parent / "tools/vendor_fleet_plan.py", *args)
                rejected = self.invoke(ROOT / "olnm.py", "fleet", *args)
                self.assertEqual((direct.returncode, rejected.returncode), (2, 2), rejected.stderr)
                self.assertEqual((direct.stdout, direct.stderr), (rejected.stdout, rejected.stderr))
                self.assertEqual(rejected.stdout, "")
                self.assertIn("unknown-fixture", rejected.stderr)
        self.assertFalse((self.root / "absent checkouts").exists())

    def _inspect_public_workflow(self, row):
        """Inspect a single immutable repository snapshot in an isolated directory."""
        owner = "myon-bioinformatics"
        repo = row["full_name"]
        record = {"repository": repo, "repository_id": row["repository_id"],
                  "status": "unverified", "workflows": [], "timing_ns": {}}
        timing = record["timing_ns"]
        start = perf_counter_ns()
        phase = start
        error_text = None
        try:
            self.assertEqual(repo.split("/")[0], owner)
            self.assertFalse(row["archived"])
            # Only the default branch tip is needed, not the full commit
            # document (which may carry changed files and patches).
            tip = self.ghi.branch_ref(repo, row["default_branch"], transport="urllib")
            self.assertEqual(tip["schema"], "gh-identity-branch/1")
            self.assertEqual(tip["repository"], repo)
            self.assertEqual(tip["branch"], row["default_branch"])
            self.assertIs(tip["exists"], True)
            commit = tip["sha"]
            self.assertRegex(commit, r"^[0-9a-f]{40}$")
            record["commit"] = commit
            timing["resolve"] = perf_counter_ns() - phase
            inventory_started = perf_counter_ns()
            entries = self.ghi.request("GET", f"repos/{repo}/contents/.github/workflows?ref={commit}",
                                       transport="urllib")
            # A capped directory response cannot establish complete coverage.
            self.assertTrue(isinstance(entries, list) and 0 < len(entries) < 1000)
            timing["inventory"] = perf_counter_ns() - inventory_started
            timing["resolve_and_inventory"] = perf_counter_ns() - phase
            phase = perf_counter_ns()
            target = self.root / str(row["repository_id"])
            directory = target / ".github/workflows"
            directory.mkdir(parents=True)
            names = set()
            for entry in entries:
                name = entry["name"]
                if not name.endswith((".yml", ".yaml")):
                    continue
                self.assertTrue(Path(name).name == name and name not in names)
                self.assertEqual(entry["type"], "file")
                names.add(name)
                path = ".github/workflows/" + name
                self.assertEqual(entry["path"], path)
                source = self.ghi.remote_file(repo, path, commit)
                self.assertEqual(source["commit"], commit)
                self.assertEqual(source["repository"], repo)
                self.assertEqual(source["path"], path)
                self.assertEqual(source["blob_sha"], entry["sha"])
                self.assertFalse(source["binary"])
                (directory / name).write_bytes(source["text"].encode("utf-8"))
                record["workflows"].append({"path": path, "blob_sha": source["blob_sha"]})
            self.assertTrue(names)
            timing["fetch"] = perf_counter_ns() - phase
            phase = perf_counter_ns()
            result = self.inspect(target, "run", "ghlint")
            record["rfp"] = result
            self.assertEqual(result["checked"], len(names))
            self.assertFalse(any(f["code"] == "unverified" for f in result["findings"]))
            timing["inspect"] = perf_counter_ns() - phase
            # Policy findings remain evidence, rather than a transport failure.
            if repo == owner + "/myon-bioinformatics.github.io":
                phase = perf_counter_ns()
                path = "pipelines/pages-browser-modules.toml"
                source = self.ghi.remote_file(repo, path, commit)
                definition = target / path
                definition.parent.mkdir(exist_ok=True)
                definition.write_bytes(source["text"].encode("utf-8"))
                args = ("show", definition, "--json")
                direct = self.invoke(self.nagoya, *args, cwd=target)
                delegated = self.invoke(ROOT / "olnm.py", "nagoyaction", *args, cwd=target)
                self.assertEqual((direct.returncode, delegated.returncode), (0, 0), delegated.stderr)
                self.assertEqual(direct.json(), delegated.json())
                record["pipeline"] = {"path": path, "blob_sha": source["blob_sha"],
                                      "show_equal": True, "executed": False}
                timing["pipeline_show"] = perf_counter_ns() - phase
            record["status"] = "inspected"
        except Exception as error:
            record["status"] = "unverified"
            record["error_type"] = type(error).__name__
            record["error_code"] = getattr(error, "code", None)
            error_text = f"{repo}: {type(error).__name__}: {error}"
        finally:
            timing["elapsed"] = perf_counter_ns() - start
        return record, error_text

    def test_all_public_workflow_definitions_through_existing_oneliner(self):
        """One inventory, exact blobs, bounded independent inspection per repository."""
        inventory = self.ghi.list_owner_repositories("myon-bioinformatics", include_forks=True,
                                                     transport="urllib")
        self.assertTrue(inventory["complete"] and inventory["repositories"])
        rows = inventory["repositories"]
        # Disjoint output directories are a precondition for parallel work.
        ids = [row["repository_id"] for row in rows]
        names = [row["full_name"].casefold() for row in rows]
        self.assertTrue(all(type(value) is int and value > 0 for value in ids))
        self.assertEqual(len(set(ids)), len(rows))
        self.assertEqual(len(set(names)), len(rows))
        failures = []
        report_path = ROOT / "reports/workflow-fleet.jsonl"
        report_path.parent.mkdir(exist_ok=True)
        started = perf_counter_ns()
        workers = min(4, len(rows))
        # All workers are read-only apart from their distinct private target.
        # Use the standard executor and a single ordered writer. A failure in
        # one repository cannot suppress observations of unrelated ones.
        with report_path.open("x", encoding="utf-8") as evidence, \
                ThreadPoolExecutor(max_workers=workers) as pool:
            results = pool.map(self._inspect_public_workflow, rows)
            for expected, (record, error) in zip(rows, results, strict=True):
                self.assertEqual(record["repository_id"], expected["repository_id"])
                record["workers"] = workers
                if error is not None:
                    failures.append(error)
                evidence.write(json.dumps(record, ensure_ascii=False) + "\n")
                evidence.flush()
        # Timing is diagnostic, never a pass threshold. Per-repository phase
        # timings are preserved in the existing JSONL, including failure rows.
        print("OLNM_FLEET_TIMING " + json.dumps({
            "repositories": len(rows), "workers": workers,
            "elapsed_ns": perf_counter_ns() - started, "unverified": len(failures),
        }, sort_keys=True), flush=True)
        self.assertFalse(failures, "\n".join(failures))

    def test_parallel_inspection_keeps_independent_failure_evidence(self):
        """Use two disjoint fixtures and the same worker; no external requests."""
        from threading import Barrier
        from unittest.mock import patch

        good = {"full_name": "myon-bioinformatics/fixture-good", "repository_id": 101,
                "default_branch": "main", "archived": False}
        bad = {"full_name": "myon-bioinformatics/fixture-bad", "repository_id": 102,
               "default_branch": "main", "archived": False}
        barrier = Barrier(2)
        commit = "a" * 40
        blob = "b" * 40
        path = ".github/workflows/ci.yml"
        entries = [{"name": "ci.yml", "path": path, "type": "file", "sha": blob}]

        def resolve(repo, branch, **kwargs):
            # Both workers must reach this boundary; a sequential path fails.
            barrier.wait(timeout=5)
            return {"schema": "gh-identity-branch/1", "repository": repo,
                    "branch": branch, "exists": True, "sha": commit}

        def fetch(repo, name, ref):
            return {"commit": ref, "repository": repo, "path": name,
                    "blob_sha": blob if repo == good["full_name"] else "c" * 40,
                    "binary": False, "text": "name: fixture\n"}

        with patch.object(self.ghi, "branch_ref", side_effect=resolve), \
                patch.object(self.ghi, "request", return_value=entries), \
                patch.object(self.ghi, "remote_file", side_effect=fetch), \
                patch.object(self, "inspect", return_value={"checked": 1, "findings": []}) as inspect, \
                ThreadPoolExecutor(max_workers=2) as pool:
            results = list(pool.map(self._inspect_public_workflow, [good, bad]))
        (first, first_error), (second, second_error) = results
        self.assertEqual(first["status"], "inspected")
        self.assertIsNone(first_error)
        self.assertEqual(second["status"], "unverified")
        self.assertIsNotNone(second_error)
        self.assertEqual(second["error_type"], "AssertionError")
        self.assertEqual(inspect.call_count, 1)
        self.assertEqual(first["workflows"], [{"path": path, "blob_sha": blob}])
        self.assertEqual(second["workflows"], [])
        self.assertTrue((self.root / "101" / path).is_file())
        self.assertFalse((self.root / "102" / path).exists())
        self.assertGreater(first["timing_ns"]["elapsed"], 0)
        self.assertGreater(second["timing_ns"]["elapsed"], 0)

    def test_branch_tip_must_be_observed_before_workflow_acquisition(self):
        from unittest.mock import patch

        row = {"full_name": "myon-bioinformatics/fixture-tip", "repository_id": 103,
               "default_branch": "main", "archived": False}
        base = {"schema": "gh-identity-branch/1", "repository": row["full_name"],
                "branch": "main", "exists": True, "sha": "a" * 40}
        for receipt in ({**base, "exists": False, "sha": None},
                        {**base, "branch": "other"},
                        {**base, "repository": "other/repository"},
                        {**base, "sha": "main"},
                        {**base, "schema": "unknown"}):
            with self.subTest(receipt=receipt), \
                    patch.object(self.ghi, "branch_ref", return_value=receipt), \
                    patch.object(self.ghi, "request") as listing, \
                    patch.object(self.ghi, "remote_file") as fetch, \
                    patch.object(self, "inspect") as inspect:
                result, error = self._inspect_public_workflow(row)
                self.assertEqual(result["status"], "unverified")
                self.assertIsNotNone(error)
                self.assertNotIn("commit", result)
                self.assertEqual(result["workflows"], [])
                listing.assert_not_called()
                fetch.assert_not_called()
                inspect.assert_not_called()

    def test_real_pipeline_and_failure_preserve_the_process_contract(self):
        """A real NagoyAction execution, not just a fake argv test or dry-run."""
        definition = self.root / "pipeline with spaces.toml"
        output = self.root / "result.txt"
        payload = "日本語 with spaces $literal"
        writer = [sys.executable, "-c",
                  "from pathlib import Path; import sys; Path('result.txt').write_text(sys.argv[1], encoding='utf-8')",
                  payload]
        for exitcode in (0, 7):
            definition.write_text('name = "olnm-probe"\n[[step]]\nname = "write"\nrun = '
                                  + json.dumps(writer, ensure_ascii=False)
                                  + '\n[[step]]\nname = "exit"\nrun = '
                                  + json.dumps([sys.executable, "-c", f"raise SystemExit({exitcode})"]) + "\n",
                                  encoding="utf-8")
            observations = []
            for script, prefix in ((self.nagoya, ()), (ROOT / "olnm.py", ("nagoyaction",))):
                output.unlink(missing_ok=True)
                result = self.invoke(script, *prefix, "run", definition, "--offline", "--json")
                self.assertEqual(result.returncode, exitcode, result.stderr)
                document = result.json()
                self.assertEqual(document["exit"], exitcode)
                self.assertEqual(output.read_text(encoding="utf-8"), payload)
                for step in document["steps"]:
                    step.pop("started", None)
                    step.pop("ended", None)
                observations.append(document)
            self.assertEqual(*observations)

        # A required but absent pytest target must not become a zero-check pass.
        args = ("localci", "run", "--strict", "--seed", "7", "--pytest", "missing_tests", "--root", self.root)
        direct = self.invoke(self.nagoya, *args)
        delegated = self.invoke(ROOT / "olnm.py", "nagoyaction", *args)
        self.assertEqual((direct.returncode, delegated.returncode), (1, 1), delegated.stderr)
        self.assertEqual((direct.stdout, direct.stderr), (delegated.stdout, delegated.stderr))
        self.assertIn("missing_tests", delegated.stderr)

    def test_real_erroroadrunner_retry_via_olnm_with_warm_tool_cache(self):
        """Real pinned diagnostic tool + real NagoyAction, no fake argv provider."""
        env = dict(self.env, UV_CACHE_DIR=str(self.root / "uv-cache"),
                   UV_TOOL_DIR=str(self.root / "uv-tools"))
        env.pop("UV_OFFLINE", None)
        # Install the exact pinned diagnostic CLI through OLNM's normal route,
        # then use the same isolated cache without another network resolution.
        dial = Path(env["DIAL_FILE"])
        dial.write_text("3\n")
        def call(*args, code=0, stdin=None):
            result = run_cli(ROOT / "olnm.py", *args, cwd=self.root, env=env,
                             python_options=("-S", "-B"), timeout=180, stdin=stdin)
            self.assertFalse(result.timed_out or result.output_limited, result.stderr)
            self.assertEqual(result.returncode, code, result.stdout + result.stderr)
            return result
        self.assertIn("squad", call("erroroadrunner", "--help").stdout)
        self._observe_saved_parent_audit(call, dial=3)
        self._digest_saved_test_report(call, dial=3)
        self._observe_saved_junit_signals(call)
        call("pythdragoras", "--help")
        dial.write_text("0\n")
        self.assertIn("squad", call("erroroadrunner", "--help").stdout)
        self._observe_saved_parent_audit(call, dial=0)
        self._digest_saved_test_report(call, dial=0)
        self._observe_saved_junit_signals(call)
        self._compare_xprobe_history(call)
        self._replay_harvested_diagnostics(call, env)
        # A successful command stays on the sentinel's light STOP path.
        sentinel = ("erroroadrunner", "run", "--offline", "--squads", "none",
                    "--format", "short", "--")
        healthy = call(*sentinel, sys.executable, "-I", "-S", "-B", "-c", "pass")
        self.assertIn("sentinel: STOP exit=0", healthy.stdout)
        helper = self.root / "job.py"
        helper.write_text(
            "import sys\nfrom pathlib import Path\n"
            "with Path('calls.txt').open('a', encoding='utf-8') as f: f.write(sys.argv[1] + '\\n')\n"
            "raise SystemExit(7 if sys.argv[1] == 'verify' and Path('fail').exists() else 0)\n",
            encoding="utf-8")
        definition = self.root / "pipeline with spaces.toml"
        steps = [("prepare", []), ("verify", ["prepare"]), ("finish", ["verify"]),
                 ("independent", [])]
        body = 'name = "olnm-retry"\nfailure_policy = "collect"\n'
        for name, needs in steps:
            body += ("\n[[step]]\nname = " + json.dumps(name)
                     + "\nrun = " + json.dumps([sys.executable, "-I", "-S", "-B", "job.py", name])
                     + "\nneeds = " + json.dumps(needs) + "\ntimeout_seconds = 10\n")
        definition.write_text(body, encoding="utf-8")
        ledger = self.root / "CI 履歴.jsonl"
        calls = self.root / "calls.txt"
        (self.root / "fail").touch()
        # First response: wrap the real collect invocation in Err-o-RoadRunner.
        # Keep the child's failure code, diagnose without inventing a test pass,
        # and do not create a second persistent diagnostic report.
        failed = call(*sentinel, sys.executable, "-S", "-B", ROOT / "olnm.py",
                      "nagoyaction", "run", definition, "--ledger", ledger, code=7)
        self.assertTrue(any(line.startswith("F ") for line in failed.stdout.splitlines()),
                        failed.stdout)
        self.assertEqual(calls.read_text().splitlines(), ["prepare", "verify", "independent"])
        initial = ledger.read_bytes()
        opts = ("--retry-ledger", ledger, "--diagnose-with",
                sys.executable, ROOT / "olnm.py", "erroroadrunner")
        preview = call("nagoyaction", "show", definition, *opts, "--json").json()
        self.assertEqual([s["name"] for s in preview["steps"]], ["prepare", "verify", "finish"])
        self.assertEqual(ledger.read_bytes(), initial)
        # Still failing: do not claim the first retry resolved the error.
        calls.unlink()
        call("nagoyaction", "run", definition, *opts, code=7)
        self.assertEqual(calls.read_text().splitlines(), ["prepare", "verify"])
        expanded_before = ledger.read_bytes()
        self.assertTrue(expanded_before.startswith(initial))

        # Close the first historical attempt into a CCCC archive before
        # retrying again. The latest failed attempt must remain diagnosable.
        packed = call("nagoyaction", "ledger", "compact", ledger).json()
        self.assertTrue(packed["compacted"], packed)
        self.assertLess(packed["after_bytes"], packed["before_bytes"])
        self.assertEqual(call("nagoyaction", "ledger", "history", ledger).stdout.encode("utf-8"),
                         expanded_before)
        verified = call("nagoyaction", "ledger", "verify", ledger).json()
        self.assertTrue(verified["archive_integrity_verified"])
        self.assertFalse(verified["execution_verified"])
        compacted = ledger.read_bytes()
        self.assertEqual(call("nagoyaction", "show", definition, *opts, "--json").json(), preview)
        self.assertEqual(ledger.read_bytes(), compacted)

        # Resolve the fixture's root cause, then run only the required closure.
        (self.root / "fail").unlink()
        calls.unlink()
        call("nagoyaction", "run", definition, *opts)
        self.assertEqual(calls.read_text().splitlines(), ["prepare", "verify", "finish"])
        self.assertTrue(ledger.read_bytes().startswith(compacted))
        expanded = call("nagoyaction", "ledger", "history", ledger).stdout.encode("utf-8")
        self.assertTrue(expanded.startswith(expanded_before))
        rows = [json.loads(line) for line in expanded.split(b"\n") if line]
        self.assertEqual(sum(row.get("kind") == "plan" for row in rows), 3)
        diagnoses = [row for row in rows if row.get("kind") == "diagnosis"]
        self.assertEqual(len(diagnoses), 2)
        for diagnosis in diagnoses:
            self.assertFalse(diagnosis["observation"]["provenance_verified"])
            self.assertFalse(diagnosis["observation"]["rerun_performed"])

        packed = call("nagoyaction", "ledger", "compact", ledger).json()
        self.assertTrue(packed["compacted"], packed)
        self.assertEqual(packed["archives"], 2)
        self.assertEqual(call("nagoyaction", "ledger", "history", ledger).stdout.encode("utf-8"),
                         expanded)
        self.assertEqual(list(self.root.glob("*.json")), [])
        self.assertEqual(list(self.root.glob("*.jsonl")), [ledger])
        final = ledger.read_bytes()
        self.assertFalse(call("nagoyaction", "ledger", "compact", ledger).json()["compacted"])
        call("nagoyaction", "run", definition, *opts, code=2)
        self.assertEqual(ledger.read_bytes(), final)
        # An altered archived record fails integrity verification without
        # changing the evidence or triggering another job.
        corrupt = [json.loads(line) for line in final.split(b"\n") if line]
        corrupt[0]["data"] = "AAAA"
        changed = b"".join((json.dumps(row, ensure_ascii=False, separators=(",", ":")) + "\n")
                           .encode("utf-8") for row in corrupt)
        ledger.write_bytes(changed)
        call("nagoyaction", "ledger", "verify", ledger, code=2)
        call("nagoyaction", "run", definition, *opts, code=2)
        self.assertEqual(ledger.read_bytes(), changed)
        self.assertEqual(calls.read_text().splitlines(), ["prepare", "verify", "finish"])
        ledger.write_bytes(final)
        print("OLNM_FIRST_RESPONSE_EVIDENCE " + json.dumps({
            "initial_exit": 7, "unresolved_retry_exit": 7, "resolved_retry_exit": 0,
            "declared_steps": 4, "resolved_retry_executed": 3,
            "attempts": 3, "diagnoses": 2, "archived_segments": 2,
            "expanded_bytes": len(expanded), "compacted_bytes": len(final),
            "persistent_json": 0, "persistent_jsonl": 1,
        }, sort_keys=True), flush=True)

    def _digest_saved_test_report(self, call, *, dial):
        """Digest completed ordinary-test evidence through the pinned CLI."""
        import re
        from hashlib import sha256
        from zipfile import ZipFile

        reports = {}
        for name in ("junit.xml", "junit-long.xml"):
            source = ROOT / "reports" / name
            self.assertTrue(source.is_file(), f"{name} must be ready before the live audit")
            reports[source] = source.read_bytes()
        with tempfile.TemporaryDirectory(prefix="artifact-digest-", dir=self.root) as directory:
            root = Path(directory)
            archive = root / "ordinary tests.zip"
            with ZipFile(archive, "w") as saved:
                for source, raw in reports.items():
                    saved.writestr(source.name, raw)
            archived = archive.read_bytes()
            working_entries = set(self.root.iterdir())
            result = call("erroroadrunner", "digest", archive, "--limit", "5", "--width", "300")
            for source in reports:
                self.assertRegex(result.stdout, rf"(?m)^junit {re.escape(source.name)}: "
                                                r"tests=[1-9][0-9]* failures=0 errors=0 skipped=0$")
            self.assertIn("failing JUnit records: 0\n", result.stdout)
            self.assertIn("unverifiable inputs: 0\n", result.stdout)

            truncated = root / "truncated.ZIP"
            damaged = archived[:len(archived) // 2]
            truncated.write_bytes(damaged)
            missing = root / "not-collected.zip"
            call("erroroadrunner", "digest", truncated, code=2)
            call("erroroadrunner", "digest", missing, code=2)
            self.assertEqual(archive.read_bytes(), archived)
            self.assertEqual(truncated.read_bytes(), damaged)
            self.assertEqual(set(root.iterdir()), {archive, truncated})
            self.assertEqual(set(self.root.iterdir()), working_entries)
        for source, raw in reports.items():
            self.assertEqual(source.read_bytes(), raw)
            print("OLNM_ARTIFACT_DIGEST_EVIDENCE " + json.dumps({
                "dial": dial, "source": source.relative_to(ROOT).as_posix(), "source_sha256": sha256(raw).hexdigest(),
                "archive_exit": 0, "truncated_zip_exit": 2, "missing_zip_exit": 2,
                "source_unchanged": True, "archive_unchanged": True, "extracted_files": 0,
                "coverage": "supplied_files_only",
            }, sort_keys=True), flush=True)

    def _compare_xprobe_history(self, call):
        """Two independent real xprobe captures, using the warmed offline EoRR."""
        node = "tests/test_pytest_adapter.py::test_native_outcomes_and_explore[True]"
        reports = []
        for label in ("previous", "current"):
            evidence = self.root / label
            env = dict(self.env, FAILURE_EVIDENCE_DIR=str(evidence),
                       PYTEST_DISABLE_PLUGIN_AUTOLOAD="1", PYTEST_ADDOPTS="")
            result = cli_args.run_command(cli_args.pytest_command([node], quiet=True),
                                          cwd=self.xprobe.parent, env=env, timeout=60)
            self.assertEqual(result.returncode, 0, result.stderr)
            receipt = json.loads((evidence / "receipt.json").read_text(encoding="utf-8"))
            self.assertEqual(receipt["exitstatus"], 1)
            reports.append(evidence / "junit.xml")
        result = call("erroroadrunner", "junit-history", *reports)
        self.assertNotIn("SECRET_", result.stdout)
        rows = json.loads(result.stdout)
        self.assertEqual([row["kind"] for row in rows], ["failure"] * 3 + ["error"] * 2)
        self.assertEqual([row["status"] for row in rows], ["repeated"] * 5)
        self.assertEqual([row["previous_event"] for row in rows], list(range(1, 6)))

    def _observe_saved_junit_signals(self, call):
        """The real launcher preserves failure and unavailable-evidence signals."""
        cases = (
            ("failure", '<testsuite xmlns="urn:junit"><testcase name="failure">'
             '<failure message="expected failure"/></testcase></testsuite>',
             "tests=1 failures=1 errors=0 skipped=0", True),
            ("collection", '<j:testsuite xmlns:j="urn:junit" name="collection">'
             '<j:error message="collection failed"/></j:testsuite>',
             "tests=0 failures=0 errors=1 skipped=0", True),
            ("skipped", '<testsuite xmlns="urn:junit"><testcase name="skip">'
             '<skipped/></testcase></testsuite>',
             "tests=1 failures=0 errors=0 skipped=1", False),
            ("passed", '<testsuite xmlns="urn:junit"><testcase name="pass"/></testsuite>',
             "tests=1 failures=0 errors=0 skipped=0", False),
        )
        with tempfile.TemporaryDirectory(prefix="junit-signals-", dir=self.root) as directory:
            root = Path(directory)
            source, report = root / "observed.xml", root / "diagnosis.json"
            command = (sys.executable, "-I", "-S", "-B", "-c", "pass")
            args = ("erroroadrunner", "run", "--offline", "--squads", "none",
                    "--format", "short", "--junit", source, "--report-json", report)
            for name, xml, summary, failed in cases:
                with self.subTest(junit=name):
                    source.write_text(xml, encoding="utf-8")
                    raw = source.read_bytes()
                    digest = call("erroroadrunner", "digest", source, code=int(failed))
                    self.assertIn("junit observed.xml: " + summary, digest.stdout)
                    report.unlink(missing_ok=True)
                    result = call(*args, "--exit-mode", "signal", "--", *command,
                                  code=int(failed))
                    if failed:
                        observed = json.loads(report.read_text(encoding="utf-8"))
                        self.assertIs(observed["outcome"]["junit_failure"], True)
                        self.assertEqual(observed["outcome"]["raw_exit_code"], 0)
                        # Child mode preserves the successful process exit even
                        # when its supplied JUnit requires investigation.
                        call(*args, "--exit-mode", "child", "--", *command)
                    else:
                        self.assertIn("sentinel: STOP exit=0", result.stdout)
                        self.assertFalse(report.exists())
                    self.assertEqual(source.read_bytes(), raw)

            for unavailable in (b"<testsuite>", b"<unrelated/>", None):
                report.unlink(missing_ok=True)
                source.unlink(missing_ok=True)
                if unavailable is not None:
                    source.write_bytes(unavailable)
                result = call(*args, "--exit-mode", "signal", "--", *command, code=1)
                self.assertNotIn("sentinel: STOP", result.stdout)
                observed = json.loads(report.read_text(encoding="utf-8"))
                self.assertIn("junit_evidence_invalid", observed["escalation_reasons"])
                self.assertFalse(observed["outcome"]["junit_failure"])
                self.assertTrue(observed["triage"]["not_found"])
            # Missing JUnit must not erase a separately observed child failure.
            call(*args, "--exit-mode", "child", "--", *command[:-1],
                 "raise SystemExit(7)", code=7)
            observed = json.loads(report.read_text(encoding="utf-8"))
            self.assertEqual(observed["outcome"]["raw_exit_code"], 7)
            self.assertIn("non_zero_exit", observed["escalation_reasons"])
            self.assertIn("junit_evidence_invalid", observed["escalation_reasons"])
            known_failure = root / "failed.xml"
            known_failure.write_text(cases[0][1], encoding="utf-8")
            call(*args, "--junit", known_failure, "--exit-mode", "signal", "--", *command, code=1)
            observed = json.loads(report.read_text(encoding="utf-8"))
            self.assertIs(observed["outcome"]["junit_failure"], True)
            self.assertTrue({"junit_failure", "junit_evidence_invalid"}
                            <= set(observed["escalation_reasons"]))

    def _observe_saved_parent_audit(self, call, *, dial):
        """The pinned diagnostic owner preserves unknowns through the real launcher."""
        with tempfile.TemporaryDirectory(prefix="parent-audit-", dir=self.root) as directory:
            root = Path(directory)
            source, report = root / "saved audit.json", root / "observation.json"
            snapshot = {
                "schema": "parent-audit/1", "owner": "example",
                "generated_at": "2026-11-10T00:00:00Z",
                "repositories": ["alpha", "beta"], "truncated": ["alpha"], "errors": [],
                "records": [
                    {"id": "alpha#1", "repository": "alpha", "kind": "pr",
                     "ci": "FAILED", "head_sha": "a" * 40},
                    {"id": "alpha#2", "repository": "alpha", "kind": "pr",
                     "ci": "COMPLETE", "head_sha": "a" * 40, "ci_head": "b" * 40},
                    {"id": "beta#i1", "repository": "beta", "kind": "issue"}],
            }
            source.write_text(json.dumps(snapshot), encoding="utf-8")
            before = source.read_bytes()
            args = ("erroroadrunner", "squad", "--parent-audit", source,
                    "--repository", "alpha", "--offline", "--squads", "none")
            call(*args, "--report-json", report)
            result = json.loads(report.read_text(encoding="utf-8"))
            self.assertEqual(result["mode"], "evidence")
            self.assertIsNone(result["outcome"]["exit_code"])
            self.assertEqual(result["command"]["argv"], [])
            self.assertFalse(result.get("records"))
            observation = result["parent_audit_observation"]
            self.assertEqual(observation["schema"], "github-repository-observations/1")
            self.assertIsNone(observation["current_ci_failed"])
            self.assertFalse(observation["provenance_verified"])
            self.assertFalse(observation["rerun_performed"])
            rows = observation["report"]["records"]
            self.assertEqual([row["raw"] for row in rows], snapshot["records"][:2])
            self.assertEqual([row["derived"]["observed_ci"] for row in rows], ["FAILED", None])
            self.assertEqual(observation["report"]["counts"], {"pr": 2})
            self.assertEqual({row["reason"] for row in observation["report"]["unknown"]}, {
                "repository observation truncated",
                "PR CI or head identity unavailable or inconsistent"})
            self.assertEqual(source.read_bytes(), before)
            # Exit zero means a report was generated, including its unknown findings.
            # Invalid input must still fail without publishing or overwriting evidence.
            call(*args, "--report-json", source, code=2)
            self.assertEqual(source.read_bytes(), before)
            report.unlink()
            call("erroroadrunner", "squad", "--parent-audit", source, "--offline",
                 "--report-json", report, code=2)
            self.assertFalse(report.exists())
            for payload in ("{", '{"schema":"parent-audit/2"}',
                            '{"schema":"parent-audit/1","schema":"parent-audit/1"}'):
                with self.subTest(dial=dial, invalid_payload=payload):
                    source.write_text(payload, encoding="utf-8")
                    call(*args, "--report-json", report, code=2)
                    self.assertFalse(report.exists())
                    self.assertEqual(source.read_text(encoding="utf-8"), payload)
        print("OLNM_PARENT_AUDIT_EVIDENCE " + json.dumps({
            "dial": dial, "observed_records": len(rows),
            "unknown_findings": len(observation["report"]["unknown"]),
            "current_ci_failed": observation["current_ci_failed"],
            "rerun_performed": observation["rerun_performed"],
            "invalid_inputs_rejected": 3, "source_unchanged": True,
        }, sort_keys=True), flush=True)

    def _replay_harvested_diagnostics(self, call, env):
        """Historical evidence, never a live failure or a remote retry."""
        from collections import Counter
        from hashlib import sha256
        from io import BytesIO
        from unittest.mock import patch

        from olnm import _STDLIB_TOOLS

        checkout = ROOT / ".olnm-live/eorr-harvest"
        revision = "b32d40a05f956dc1896ef0c9bb8879025fe2ed36"
        parent = "f25d320e0ae6ce6ec558e56282678c1eec13ee3a"
        manifest = "tests/fixtures/corpus.jsonl"

        def git(*args):
            result = cli_args.run_command(cli_args.Command(("git", *args)),
                                          cwd=checkout, env=env, timeout=30, check=True)
            return result.stdout

        self.assertEqual(git("rev-parse", "HEAD").strip(), revision)
        self.assertEqual(git("rev-parse", "HEAD^1").strip(), parent)
        delta = git("diff", "--no-ext-diff", "--no-textconv", "--no-renames", "--unified=0",
                    parent, revision, "--", manifest).splitlines()
        self.assertFalse(any(line.startswith("-") and not line.startswith("--- ") for line in delta))
        additions = [json.loads(line[1:]) for line in delta
                     if line.startswith("+") and not line.startswith("+++ ")]
        self.assertEqual(len(additions), 176)
        self.assertTrue(all(row.get("format") == "junit-xml" and "xml" in row
                            and "data" not in row for row in additions))
        # Use only the XML projection; no special treatment of a producing repository.
        ids = [row["id"] for row in additions]
        self.assertEqual(len(set(ids)), len(ids))
        self.assertEqual(len({(r["repo"], r["run_id"], r["artifact_id"], r["source_file"])
                              for r in additions}), len(additions))
        self.assertEqual(len({r["repo"] for r in additions}), 29)

        # Reuse the provider's independent golden expectations and SHA checks
        # in one isolated process; do not start a process for every case.
        nodes = [f"tests/test_corpus.py::test_junit_corpus_golden[{i}]" for i in ids]
        nodes.append("tests/test_corpus.py::test_junit_evidence_identity_and_unavailable_records")
        golden = run_cli("pytest", "-q", "-p", "no:cacheprovider", *nodes,
                         cwd=checkout, env=env, python_options=("-B", "-m"), timeout=180)
        self.assertFalse(golden.timed_out or golden.output_limited, golden.stderr)
        self.assertEqual(golden.returncode, 0, golden.stdout + golden.stderr)

        # Reuse NagoyAction's pinned CCCC vendor and EoRR's vendored Ironmate.
        cccc = cli_args.load_vendored("olnm_live_harvest_cccc",
                                       self.nagoya.parent / "vendor/cacherecycle.py")
        corpus = (checkout / "tests/fixtures/junit_corpus").resolve()
        # Freeze evidence, not the implementation under regression. Locate the
        # same installed EoRR that OLNM just warmed, with its recorded Git origin.
        # No cache-layout guesses, extra install or import of harvest-era code.
        tool = _STDLIB_TOOLS["erroroadrunner"]
        origin = f"https://github.com/myon-bioinformatics/{tool['repo']}.git"
        located = cli_args.run_command(cli_args.Command((
            "uv", "--offline", "tool", "run", "--from", f"git+{origin}@{tool['commit']}",
            "python", "-I", "-B", "-c",
            "import errlib, importlib.metadata, json; from pathlib import Path; "
            "print(json.dumps({'path': str(Path(errlib.__file__).resolve()), "
            "'origin': json.loads(importlib.metadata.distribution('err-o-roadrunner')"
            ".read_text('direct_url.json'))}))",
        )), cwd=self.root, env=env, timeout=30, check=True)
        self.assertFalse(located.timed_out or located.output_limited, located.stderr)
        locate = json.loads(located.stdout)
        self.assertEqual(locate["origin"]["url"], origin)
        self.assertEqual(locate["origin"]["vcs_info"], {
            "vcs": "git", "commit_id": tool["commit"], "requested_revision": tool["commit"]})
        provider = Path(locate["path"])
        with patch.object(sys, "path", [str(provider.parent.parent), *sys.path]):
            import errlib
            from errlib.corpus import read_corpus_rows
            from errlib.squad import parse_junit_failure_records, records_to_normalized_errors
            from errlib.triage import parse_junit_file, validate_junit_paths
            from errlib.xml_structure import MAX_XML_BYTES, xml_inventory

            self.assertEqual(Path(errlib.__file__).resolve(), provider)
            xml_rows = read_corpus_rows(checkout / manifest, kind="xml")
            registered = {row["id"]: row for row in xml_rows}
            self.assertEqual(len(registered), len(xml_rows))
            self.assertEqual([registered[i] for i in ids], additions)
            aoi = [r for r in additions if r["repo"] == "myon-bioinformatics/Aoi"
                   and r["run_id"] == 48775074258]
            self.assertEqual(len(aoi), 2)
            target = next(r for r in aoi if r["source_file"] == "pytest-3.15.xml")
            self.assertEqual(target["artifact_id"], 16517844374)
            self.assertEqual(target["sha256"], "e590875e4b06df91bce4b6716d498f7d1c319c32e8a074269febb64eb0c753da")
            recovery = next(row for row in aoi if row != target)
            self.assertEqual(recovery["artifact_id"], 16517679668)
            self.assertEqual(recovery["sha256"], "a17c65166f59ea212d986f280a37b05c678dc4b5635a8289f9d676486f8cf5a5")

            with tempfile.TemporaryDirectory(prefix="harvest-replay-", dir=self.root) as directory:
                temporary = Path(directory)
                restored_cases = temporary / "cases"
                restored_cases.mkdir()
                raw_bytes = compressed_bytes = classified = unknown = 0
                kinds, error_types = Counter(), Counter()
                aoi_reports = {}
                for row in additions:
                    with self.subTest(evidence=row["id"]):
                        self.assertEqual(row["xml"], f"cases/{row['id']}.xml")
                        source = (corpus / row["xml"]).resolve(strict=True)
                        self.assertTrue(source.is_relative_to(corpus))
                        with source.open("rb") as stream:
                            raw = stream.read(MAX_XML_BYTES + 1)
                        self.assertLessEqual(len(raw), MAX_XML_BYTES)
                        self.assertEqual(sha256(raw).hexdigest(), row["sha256"])
                        # Parse strictly before the record parser can return
                        # an empty list for an unreadable file.
                        document = parse_junit_file(source)
                        self.assertTrue(validate_junit_paths([str(source)]))
                        inventory = xml_inventory(raw)
                        details = sum(inventory["elements"].get(tag, 0) for tag in ("failure", "error"))
                        self.assertGreater(details, 0)
                        original = parse_junit_failure_records(source)
                        errors = records_to_normalized_errors(original)
                        # A before/after equality alone also passes when both
                        # parsers silently drop the same failure records.
                        self.assertEqual(len(original), details)
                        self.assertEqual(len(errors), len(original))
                        kinds.update(record["kind"] for record in errors)
                        error_types.update(record["error_type"] for record in original)
                        untyped = [record for record in original if record["error_type"] == "Unknown"]
                        classified += not untyped
                        unknown += bool(untyped)
                        for record in untyped:
                            self.assertTrue(record["test_id"].startswith("ci.recovery."))
                        for record in errors:
                            self.assertTrue(record["test_id"] and record["error_type"] and record["signature"])

                        restored = restored_cases / source.name
                        try:
                            with cccc.temporary_compressed(max_bytes=MAX_XML_BYTES) as packed:
                                packed.write(raw)
                                self.assertEqual((packed.sha256, packed.size), (row["sha256"], len(raw)))
                                raw_bytes += packed.size
                                compressed_bytes += packed.compressed_size
                                with packed.restore() as stream:
                                    decoded = stream.read(MAX_XML_BYTES + 1)
                                self.assertEqual(decoded, raw)
                                restored.write_bytes(decoded)
                                if row == target:
                                    compressed = cccc.unspell(packed.spell(64))
                                    self.assertEqual(len(compressed), packed.compressed_size)
                                    middle = len(compressed) // 2
                                    corrupt = (compressed[:middle] + bytes([compressed[middle] ^ 1])
                                               + compressed[middle + 1:])
                                    for label, payload, size, digest in (
                                        ("corrupted", corrupt, len(raw), row["sha256"]),
                                        ("truncated", compressed[:-1], len(raw), row["sha256"]),
                                        ("trailing", compressed + b"\x00", len(raw), row["sha256"]),
                                        ("wrong-size", compressed, len(raw) + 1, row["sha256"]),
                                        ("wrong-digest", compressed, len(raw), "0" * 64),
                                    ):
                                        with self.subTest(compression=label), BytesIO() as staging:
                                            with self.assertRaises(cccc.IntegrityError):
                                                cccc.inflate_verified(BytesIO(payload), staging,
                                                                      size=size, sha256=digest)
                            parse_junit_file(restored)
                            replayed = parse_junit_failure_records(restored)
                            self.assertEqual(replayed, original)
                            self.assertEqual(records_to_normalized_errors(replayed), errors)

                            if row in aoi:
                                case_directory = temporary / row["id"]
                                case_directory.mkdir()
                                suite = document.find("testsuite")
                                self.assertIsNotNone(suite)
                                # Harvest keeps failed cases and the original
                                # suite totals; 1,946 cases were not replayed.
                                self.assertEqual(len(suite.findall("testcase")), 1)
                                self.assertEqual(len(original), 1)
                                record = original[0]
                                if row == target:
                                    self.assertEqual(tuple(suite.attrib[k] for k in
                                                           ("tests", "failures", "errors", "skipped")),
                                                     ("1946", "1", "0", "4"))
                                    self.assertEqual(record["test_id"],
                                        "tests.test_survey_third_party::test_committed_inventory_matches_the_tree")
                                    self.assertEqual(record["error_type"], "AssertionError")
                                    self.assertIn("inventory diff", record["message"])
                                    self.assertEqual(errors[0]["kind"], "assertion")
                                    digest = call("erroroadrunner", "digest", source,
                                                  "--limit", "1", "--width", "300", code=1)
                                    self.assertIn("tests=1 failures=1 errors=0 skipped=0", digest.stdout)
                                    self.assertIn(record["test_id"], digest.stdout)
                                    self.assertIn("failing JUnit records: 1\n", digest.stdout)
                                    self.assertIn("unverifiable inputs: 0\n", digest.stdout)
                                    self.assertEqual(source.read_bytes(), raw)
                                    print("OLNM_ARTIFACT_DIGEST_EVIDENCE " + json.dumps({
                                        "source": row["id"], "source_sha256": row["sha256"],
                                        "historical_failure_exit": 1, "failing_testcases": 1,
                                        "observed_testcases": 1, "scope": "saved_testcase_elements",
                                        "unverifiable_inputs": 0, "source_unchanged": True,
                                        "current_ci_failed": None,
                                    }, sort_keys=True), flush=True)
                                else:
                                    self.assertEqual(record["test_id"],
                                        "ci.recovery.run-48775074258.attempt-1::job-149949123113 (failure)")
                                    self.assertEqual(record["error_type"], "Unknown")
                                    self.assertEqual(errors[0]["kind"], "junit")
                                with source.open("rb") as stream:
                                    with self.assertRaises(cccc.IntegrityError):
                                        cccc.verify_stream(stream, sha256="0" * 64, size=len(raw))
                                # Actual OLNM -> NagoyAction -> EoRR evidence mode.
                                # Diagnosing a historical failure is successful execution.
                                definition = case_directory / "historical.toml"
                                body = 'name = "historical-diagnosis"\nfailure_policy = "collect"\n'
                                paths = []
                                for label, xml in (("original", source), ("restored", restored)):
                                    report = case_directory / f"{label}.json"
                                    paths.append(report)
                                    command = [sys.executable, "-S", "-B", str(ROOT / "olnm.py"),
                                               "erroroadrunner", "squad", "--junit", str(xml),
                                               "--offline", "--squads", "none", "--format", "short",
                                               "--project-root", str(case_directory), "--report-json", str(report)]
                                    body += ("\n[[step]]\nname = " + json.dumps(label)
                                             + "\nneeds = " + json.dumps([] if label == "original" else ["original"])
                                             + "\nrun = " + json.dumps(command)
                                             + "\ntimeout_seconds = 60\n")
                                definition.write_text(body, encoding="utf-8")
                                # Collect mode requires explicit dependency receipts
                                # and streamed child logs. The diagnostic children
                                # already receive --offline; this is not a network
                                # step or a request to reuse a historical CI verdict.
                                ledger = case_directory / "historical.jsonl"
                                plan = call("nagoyaction", "show", definition, "--json").json()
                                self.assertEqual([step["name"] for step in plan["steps"]],
                                                 ["original", "restored"])
                                self.assertEqual([step["needs"] for step in plan["steps"]],
                                                 [[], ["original"]])
                                self.assertFalse(any(step["network"] for step in plan["steps"]))
                                call("nagoyaction", "run", definition, "--ledger", ledger)
                                observations = [json.loads(line) for line in ledger.read_bytes().split(b"\n") if line]
                                self.assertEqual(observations[0]["kind"], "plan")
                                self.assertEqual(observations[0]["plan"], plan)
                                self.assertEqual(len(observations), 5)
                                self.assertEqual([row["status"] for row in observations[1:]],
                                                 ["started", "completed", "started", "completed"])
                                self.assertEqual([row["step"] for row in observations[1:]],
                                                 ["original", "original", "restored", "restored"])
                                self.assertEqual({row["run_id"] for row in observations},
                                                 {observations[0]["run_id"]})
                                self.assertEqual([row["effective_exit_code"] for row in observations[1:]
                                                  if row["status"] == "completed"], [0, 0])
                                reports = [json.loads(path.read_text(encoding="utf-8")) for path in paths]
                                aoi_reports[row["id"]] = reports
                                for report in reports:
                                    self.assertEqual(report["schema"], "sentinel-report/v1")
                                    self.assertEqual(report["mode"], "evidence")
                                    self.assertIsNone(report["outcome"]["exit_code"])
                                    self.assertIsNone(report["outcome"]["raw_exit_code"])
                                    self.assertIs(report["outcome"]["junit_failure"], True)
                                    self.assertEqual(report["command"]["argv"], [])
                                    self.assertEqual(len(report["records"]), 1)
                                    self.assertEqual(report["records"][0]["test_id"], record["test_id"])
                                    self.assertEqual(report["records"][0]["error_type"], record["error_type"])
                                    self.assertTrue(report["groups"])
                                    self.assertTrue(report["top_causes"])
                                for field in ("records", "groups", "top_causes", "matrix"):
                                    self.assertEqual(reports[0][field], reports[1][field], field)
                        finally:
                            restored.unlink(missing_ok=True)

                self.assertEqual(set(aoi_reports), {row["id"] for row in aoi})
                self.assertEqual((classified, unknown), (86, 90))
                self.assertEqual(kinds, {"assertion": 134, "junit": 161})
                self.assertEqual(error_types, {"AssertionError": 134, "Unknown": 153,
                    "ValueError": 3, "aoi_vendor_uv_tool_build.UvToolBuildError": 2,
                    "RuntimeError": 2, "SyntaxError": 1})
                self.assertEqual(sum(error_types.values()), 295)
                self.assertTrue(all(row["job"] is None for row in additions))
                # A valid failure must not hide a later missing/invalid input.
                invalid_report = temporary / "unobserved.json"
                for label, payload in (
                    ("not-collected", None),
                    ("truncated", b"<testsuites><testsuite>"),
                    ("wrong-root", b"<unobserved/>"),
                    ("doctype", b'<!DOCTYPE testsuite [<!ENTITY hidden "failure">]>'
                                 b'<testsuite>&hidden;</testsuite>'),
                ):
                    with self.subTest(evidence_boundary=label):
                        missing = temporary / (label + ".xml")
                        if payload is not None:
                            missing.write_bytes(payload)
                        call("erroroadrunner", "squad", "--junit", corpus / target["xml"],
                             "--junit", missing, "--offline", "--squads", "none",
                             "--report-json", invalid_report, code=2)
                        self.assertFalse(invalid_report.exists())
                verdicts = call("pythdragoras", "conditions", stdin=json.dumps({
                    "facts": {"verified_payloads": classified + unknown,
                              "historical_inventory_mismatch": True, "harvest_coverage_complete": False,
                              "failure_records": sum(error_types.values()),
                              "unknown_error_types": error_types["Unknown"]},
                    "conditions": {
                        "payloads_verified": {"col": "verified_payloads", "op": "==", "value": 176},
                        "historical_failure": {"col": "historical_inventory_mismatch", "op": "==", "value": True},
                        "current_failure": {"col": "current_ci_failed", "op": "==", "value": True},
                        "harvest_complete": {"col": "harvest_coverage_complete", "op": "==", "value": True},
                        "complete_run_coverage": {"col": "all_expected_reports_observed", "op": "==", "value": True},
                        "missing_report_passed": {"col": "missing_report_passed", "op": "==", "value": True},
                        "failure_records_preserved": {"col": "failure_records", "op": "==", "value": 295},
                        "all_error_types_observed": {"col": "unknown_error_types", "op": "==", "value": 0},
                        "manifest_job_observed": {"col": "manifest_job", "op": "==", "value": True},
                    },
                })).json()
                self.assertEqual(verdicts, {"payloads_verified": True, "historical_failure": True,
                                            "current_failure": None, "harvest_complete": False,
                                            "complete_run_coverage": None,
                                            "missing_report_passed": None,
                                            "failure_records_preserved": True,
                                            "all_error_types_observed": False,
                                            "manifest_job_observed": None})
                self.assertEqual(git("status", "--porcelain", "--untracked-files=no"), "")
                print("OLNM_HISTORICAL_DIAGNOSTICS " + json.dumps({
                    "corpus_revision": revision, "parent_revision": parent,
                    "diagnostic_revision": tool["commit"],
                    "historical_entries": 176, "repositories": 29,
                    "classified_entries": classified, "detail_unobserved_entries": unknown,
                    "failure_records": sum(error_types.values()),
                    "error_type_counts": dict(error_types), "kind_counts": dict(kinds),
                    "raw_bytes": raw_bytes, "compressed_bytes": compressed_bytes,
                    "current_ci_failed": None, "harvest_coverage_complete": False,
                    "complete_run_coverage": None,
                    "remote_rerun_performed": False,
                }, sort_keys=True), flush=True)

    def test_workflow_policy_finding_is_not_lost_by_oneliner(self):
        """Use the provider's actual failure status and YAML reader, not a second parser."""
        directory = self.root / ".github/workflows"
        directory.mkdir(parents=True)
        (directory / "ci.yml").write_text(
            "name: CI\non: push\njobs:\n  test:\n    runs-on: ubuntu-latest\n"
            "    steps:\n      - run: |\n          python -c 'print(1)'\n          python -c 'print(2)'\n",
            encoding="utf-8")
        direct = self.inspect(self.root, "actionlint")
        through_shell = self.inspect(self.root, "run", "ghlint")
        self.assertFalse(direct["ok"], direct)
        self.assertEqual(direct, through_shell)


@unittest.skipUnless(os.environ.get("OLNM_FLEET_AUDIT") == "1",
                     "explicit fixed-revision media integration lane")
class TestLiveMakimonoSource(unittest.TestCase):
    def test_saved_social_evidence_through_installed_source_cli(self):
        """Synthetic saved observations only; exercise the real specialist providers."""
        import hashlib
        import random
        import string
        from olnm import _STDLIB_TOOLS

        providers = {
            "blueprobe": "1a855f50a1071e57a72fc363528b12be60c50172",
            "ssis": "e717545c4ed4cc7477e9a01e64028b37d26217b9",
            "talkcompress": "41bce2594d17a1212d4601557cd54d7e9fa08cc8",
        }
        checkouts = [ROOT / ".olnm-live" / name for name in providers]
        for checkout, revision in zip(checkouts, providers.values()):
            actual = cli_args.run_command(cli_args.Command(("git", "rev-parse", "HEAD")),
                                          cwd=checkout, timeout=30, check=True)
            self.assertEqual(actual.stdout.strip(), revision)
        pin = _STDLIB_TOOLS["makimono"]["commit"]
        origin = "https://github.com/myon-bioinformatics/MAKIMONO.git"
        source = f"git+{origin}@{pin}"
        with tempfile.TemporaryDirectory(prefix="olnm-media-") as directory:
            root = Path(directory)
            dial = root / "dial"
            dial.write_text("3\n")
            env = utf8_child_env(dict(os.environ, DIAL_FILE=str(dial),
                UV_CACHE_DIR=str(root / "uv-cache"), UV_TOOL_DIR=str(root / "uv-tools"),
                OLNM_HOME=str(root / "state"), PYTHONPATH=os.pathsep.join(map(str, checkouts))))
            for key in ("GH_TOKEN", "GITHUB_TOKEN", "UV_OFFLINE", "VIRTUAL_ENV"):
                env.pop(key, None)

            def call(*args, code=0):
                result = run_cli(ROOT / "olnm.py", "makimono", "source", *args,
                                 cwd=root, env=env, timeout=180)
                self.assertFalse(result.timed_out or result.output_limited, result.stderr)
                self.assertEqual(result.returncode, code, result.stdout + result.stderr)
                return result

            # Only installation may use the network. Provider observations are offline.
            self.assertIn("--allow-network", call("--help").stdout)
            dial.write_text("0\n")
            # Fail on a socket attempt in the actual Python provider subprocesses.
            guard = root / "sitecustomize.py"
            guard.write_text("import socket\ndef blocked(*a, **kw):\n"
                             "    raise AssertionError('saved media must remain offline')\n"
                             "socket.socket.connect = blocked\nsocket.create_connection = blocked\n",
                             encoding="utf-8")
            env["PYTHONPATH"] = os.pathsep.join([str(root), *map(str, checkouts)])

            def provider_python(script, stdin):
                result = cli_args.run_command(cli_args.Command((
                    "uv", "--offline", "tool", "run", "--from", source,
                    "python", "-c", script)), cwd=root, env=env, stdin=stdin, timeout=120)
                self.assertFalse(result.timed_out or result.output_limited, result.stderr)
                self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
                return result.stdout

            provenance = provider_python(
                "import importlib.metadata as m,json,sitecustomize; "
                "import socket; assert socket.create_connection is sitecustomize.blocked; "
                "print(m.distribution('makimono').read_text('direct_url.json'))", "")
            installed = json.loads(provenance)
            self.assertEqual(installed["url"], origin)
            self.assertEqual(installed["vcs_info"]["commit_id"], pin)

            def snapshot(url, html):
                return json.loads(provider_python(
                    "import json,sys; from makimonolib.source_access import make_snapshot; "
                    "url,html=json.load(sys.stdin); "
                    "print(json.dumps(make_snapshot(html,url,fetched_at='2026-12-12T18:00:00Z')))",
                    json.dumps([url, html])))

            def invoke(arguments, code=0):
                request = root / "saved post.json"
                request.write_text(json.dumps({"provider": "media", "operation": "read",
                    "arguments": arguments}, ensure_ascii=False), encoding="utf-8")
                before = request.read_bytes()
                result = call(request.name, code=code).json()
                self.assertEqual(request.read_bytes(), before)
                self.assertIs(result["ok"], code == 0)
                if code:
                    self.assertNotIn("result", result)
                    self.assertTrue(result["error"])
                    return result
                self.assertEqual(result["result"]["provider"], "media")
                self.assertEqual(result["result"]["operation"], "read")
                return result["result"]["data"]

            def verify_restoration(report):
                # Call TalkCompress and the existing CCCC cache, not a local codec.
                provider_python("""
import hashlib,json,sys,tempfile
import talkcompress
from makimonolib._cacherecycle import BinaryCache, IntegrityError
from pathlib import Path
report=json.load(sys.stdin)
transport=report.pop("transport")
raw=json.dumps(report,sort_keys=True,ensure_ascii=False,separators=(",",":"),allow_nan=False).encode("utf-8")
assert transport["raw_sha256"] == hashlib.sha256(raw).hexdigest()
assert transport["raw_bytes"] == len(raw)
packet=transport["packet"]
selected=packet.encode("utf-8") if packet is not None else raw
if packet is not None:
    assert talkcompress.unpack_json(selected) == raw
else:
    assert transport["report"]["status"] == "no_saving"
with tempfile.TemporaryDirectory() as directory:
    cache=BinaryCache(directory)
    key=report["request_sha256"]
    digest=hashlib.sha256(selected).hexdigest()
    cache[key]=selected
    restored=cache.restore_verified(key,sha256=digest,size=len(selected))
    assert (talkcompress.unpack_json(restored) if packet is not None else restored) == raw
    path=Path(directory)/(key+".ccz")
    path.write_bytes(path.read_bytes()[:-1])
    try:
        cache.restore_verified(key,sha256=digest,size=len(selected))
    except IntegrityError:
        pass
    else:
        raise AssertionError("corrupt evidence restored")
""", json.dumps(report, ensure_ascii=False))

            urls = [
                ("x", "https://x.com/example/status/1234567890123456789?s=20", "1234567890123456789"),
                ("instagram", "https://www.instagram.com/p/AbCd_123-xy/", "AbCd_123-xy"),
                ("youtube", "https://www.youtube.com/shorts/AbCdEfGh_12", "AbCdEfGh_12"),
            ]
            for platform, url, post_id in urls:
                with self.subTest(platform=platform):
                    html = ('<article><p>100 mm、10 mmではない。</p>'
                            '<img src="image.jpg" alt="提供された説明">'
                            '<p hidden>観測対象外</p><video src="clip.mp4">'
                            '<track kind="captions" src="clip.vtt"></video></article>')
                    saved = snapshot(url, html)
                    args = {"url": url, "snapshot": saved, "pack": True,
                            "items": [{"kind": "post_text", "text": "100 mm、10 mmではない。",
                                       "ref": "saved-caption"}]}
                    if platform == "youtube":
                        channel = [0.0] * 10 + [0.5] * 10 + [0.0] * 10
                        args["wave"] = {"samples": [channel, [-v for v in channel]], "sample_rate": 10}
                        args["items"] += [{"kind": "image_text", "text": "無音中の注釈",
                                           "start_s": 0, "end_s": 1, "ref": "frame-0"}]
                    report = invoke(args)
                    self.assertEqual(report["schema"], "media-reading/1")
                    self.assertEqual(report["source"]["url"], url)
                    self.assertEqual(report["source"]["platform"], platform)
                    self.assertEqual(report["source"]["post_id"], post_id)
                    digest = hashlib.sha256(html.encode()).hexdigest()
                    self.assertEqual(report["html_observation"]["source_sha256"], digest)
                    self.assertEqual(report["html_observation"]["snapshot"]["fetched_at"], saved["fetched_at"])
                    record = next(row for row in report["records"] if row["kind"] == "post_text")
                    self.assertEqual(record["text"], "100 mm、10 mmではない。")
                    self.assertEqual(len(record["references"]), 2)
                    self.assertEqual(record["references"][0]["ref"], "saved-caption")
                    self.assertEqual(record["references"][1]["snapshot_sha256"], digest)
                    self.assertIn("node", record["references"][1])
                    self.assertIn("scope", record["references"][1])
                    self.assertNotIn("観測対象外", report["reading_text"])
                    self.assertEqual(report["coverage"]["image_alt"], "observed")
                    self.assertEqual(report["coverage"]["transcript"], "not_observed")
                    self.assertEqual(report["coverage"]["visual_observation"], "not_observed")
                    self.assertIs(report["model_inference_performed"], False)
                    if platform == "youtube":
                        audio = report["audio"]
                        self.assertEqual(audio["sounding"], [
                            {"start": 10, "end": 20, "start_s": 1.0, "end_s": 2.0}])
                        self.assertEqual(audio["selected_frames"], 10)
                        self.assertIs(audio["selection_only"], True)
                        self.assertIn("無音中の注釈", report["reading_text"])
                        image = next(row for row in report["records"] if row["kind"] == "image_text")
                        self.assertEqual(image["references"][0]["ref"], "frame-0")
                        self.assertEqual(image["references"][0]["start_s"], 0)
                    else:
                        self.assertEqual(report["coverage"]["image_text"], "not_observed")
                    verify_restoration(report)
                    missing = invoke({"url": url})
                    self.assertEqual(missing["status"], "not_observed")
                    self.assertEqual(missing["records"], [])
                    self.assertEqual(set(missing["coverage"].values()), {"not_observed"})
                    wrong = dict(saved, html="<article>改変</article>")
                    invoke({"url": url, "snapshot": wrong}, code=2)
                    unselected = invoke({"url": url, "snapshot": saved, "selector": "#missing"})
                    self.assertEqual(unselected["status"], "not_observed")
                    self.assertEqual(unselected["records"], [])

            # Force both actual transport branches, following MAKIMONO's reviewed
            # lexical repetition fixture (> DEFLATE window) rather than assuming savings.
            url = urls[-1][1]
            small = invoke({"url": url, "items": [{"kind": "post_text", "text": "10 mg ではない。"}],
                            "pack": True})
            self.assertIsNone(small["transport"]["packet"])
            verify_restoration(small)
            rng = random.Random(42)
            alphabet = string.ascii_letters + string.digits
            shared = "共通🙂~0;" + "".join(rng.choices(alphabet, k=8000))
            fillers = ["".join(rng.choices(alphabet, k=35000)) for _ in range(3)]
            items = [{"kind": kind, "text": value} for kind, value in zip(
                ("post_text", "transcript", "image_text", "visual_observation",
                 "audio_observation", "metadata", "transcript"),
                (shared, fillers[0], shared, fillers[1], shared, fillers[2], shared))]
            packed = invoke({"url": url, "items": items, "max_chars": 30, "pack": True})
            self.assertEqual(packed["transport"]["report"]["status"], "verified_packet")
            self.assertIsNotNone(packed["transport"]["packet"])
            verify_restoration(packed)
            invoke({"url": url, "wave": {"samples": [[0.0], []], "sample_rate": 10}}, code=2)


if __name__ == "__main__":
    unittest.main()
