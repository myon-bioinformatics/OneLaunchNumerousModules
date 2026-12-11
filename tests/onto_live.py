"""Live pinned provider smoke and read-only workflow fleet tests, explicitly invoked by CI."""
import hashlib
import json
import os
import re
import sys
from pathlib import Path
import tempfile
import unittest

from tests.test_delegation import ROOT, run_cli
from tests.cli_support import cli_args, utf8_child_env


def _workflow_blob(ghi, cache, receipts, repo, commit, path, entry):
    """Consumer handoff: current public listing -> exact GHI bytes -> CCCC.

    The receipts live only for one complete public inventory audit. Reuse
    immutable content, not a repository's RFP result or authorization.
    """
    blob, size = entry.get("sha"), entry.get("size")
    if (entry.get("type") != "file" or entry.get("path") != path
            or not isinstance(blob, str) or re.fullmatch(r"[0-9a-f]{40}", blob) is None
            or type(size) is not int or not 0 <= size <= 1_000_000):
        raise ValueError("invalid workflow blob declaration")
    hit = blob in receipts
    if hit:
        digest, observed_size = receipts[blob]
        if observed_size != size:
            raise ValueError("workflow blob size differs from prior observation")
        data = cache.restore_verified(digest, sha256=digest, size=size)
    else:
        source = ghi.remote_file(repo, path, commit)
        if (source.get("commit") != commit or source.get("repository") != repo
                or source.get("path") != path or source.get("binary") is not False
                or source.get("blob_sha") != blob or source.get("size") != size
                or not isinstance(source.get("text"), str)):
            raise ValueError("workflow source differs from current declaration")
        data = source["text"].encode("utf-8")
        digest = source.get("sha256")
        if digest != hashlib.sha256(data).hexdigest():
            raise ValueError("workflow source SHA-256 differs")
    if len(data) != size or ghi.git_blob_sha(data) != blob or b"\0" in data:
        raise ValueError("workflow blob identity differs")
    data.decode("utf-8")  # reject undecodable bytes even on a cache hit
    if not hit:
        cache[digest] = data
        if cache.restore_verified(digest, sha256=digest, size=size) != data:
            raise ValueError("workflow cache roundtrip differs")
        receipts[blob] = (digest, size)
    return data, hit


