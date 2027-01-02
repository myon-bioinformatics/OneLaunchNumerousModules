"""🚢 Fleet contracts through the parent's shared checks (vendor/fleet_check.py): its locked bytes, and scripts."""
import unittest
from pathlib import Path

from tests.cli_support import fleet_check as fleet

ROOT = Path(__file__).resolve().parents[1]
ACCEPTED = {
    "vendor/fleet_check.py",
    "AGENTS.md",  # 📜 the parent's canonical template
    "vendor/cli_args.py",
    "vendor/cli_args-LICENSE",
}  # 🔁 locked destinations; they follow main


class VendorLock(unittest.TestCase):
    def test_fleet_check_is_the_accepted_parent_commit(self):
        fleet.check_lock(ROOT, sources={
            "vendor/fleet_check.py": (fleet.PARENT, "tools/fleet_check.py"),
            "AGENTS.md": (fleet.PARENT, "templates/agents/OneLaunchNumerousModules.md"),
            "vendor/cli_args.py": ("myon-bioinformatics/cli_args", "cli_args.py"),
            "vendor/cli_args-LICENSE": ("myon-bioinformatics/cli_args", "LICENSE"),
        })

    def test_every_vendor_locked_destination_is_text_pinned(self):
        # 🪟 A Windows checkout must not CRLF-rewrite a digest-pinned vendor
        # copy: every vendor.lock.json destination is covered by a `-text`
        # rule in .gitattributes, AGENTS.md outside vendor/ included.
        import fnmatch, json
        rules = [line.split() for line in (ROOT / ".gitattributes").read_text(encoding="utf-8").splitlines()
                 if line.strip() and not line.startswith("#")]
        patterns = [pattern for pattern, *attrs in rules if "-text" in attrs]
        destinations = [entry["destination"] for entry in
                        json.loads((ROOT / "vendor.lock.json").read_text(encoding="utf-8"))["files"]]
        uncovered = [path for path in destinations
                     if not any(fnmatch.fnmatch(path, pattern)
                                or fnmatch.fnmatch(path, pattern.removesuffix("/**") + "/*")
                                for pattern in patterns)]
        self.assertEqual(uncovered, [])


# 🧰 Scripts: 📝 each one describes itself and ⌨️ one that reads sys.argv declares its arguments (argparse /
# cli_args). Read with ast, never run; the portfolio's script catalog reads the same facts.

class ScriptsDescribeThemselves(unittest.TestCase):
    def test_every_script_has_a_description_and_declared_arguments(self):
        fleet.check_scripts(ROOT)

    def test_pull_request_ci_stays_quick(self):
        # ⏱ push limited to branches, superseded PR runs cancelled, every job timed (fleet_check.check_ci)
        fleet.check_ci(fleet.repo_root(__file__))

    def test_root_scripts_import_only_the_standard_library(self):
        fleet.check_imports(fleet.repo_root(__file__), "*.py")

    def test_no_top_level_vendor_package_imports(self):
        # Provider checkouts are prepared beside the tests in CI; their source
        # belongs to each provider and may still be arriving during this scan.
        assert fleet.check_no_vendor_package_imports(ROOT, skip=(".olnm-live",)) == []