class TestLiveOnto(unittest.TestCase):
    def call_onto(self, *args, env=None, stdin=None, code=0):
        env = dict(os.environ if env is None else env)
        for key in ("GH_TOKEN", "GITHUB_TOKEN"):
            env.pop(key, None)
        result = run_cli(ROOT / "olnm.py", "onto", *args, cwd=ROOT,
                         env=env, stdin=stdin, timeout=180)
        self.assertFalse(result.timed_out, result.stderr)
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
            request = json.dumps({"universe": universe, "candidate_sets": sets})
            trace = "".join(json.dumps({"event": "tools/call", "outcome": outcome}) + "\n"
                            for outcome in ("success", "error", "unknown"))
            trace_request = json.dumps({"schema": "lab-execution/1", "operation": "trace_summary",
                                        "input": {"jsonl": trace}})
            for mode in (3, 0):
                with self.subTest(dial=mode):
                    dial.write_text(str(mode) + "\n", encoding="utf-8")
                    cover = call("pythdragoras", "set-cover", stdin=request).json()
                    self.assertEqual((cover["cover"], cover["method"], cover["complete"]),
                                     (["A", "B"], "exact", True))
                    self.assertEqual(cover["uncovered"], [])
                    facts = {"covered": sorted({x for name in cover["cover"] for x in sets[name]})}
                    conditions = {"coverage": {"col": "covered", "op": "covers_nonempty", "value": universe},
                                  "empty": {"col": "covered", "op": "covers_nonempty", "value": []},
                                  "unobserved": {"col": "actual_ci", "op": "==", "value": True}}
                    verdicts = call("pythdragoras", "conditions",
                                    stdin=json.dumps({"facts": facts, "conditions": conditions})).json()
                    self.assertEqual(verdicts, {"coverage": True, "empty": False, "unobserved": None})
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
            print("OLNM_PROVIDER_EVIDENCE " + json.dumps({
                "providers": ["PythDRagoras", "MAKIMONO", "CaChereCyCle"],
                "cold_online": True, "warm_offline": True, "cover_candidates": 3,
                "cover_selected": 2, "actual_ci_verdict": None,
                "verified_cache_roundtrip": True, "cache_wrong_digest_rejected": True,
            }, sort_keys=True), flush=True)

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
        self.cccc = cli_args.load_vendored("olnm_live_fleet_cccc", self.nagoya.parent / "vendor/cacherecycle.py")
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
                             "--xprobe-source", self.xprobe)
        report = result.json()
        self.assertEqual(report["schema"], "nagoyaction-rfp-workflow/1")
        self.assertEqual(result.returncode, 0 if report["ok"] else 1, result.stderr)
        self.assertEqual(report["ok"], not report["findings"])
        return report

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

    def test_identical_workflow_blob_reuse_keeps_verification_and_rejects_corruption(self):
        from unittest.mock import patch

        data = "name: CI\n# 日本語\n".encode("utf-8")
        blob = self.ghi.git_blob_sha(data)
        digest = hashlib.sha256(data).hexdigest()
        path = ".github/workflows/ci.yml"
        entry = {"path": path, "sha": blob, "size": len(data), "type": "file"}
        receipt = {"repository": "myon-bioinformatics/first", "commit": "a" * 40,
                   "path": path, "size": len(data), "blob_sha": blob,
                   "sha256": digest, "binary": False, "text": data.decode("utf-8")}
        cache = self.cccc.BinaryCache(self.root / "blobs", max_bytes=1_000_000)
        receipts = {}
        with patch.object(self.ghi, "remote_file", return_value=receipt) as fetch:
            self.assertEqual(_workflow_blob(self.ghi, cache, receipts, receipt["repository"],
                                           "a" * 40, path, entry), (data, False))
            self.assertEqual(_workflow_blob(self.ghi, cache, receipts, "myon-bioinformatics/second",
                                           "b" * 40, path, entry), (data, True))
            self.assertEqual(fetch.call_count, 1)
            with self.assertRaisesRegex(ValueError, "size"):
                _workflow_blob(self.ghi, cache, receipts, "myon-bioinformatics/second",
                               "b" * 40, path, {**entry, "size": len(data) + 1})
            with self.assertRaisesRegex(ValueError, "declaration"):
                _workflow_blob(self.ghi, cache, receipts, "myon-bioinformatics/second",
                               "b" * 40, path, {**entry, "type": "symlink"})
            (cache.directory / (digest + ".ccz")).write_bytes(b"corrupt")
            with self.assertRaises(self.cccc.IntegrityError):
                _workflow_blob(self.ghi, cache, receipts, "myon-bioinformatics/second",
                               "b" * 40, path, entry)
            self.assertEqual(fetch.call_count, 1)

    def test_all_public_workflow_definitions_through_existing_oneliner(self):
        """One inventory, exact blobs, one RFP inspection per public checkout."""
        owner = "myon-bioinformatics"
        inventory = self.ghi.list_owner_repositories(owner, include_forks=True, transport="urllib")
        self.assertTrue(inventory["complete"] and inventory["repositories"])
        failures = []
        # Only bytes with a fresh matching public blob listing can be reused.
        # The temp scope disappears after this test. Every repository still
        # receives its own RFP inspection with all filenames present.
        cache = self.cccc.BinaryCache(self.root / "workflow-blobs", max_bytes=1_000_000)
        receipts = {}
        report_path = ROOT / "reports/workflow-fleet.jsonl"
        report_path.parent.mkdir(exist_ok=True)
        with report_path.open("x", encoding="utf-8") as evidence:
            for row in inventory["repositories"]:
                repo = row["full_name"]
                record = {"repository": repo, "repository_id": row["repository_id"],
                          "status": "unverified", "workflows": [],
                          "blob_fetches": 0, "blob_reuses": 0}
                try:
                    self.assertEqual(repo.split("/")[0], owner)
                    self.assertFalse(row["archived"])
                    commit = self.ghi.resolve_ref(repo, row["default_branch"], transport="urllib")["sha"]
                    self.assertRegex(commit, r"^[0-9a-f]{40}$")
                    record["commit"] = commit
                    entries = self.ghi.request("GET", f"repos/{repo}/contents/.github/workflows?ref={commit}",
                                               transport="urllib")
                    # The Contents API is bounded at 1000 entries. Do not claim coverage on truncation.
                    self.assertTrue(isinstance(entries, list) and 0 < len(entries) < 1000)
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
                        data, reused = _workflow_blob(self.ghi, cache, receipts, repo, commit, path, entry)
                        (directory / name).write_bytes(data)
                        record["blob_reuses" if reused else "blob_fetches"] += 1
                        record["workflows"].append({"path": path, "blob_sha": entry["sha"],
                                                    "bytes_reused": reused})
                    self.assertTrue(names)
                    result = self.inspect(target, "run", "ghlint")
                    record["rfp"] = result
                    self.assertEqual(result["checked"], len(names))
                    self.assertEqual(record["blob_fetches"] + record["blob_reuses"], len(names))
                    self.assertFalse(any(f["code"] == "unverified" for f in result["findings"]))
                    record["status"] = "inspected"
                    # Existing policy findings are evidence, not a failure of the OLNM transport.
                    # Compare one real TOML without running another repository's build.
                    if repo == owner + "/myon-bioinformatics.github.io":
                        path = "pipelines/pages-browser-modules.toml"
                        source = self.ghi.remote_file(repo, path, commit)
                        definition = target / path
                        definition.parent.mkdir(exist_ok=True)
                        definition.write_bytes(source["text"].encode("utf-8"))
                        args = ("show", definition, "--json")
                        direct = self.invoke(self.nagoya, *args)
                        delegated = self.invoke(ROOT / "olnm.py", "nagoyaction", *args)
                        self.assertEqual((direct.returncode, delegated.returncode), (0, 0), delegated.stderr)
                        self.assertEqual(direct.json(), delegated.json())
                        record["pipeline"] = {"path": path, "blob_sha": source["blob_sha"],
                                              "show_equal": True, "executed": False}
                except Exception as error:
                    record["status"] = "unverified"
                    record["error_type"] = type(error).__name__
                    record["error_code"] = getattr(error, "code", None)
                    failures.append(f"{repo}: {type(error).__name__}: {error}")
                evidence.write(json.dumps(record, ensure_ascii=False) + "\n")
                evidence.flush()
        self.assertFalse(failures, "\n".join(failures))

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

    def test_real_erroroadrunner_retry_via_olnm_with_warm_tool_cache(self):
        """Real pinned diagnostic tool + real NagoyAction, no fake argv provider."""
        env = dict(self.env, UV_CACHE_DIR=str(self.root / "uv-cache"),
                   UV_TOOL_DIR=str(self.root / "uv-tools"))
        env.pop("UV_OFFLINE", None)
        # Install the exact pinned diagnostic CLI through OLNM's normal route,
        # then use the same isolated cache without another network resolution.
        dial = Path(env["DIAL_FILE"])
        dial.write_text("3\n")
        def call(*args, code=0):
            result = run_cli(ROOT / "olnm.py", *args, cwd=self.root, env=env,
                             python_options=("-S", "-B"), timeout=180)
            self.assertFalse(result.timed_out or result.output_limited, result.stderr)
            self.assertEqual(result.returncode, code, result.stdout + result.stderr)
            return result
        self.assertIn("squad", call("erroroadrunner", "--help").stdout)
        dial.write_text("0\n")
        self.assertIn("squad", call("erroroadrunner", "--help").stdout)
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


if __name__ == "__main__":
    unittest.main()