class SharedJUnitHandoffTests(unittest.TestCase):
    def test_parity_has_only_the_automatic_ci_entry(self):
        parity = fleet.workflow_job(ROOT, "python-result-parity")
        self.assertIn("github.event_name == 'pull_request' || github.event_name == 'push'", parity)
        self.assertIn('candidate-versions: "3.12"', parity)
        self.assertIn("compare-python-results@main", parity)

    def test_native_junit_is_the_single_product_execution_and_failure_handoff(self):
        job = fleet.workflow_job(ROOT, "test")
        self.assertNotIn("python -m unittest discover", job)
        self.assertNotIn("steps.stdlib.outcome", job)
        pytest = "uv run --no-project --python 3.15 --with pytest==9.1.1 python -m pytest -q "
        # The long files run beside the rest: each test file is named by exactly one of the two steps.
        long_files = ["tests/test_input_assistance.py", "tests/test_docs.py"]
        self.assertEqual(job.count(pytest + "tests --junitxml=reports/junit.xml "
                                   + " ".join("--ignore=" + name for name in long_files) + "\n"), 1)
        self.assertEqual(job.count(pytest + " ".join(long_files) + " --junitxml=reports/junit-long.xml\n"), 1)
        self.assertEqual(job.count(pytest), 5)  # two ordinary lanes, smoke, independent audit, digest
        self.assertEqual(job.count("--ignore="), len(long_files))
        for name in long_files:
            self.assertTrue((ROOT / name).is_file(), name)
        self.assertNotIn("continue-on-error: true", job)
        # Shell tests need zsh, but Node and uv setup are independent of apt.
        install = job.index("id: install-zsh")
        ready = job.index("- wait: install-zsh")
        self.assertEqual(job.count("- wait: install-zsh"), 1)
        self.assertIn("background: true", job[install:ready].split("      - uses:", 1)[0])
        for setup in ("actions/setup-node@", "astral-sh/setup-uv@"):
            self.assertIn(setup, job[install:ready])
        long_producer = job.index("id: shell-tests-long\n")
        producer = job.index("id: shell-tests\n")
        self.assertLess(ready, long_producer)
        self.assertLess(long_producer, producer)
        # The uv lifecycle tests (tests/test_docs.py) are in the long step.
        self.assertIn("background: true", job[long_producer:producer])
        self.assertIn("OLNM_TEST_UV: '1'", job[long_producer:producer])
        joined = job.index("- wait: shell-tests\n")
        long_joined = job.index("- wait: shell-tests-long\n")
        consumer = job.index("name: Audit OLNM workflow fleet after ordinary JUnit")
        first_checkout = job.index("      - name: Checkout verified NagoyAction for OLNM delegation")
        self.assertIn("background: true", job[producer:first_checkout])
        self.assertLess(producer, first_checkout)
        self.assertLess(first_checkout, joined)
        self.assertNotIn("      - parallel:", job[first_checkout:joined])
        self.assertLess(producer, joined)
        self.assertLess(joined, consumer)
        # The long files join first, so a failure there still leaves the other report written.
        self.assertLess(producer, long_joined)
        self.assertLess(long_joined, joined)
        self.assertEqual(job.count("- wait: shell-tests\n"), 1)
        self.assertEqual(job.count("- wait: shell-tests-long\n"), 1)
        upload = job.split("name: Preserve raw JUnit (including failed tests)", 1)[1]
        self.assertIn("if: ${{ !cancelled() }}", upload)
        self.assertIn("name: junit-py3.x", upload)
        self.assertIn("path: reports/", upload)
        self.assertIn("if-no-files-found: error", upload)
        self.assertIn("retention-days: 14", upload)
        collector = fleet.workflow_job(ROOT, "failure-identity")
        for expected in ("needs: [test, actionlint, python-result-parity, heartbeat]",
                         "if: ${{ !cancelled() && (github.event.schedule != '37 0-20,22-23 * * *' || contains(needs.*.result, 'failure')) }}",
                         "producer-failed: ${{ contains(needs.*.result, 'failure') }}",
                         "commit-sha: ${{ github.sha }}", "junit-py3.x/junit.xml", "junit-py3.x/junit-long.xml",
                         "reusable-junit-identity.yml@main", "contents: read", "actions: read"):
            self.assertIn(expected, collector)
        self.assertNotIn(": write", collector)

    def _assert_sentinel_gate(self, job):
        # 🐺 Err-o-RoadRunner watches the one long-file run; 🎭 NagoyAction gates the declared propositions on its observation.
        # The wiring itself (fetch → exact command → gate) is the parent's fleet_check.sentinel_gate; here: this lane's values.
        deps = ".olnm-live/sentinel"
        suite = ("uv run --no-project --python 3.15 --with pytest==9.1.1 python -m pytest -q "
                 "tests/test_input_assistance.py tests/test_docs.py --junitxml=reports/junit-long.xml")
        # Not junit-py* and not under reports/ (the action's default build/sentinel): the collector's expected reports stay exact.
        wired = fleet.sentinel_gate(job, suite, timeout=300, silence=120, deps=deps, junit="reports/junit-long.xml",
                                    lane="py3.x-long", runner="uv run --no-project --python 3.15 python -S")
        for expected in ("        id: shell-tests-long", "        background: true", "          OLNM_TEST_UV: '1'"):
            self.assertIn(expected, wired["run"].splitlines())
        steps = job.split("\n      - ")
        run = steps.index(wired["run"])
        joined = next(i for i, step in enumerate(steps) if step.split("\n", 1)[0] == "wait: shell-tests-long")
        self.assertLess(run, joined)  # the observation is complete before it is judged
        self.assertEqual(steps[joined + 1], wired["gate"])
        # 🧩 The parent's shared action fetches the five providers from main, runs role-report and keeps the observation
        # (its contents are pinned by the parent's tests); here: once, unconditional, before the run.
        shared = "        uses: myon-bioinformatics/myon-bioinformatics/.github/actions/sentinel@main"
        self.assertEqual([step for step in steps[:run] if shared in step], [wired["fetch"]])
        self.assertNotIn("if:", wired["fetch"])
        self.assertNotIn("continue-on-error", wired["fetch"])
        self.assertEqual(job.count(shared), 2)
        self.assertNotIn(f"path: {deps}/", job)  # no provider is fetched beside the shared action

    def test_long_files_run_under_the_sentinel_and_its_propositions_gate_the_job(self):
        job = fleet.workflow_job(ROOT, "test")
        self._assert_sentinel_gate(job)
        self.assertIn("build/", (ROOT / ".gitignore").read_text(encoding="utf-8").splitlines())
        self.assertIn('artifact-pattern: "junit-py*"', fleet.workflow_job(ROOT, "failure-identity"))
        gate_if = ("      - name: Gate and preserve the long test observation\n"
                   "        if: ${{ !cancelled() && hashFiles('build/sentinel/sentinel-facts.json') != '' }}")
        fetch = "          stage: fetch\n          path: .olnm-live/sentinel\n"
        for old, new in (
                (' --require "not_hung=hung == false"', ""),
                ("run --timeout 300 --summary", "run --timeout 300 --summary --exit-mode signal"),
                (gate_if, gate_if + "\n        continue-on-error: true"),
                (gate_if, gate_if.replace("!cancelled() && ", "")),
                ("          path: .olnm-live/sentinel\n          scope:", "          path: .olnm-live/sentinel\n          observation: build/other\n          scope:"),
                ("artifact: sentinel-py3.x-long", "artifact: junit-py3.x-sentinel"),
                ("/py3.x-long\n", "\n"),
                (fetch, "          stage: fetch\n          path: .olnm-live/other\n"),
                ("      - name: Fetch the sentinel and its gate providers\n", "      - name: Fetch the sentinel and its gate providers\n        if: runner.os == 'Linux'\n"),
                (fetch, fetch.replace("stage: fetch", "stage: gate")),
                ("--junitxml=reports/junit-long.xml\n", "--junitxml=reports/junit-long.xml || true\n"),
                ("      - wait: shell-tests-long\n      # 🎭", "      # 🎭"),
                ("actions/sentinel@main\n        with:\n          stage: gate", "actions/sentinel@v1\n        with:\n          stage: gate"),
                ("actions/sentinel@main\n        with:\n          stage: fetch", "actions/sentinel@v1\n        with:\n          stage: fetch")):
            with self.subTest(broken=new or old):
                mutated = job.replace(old, new)
                self.assertNotEqual(job, mutated)
                with self.assertRaises((AssertionError, StopIteration)):
                    self._assert_sentinel_gate(mutated)

    def test_own_heartbeat_files_on_schedule_and_travels_with_the_handoff(self):
        job = fleet.workflow_job(ROOT, "heartbeat")
        self.assertIn("if: github.event.schedule == '37 21 * * *' || github.event_name == 'pull_request'", job)
        self.assertRegex(job, r"reusable-repo-heartbeat\.yml@main\n")
        self.assertIn("write: ${{ github.event_name == 'schedule' }}", job)
        permissions = job.split("    permissions:\n", 1)[1].split("    uses:", 1)[0].split()
        self.assertEqual(permissions, ["contents:", "read", "actions:", "read", "issues:", "write",
                                       "pull-requests:", "read"])
        collector = fleet.workflow_job(ROOT, "failure-identity")
        self.assertIn("transport-artifacts: ${{ needs.heartbeat.result != 'skipped' && "
                      "'[\"repo-heartbeat/repo-heartbeat.json\"]' || '[]' }}", collector)

    def test_live_smoke_uses_real_test_report_and_shared_rfp(self):
        job = fleet.workflow_job(ROOT, "test")
        pytest = "uv run --no-project --python 3.15 --with pytest==9.1.1 python -m pytest -q "
        smoke_command = pytest + "tests/onto_live.py::TestLiveOnto --junitxml=reports/onto-smoke.xml"
        all_audit = "tests/onto_live.py --deselect=tests/onto_live.py::TestLiveOnto"
        digest = ("tests/onto_live.py::TestLiveWorkflowFleet::"
                  "test_real_erroroadrunner_retry_via_olnm_with_warm_tool_cache")
        independent_command = (pytest + all_audit + " --deselect=" + digest
                               + " --junitxml=reports/onto-independent.xml")
        audit_command = (pytest + "${{ github.event_name != 'push' && '" + digest
                         + "' || '" + all_audit + "' }} --junitxml=reports/onto-live.xml")
        self.assertEqual(job.count(smoke_command), 1)
        self.assertEqual(job.count(audit_command), 1)
        self.assertEqual(job.count(independent_command), 1)
        self.assertEqual(job.count("id: fleet-audit-independent"), 1)
        smoke = job.index("id: onto-smoke")
        checkout = job.index("name: Checkout verified NagoyAction")
        join_shell = job.index("- wait: shell-tests\n")
        audit = job.index(audit_command)
        independent = job.index("id: fleet-audit-independent")
        join_all = job.index("- wait-all:\n")
        upload = job.index("name: Preserve raw JUnit (including failed tests)")
        self.assertLess(job.index("- wait: install-zsh"), smoke)
        self.assertLess(smoke, checkout)
        self.assertIn("background: true", job[smoke:checkout])
        self.assertNotIn("if:", job[smoke:checkout])
        self.assertLess(checkout, independent)
        self.assertLess(job.index("npm ci --prefix .olnm-live/xprobe/tests/js"), independent)
        self.assertLess(independent, job.index("- wait: shell-tests-long\n"))
        self.assertLess(independent, join_shell)
        independent_step = job[independent:job.index("- wait: shell-tests-long\n")]
        self.assertIn("background: true", independent_step)
        self.assertIn("if: github.event_name != 'push'", independent_step)
        self.assertIn("OLNM_FLEET_AUDIT: '1'", independent_step)
        self.assertLess(join_shell, audit)
        self.assertLess(audit, join_all)
        self.assertLess(join_all, upload)
        self.assertEqual(job.count("- wait-all:\n"), 1)
        self.assertNotIn("check_pipe()", job)
        self.assertNotIn("python -c ", job)
        self.assertNotIn("sudo apt-get", job)
        self.assertIn("myon-bioinformatics/CaChereCyCle", job)
        self.assertRegex(job, r"ref: main\n\s+path: \.nano-apt")
        self.assertIn('python-version: "3.15"', job)
        self.assertNotIn("matrix.python", job)
        self.assertIn("runs-on: ubuntu-24.04", job)
        self.assertIn("sudo python3 -S .nano-apt/ci/nano_apt.py --list ci/apt-shells.txt --install --strict", job)
        self.assertTrue((ROOT / "ci/apt-shells.txt").is_file())
        collector = fleet.workflow_job(ROOT, "failure-identity")
        self.assertIn("junit-py3.x/onto-live.xml", collector)
        self.assertIn("junit-py3.x/onto-smoke.xml", collector)
        base_reports = '["junit-py3.x/junit.xml","junit-py3.x/junit-long.xml","junit-py3.x/onto-live.xml","junit-py3.x/onto-smoke.xml"]'
        full_reports = '["junit-py3.x/junit.xml","junit-py3.x/junit-long.xml","junit-py3.x/onto-live.xml","junit-py3.x/onto-smoke.xml","junit-py3.x/onto-independent.xml"]'
        self.assertIn("expected-reports: ${{ github.event_name != 'push' && '"
                      + full_reports + "' || '" + base_reports + "' }}", collector)
        self.assertIn("OLNM_FLEET_AUDIT:", job)
        self.assertIn("npm ci --prefix .olnm-live/xprobe/tests/js --no-audit --no-fund", job)
        self.assertNotIn("workflow_dispatch:", job)
        lint = fleet.workflow_job(ROOT, "actionlint")
        self.assertIn("reusable-actionlint.yml@main", lint)
        self.assertIn("enforce-rfp: true", lint)
        self.assertTrue((ROOT / "tests/onto_live.py").is_file())


def test_artwork_provenance_has_one_document():
    readme = (ROOT / "README.md").read_text(encoding="utf-8")
    assert not (ROOT / 'assets/brand/README.md').exists()
    for text in (
        '1536×1024 px',
        '(18, 14, 376, 346)',
        '(433, 188, 567, 315)',
        '(0, 408, 1536, 1024)',
        'quality=95, subsampling=0',
        '(RGB 246, 250, 253)',
        '[提供画像（原本）](assets/brand/repository-overview.jpg)',
        'guide_brand',
    ):
        assert text in readme
