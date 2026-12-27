"""🤝 Commands olnm hands to another tool, observed through fake executables at real process boundaries.

- 🏠 The local forge and workflow lint live in NagoyAction: olnm hands `hub`, `actionlint` (and a dial move with a forge) to `nagoyaction`.
- mise adapter contracts; a fake executable observes real process boundaries.
- Default stdlib commands delegate to pinned uv tools without registration.
- Default yourself command works from a standalone copy, without installation.
"""
import contextlib
import hashlib
import importlib
import io
import json
import os
from pathlib import Path
import re
import shutil
import subprocess
import sys
import tempfile
import unittest
from unittest import mock

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))


from tests.cli_support import cli_args, fleet_check, scratch_olnm, utf8_child_env

Command = cli_args.Command
run_cli = cli_args.run_cli
run_command = cli_args.run_command
run_node = cli_args.run_node


# ─── 🏠 NagoyAction: hub · actionlint · dial with a forge ───

FAKE_NAGOYACTION = "#!{py}\nimport json,sys\nfrom pathlib import Path\nPath({log!r}).write_text(json.dumps(sys.argv[1:]))\nsys.exit(7)\n"


class ForgeDelegationTest(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        self.log = self.root / "arguments.json"
        self.bin = self.root / "bin"
        self.bin.mkdir()
        fake = self.bin / "nagoyaction"
        fake.write_text(FAKE_NAGOYACTION.format(py=sys.executable, log=str(self.log)))
        fake.chmod(0o755)
        self.home = self.root / "state"
        self.env = dict(os.environ, PATH=str(self.bin) + os.pathsep + os.environ["PATH"],
                        OLNM_HOME=str(self.home), DIAL_FILE=str(self.home / "dial"))
        self.env.pop("NAGOYACTION", None)

    def olnm(self, *args, **env):
        return run_cli(ROOT / "olnm.py", *args, env=utf8_child_env(dict(self.env, **env)))

    def forwarded(self):
        return json.loads(self.log.read_text())

    def with_forge(self, port=3123):
        (self.home / "forge").mkdir(parents=True)
        (self.home / "forge" / "state.json").write_text(json.dumps({"port": port}))

    def test_hub_forwards_exact_arguments_and_exit_code(self):
        result = self.olnm("hub", "issue", "new", "title with spaces", "--body", "line one")
        self.assertEqual(result.returncode, 7, result.stderr)
        self.assertEqual(self.forwarded(), ["hub", "issue", "new", "title with spaces", "--body", "line one"])
        self.assertEqual(self.olnm("hub", "--help").returncode, 7)
        self.assertEqual(self.forwarded(), ["hub", "--help"])

    def test_dial_with_a_forge_is_moved_by_nagoyaction(self):
        self.with_forge()
        result = self.olnm("dial", "mirror")
        self.assertEqual(result.returncode, 7, result.stderr)
        self.assertEqual(self.forwarded(), ["hub", "dial", "2"])
        self.assertFalse((self.home / "dial").exists())  # NagoyAction writes it after moving the origins

    def test_dial_without_a_forge_stays_in_olnm(self):
        result = self.olnm("dial", "local")
        self.assertEqual(result.stdout, "🎛️  → 🏠 local (1)  🌍 one-liners stubbed\n")
        self.assertEqual((self.home / "dial").read_text(), "1\n")
        self.assertFalse(self.log.exists())

    def test_nagoyaction_py_checkout_can_be_named(self):
        script = self.root / "nagoyaction.py"
        script.write_text(FAKE_NAGOYACTION.format(py=sys.executable, log=str(self.log)))
        result = self.olnm("hub", "status", NAGOYACTION=str(script), PATH="/usr/bin:/bin")
        self.assertEqual(result.returncode, 7, result.stderr)
        self.assertEqual(self.forwarded(), ["hub", "status"])

    def test_carried_nagoyaction_py_is_the_whole_tool(self):
        # 🎒 `hub bundle` carries nagoyaction.py itself (NagoyAction #58), so hub and actionlint go through as from a checkout.
        script = self.root / "carry" / "nagoyaction.py"
        script.parent.mkdir()
        script.write_text(FAKE_NAGOYACTION.format(py=sys.executable, log=str(self.log)))
        result = self.olnm("hub", "repo", "ls", NAGOYACTION=str(script), PATH="/usr/bin:/bin")
        self.assertEqual(result.returncode, 7, result.stderr)
        self.assertEqual(self.forwarded(), ["hub", "repo", "ls"])
        self.assertEqual(self.olnm("actionlint", NAGOYACTION=str(script), PATH="/usr/bin:/bin").returncode, 7)
        self.assertEqual(self.forwarded(), ["actionlint"])

    def test_actionlint_forwards_exact_arguments_and_exit_code(self):
        result = self.olnm("actionlint", "--strict", "--root", "dir with space")
        self.assertEqual(result.returncode, 7, result.stderr)
        self.assertEqual(self.forwarded(), ["actionlint", "--strict", "--root", "dir with space"])
        self.assertEqual(self.olnm("actionlint", "--help").returncode, 7)  # NagoyAction's own help
        self.assertEqual(self.forwarded(), ["actionlint", "--help"])
        script = f'eval "$(python3 {ROOT / "olnm.py"} init bash)"\nghlint --all --repeat 3; echo "rc=$?"'
        result = subprocess.run(["bash", "-c", script], env=self.env, text=True, capture_output=True)
        self.assertIn("rc=7", result.stdout, result.stderr)
        self.assertEqual(self.forwarded(), ["actionlint", "--all", "--repeat", "3"])

    def test_pipeline_commands_forward_without_a_second_parser_or_lock(self):
        args = ("run", "pipeline with spaces.toml", "--dry-run", "-v", "value=日本語 $literal")
        result = self.olnm("nagoyaction", *args)
        self.assertEqual(result.returncode, 7, result.stderr)
        self.assertEqual(self.forwarded(), list(args))
        self.assertEqual(self.olnm("nagoyaction", "--help").returncode, 7)
        self.assertEqual(self.forwarded(), ["--help"])
        command = f'eval "$(python3 {ROOT / "olnm.py"} init bash)"' + '\nolnm nagoyaction show "pipeline with spaces.toml" --json'
        result = subprocess.run(["bash", "-c", command], env=self.env, text=True, capture_output=True)
        self.assertEqual(result.returncode, 7, result.stderr)
        self.assertEqual(self.forwarded(), ["show", "pipeline with spaces.toml", "--json"])
        self.assertEqual(self.olnm("nagoyaction", "doctor", "missing.toml", PATH="/usr/bin:/bin").returncode, 127)

    def test_single_retry_ledger_arguments_are_forwarded_unchanged(self):
        for args in (
            ("run", "pipeline with spaces.toml", "--ledger", "CI 履歴.jsonl"),
            ("show", "pipeline with spaces.toml", "--retry-ledger", "CI 履歴.jsonl",
             "--diagnose-with", "olnm", "erroroadrunner", "--json"),
            ("run", "pipeline with spaces.toml", "--retry-ledger", "CI 履歴.jsonl",
             "--diagnose-with", sys.executable, str(self.root / "olnm.py"), "erroroadrunner"),
        ):
            with self.subTest(args=args):
                result = self.olnm("nagoyaction", *args)
                self.assertEqual(result.returncode, 7, result.stderr)
                self.assertEqual(self.forwarded(), list(args))

    def test_actionlint_without_nagoyaction(self):
        result = self.olnm("actionlint", PATH="/usr/bin:/bin")
        self.assertEqual(result.returncode, 127)
        self.assertIn("nagoyaction actionlint", result.stderr)
        self.assertIn("uv tool install", result.stderr)
        helped = self.olnm("actionlint", "--help", PATH="/usr/bin:/bin")
        self.assertEqual(helped.returncode, 0)
        self.assertIn("usage: olnm actionlint", helped.stdout)

    def test_missing_nagoyaction_explains_how_to_install(self):
        result = self.olnm("hub", "status", PATH="/usr/bin:/bin")
        self.assertEqual(result.returncode, 127)
        self.assertIn("nagoyaction hub", result.stderr)
        self.assertIn("uv tool install", result.stderr)
        self.with_forge()
        (self.home / "dial").write_text("3\n")
        result = self.olnm("dial", "offline", PATH="/usr/bin:/bin")
        self.assertEqual(result.returncode, 127)
        self.assertIn("dial unchanged", result.stderr)
        self.assertEqual((self.home / "dial").read_text(), "3\n")

    def test_shell_routes_gh_one_liners_to_the_forge_at_mirror_and_below(self):
        self.with_forge()
        (self.home / "dial").write_text("2\n")
        (self.bin / "xdg-open").write_text("#!/bin/sh\nexit 1\n")  # no browser here: hubopen prints the URL
        (self.bin / "xdg-open").chmod(0o755)
        script = f'eval "$(python3 {ROOT / "olnm.py"} init bash)"\nghisn crash bug; echo "rc=$?"; hubopen'
        result = subprocess.run(["bash", "-c", script], env=self.env, text=True, capture_output=True)
        self.assertIn("rc=7", result.stdout, result.stderr)
        self.assertEqual(self.forwarded(), ["hub", "issue", "new", "crash", "--label", "bug"])
        self.assertIn("http://localhost:3123/", result.stdout)
        (self.home / "dial").write_text("3\n")
        result = subprocess.run(["bash", "-c", f'eval "$(python3 {ROOT / "olnm.py"} init bash)"\n_olnm_hub && echo HUB || echo GH'],
                                env=self.env, text=True, capture_output=True)
        self.assertEqual(result.stdout.strip(), "GH")


# ─── 🧰 mise adapter ───

class TestMise(unittest.TestCase):
    def setUp(self):
        global olnm
        olnm = importlib.import_module('olnm')
        self.work, self.env = scratch_olnm(self, 'olnm mise ', PYTHONPATH=str(ROOT), OLNM_PY=str(ROOT/'olnm.py'))
        self.bin = self.work / 'bin'; self.bin.mkdir()
        self.fake = self.bin / 'mise'
        self.fake.write_text('#!' + sys.executable + '\n' + '''import json,os,sys
if os.environ.get("FAKE_MISE_STDERR"):
    print("mise diagnostic", file=sys.stderr)
print(json.dumps({"argv":sys.argv[1:], "cwd":os.getcwd(), "stdin":sys.stdin.read(),
                  "auto":os.environ.get("MISE_AUTO_INSTALL"),
                  "exec_auto":os.environ.get("MISE_EXEC_AUTO_INSTALL")}))
sys.exit(int(os.environ.get("FAKE_MISE_EXIT", "0")))
''')
        self.fake.chmod(0o755)
        self.env['PATH'] = str(self.bin)+os.pathsep+os.environ['PATH']

    def cli(self, *args, input='payload\n', env=None):
        return run_cli(ROOT / 'olnm.py', *args, cwd=self.work, stdin=input, env=utf8_child_env(env or self.env), timeout=15)

    def test_direct_cli_preserves_argv_streams_cwd_and_exit(self):
        args = ('exec', 'node@26', '--', 'node', '-e', 'console.log("hello world")', '日本語', '$(touch INJECTED)', "a'b")
        result = self.cli('mise', *args, env=dict(self.env, FAKE_MISE_EXIT='7', FAKE_MISE_STDERR='1'))
        self.assertEqual(result.returncode, 7)
        observed = result.json()
        self.assertEqual(observed['argv'], list(args))
        self.assertEqual(observed['cwd'], str(self.work))
        self.assertEqual(observed['stdin'], 'payload\n')
        self.assertIn('mise diagnostic', result.stderr)
        self.assertFalse((self.work/'INJECTED').exists())
        self.assertEqual(self.cli('mise', '--', '--version').json()['argv'], ['--version'])

    def test_python_api_works_without_bash(self):
        # No bash or other runtime is on PATH; both Python executable paths are absolute.
        proc = run_command(Command((sys.executable, '-c',
            'import olnm,sys;sys.exit(olnm.mise("exec","--","uv","run","python","-V"))')),
            cwd=self.work, env=dict(self.env, PATH=str(self.bin)), stdin='', timeout=15)
        self.assertEqual(proc.returncode, 0, proc.stderr)
        self.assertEqual(json.loads(proc.stdout)['argv'], ['exec','--','uv','run','python','-V'])

    def test_shell_wrappers_from_bash_zsh_and_run(self):
        cases = {'miseuse': ['use'], 'miseglobal':['use','--global'], 'miseinstall':['install'],
                 'miseexec':['exec'], 'miseoffline':['exec'], 'misels':['ls'],
                 'miselock':['lock'], 'misedoctor':['doctor']}
        for name, prefix in cases.items():
            with self.subTest(name=name):
                result = self.cli('run', name, 'node@26', '--', 'node', 'arg with spaces')
                self.assertEqual(result.returncode, 0, result.stderr)
                observed = result.json()
                self.assertEqual(observed['argv'], prefix+['node@26','--','node','arg with spaces'])
                if name == 'miseoffline':
                    self.assertEqual((observed['auto'], observed['exec_auto']), ('false','false'))
                self.assertEqual(observed['stdin'], 'payload\n')
        for shell in ['bash'] + (['zsh'] if shutil.which('zsh') else []):
            result = subprocess.run([shell,'-c', 'eval "$(python3 "$OLNM_PY" init '+shell+')"; miseexec node@26 -- node -v'],
                                    cwd=self.work, env=self.env, input='', capture_output=True, text=True, timeout=15)
            self.assertEqual(result.returncode, 0, result.stderr)
            self.assertEqual(json.loads(result.stdout)['argv'], ['exec','node@26','--','node','-v'])

    def test_missing_mise_is_actionable_and_installs_nothing(self):
        self.fake.unlink()
        # Isolate PATH rather than depending on whether the host has mise installed.
        (self.bin/'python3').symlink_to(sys.executable)
        (self.bin/'bash').symlink_to(shutil.which('bash'))
        env = dict(self.env, PATH=str(self.bin))
        for args in [('mise','exec','--','node','-v'), ('run','miseexec','--','node','-v')]:
            result = self.cli(*args, env=env)
            self.assertEqual(result.returncode, 127, result.stderr)
            self.assertIn('mise.jdx.dev', result.stderr)
            self.assertEqual(result.stdout, '')
        self.assertFalse((self.work/'mise.toml').exists())
        self.assertFalse((self.work/'state').exists())

    def test_dial_gates_known_network_wrappers_and_keeps_local_route(self):
        (self.work/'dial').write_text('0\n')
        result = self.cli('run','miseexec','--','node','-v')
        self.assertEqual(result.returncode, 1)
        self.assertIn('needs dial', result.stderr)
        local = self.cli('run','miseoffline','--','node','-v')
        self.assertEqual(local.returncode, 0, local.stderr)
        self.assertEqual(local.json()['auto'], 'false')
        for name in ['misels','misedoctor']:
            self.assertEqual(self.cli('run',name).returncode, 0)

    def test_completion_and_public_api_catalog(self):
        self.assertEqual(olnm._completion(['olnm','mise','ex']), ['exec'])
        self.assertEqual(olnm._completion(['miseglobal','no']), ['node@26'])
        self.assertEqual(olnm._completion(['miseexec','node@26','--','node','x']), [])
        self.assertIn('mise',olnm.public())

    def test_readme_python_invocation_as_written(self):
        commands = [line for block in re.findall(r'```sh\n(.*?)\n```', (ROOT/'README.md').read_text(), re.S)
                    for line in block.splitlines() if line.startswith('python3 -c ') and 'olnm.mise(' in line]
        self.assertTrue(commands)
        for command in commands:
            result = subprocess.run(['bash','-c',command],cwd=self.work,env=self.env,
                                    input='',capture_output=True,text=True,timeout=15)
            self.assertEqual(result.returncode,0,result.stderr)
            self.assertEqual(json.loads(result.stdout)['argv'],['exec','node@26','--','node','--version'])

    @unittest.skipUnless(fleet_check.node(), 'Node 26+ unavailable')
    def test_node_execfile_invokes_python_adapter(self):
        js = next(block for block in re.findall(r'```js\n(.*?)\n```', (ROOT/'README.md').read_text(), re.S)
                  if block.startswith("const { spawnSync }"))
        result = run_node('-e', js, node=fleet_check.node(), cwd=self.work,
                          env=self.env, stdin='node stdin', timeout=15)
        self.assertEqual(result.returncode,0,result.stderr)
        observed=json.loads(result.stdout)
        self.assertEqual(observed['argv'],['exec','node@26','--','node','--version'])
        self.assertEqual(observed['stdin'],'node stdin')


# ─── 📦 stdlib tools via uv's pinned tool cache ───

class StdlibCommands(unittest.TestCase):
    def setUp(self):
        global olnm
        olnm=importlib.import_module('olnm')
        self.work,self.env=scratch_olnm(self,'olnm stdlib ',PYTHONPATH=str(ROOT),OLNM_PY=str(ROOT/'olnm.py'))
        self.bin=self.work/'bin';self.bin.mkdir()
        self.uv=self.bin/'uv';self.uv.write_text('#!'+sys.executable+'\nimport os,json,sys\nprint(json.dumps({"argv":sys.argv[1:],"stdin":sys.stdin.read(),"cwd":os.getcwd()}))\nprint("backend diagnostic",file=sys.stderr)\nsys.exit(int(os.environ.get("BACKEND_EXIT","0")))\n');self.uv.chmod(0o755)
        self.env['PATH']=str(self.bin)+os.pathsep+os.environ['PATH']

    def cli(self,*args,env=None):
        return run_cli(ROOT/'olnm.py',*args,cwd=self.work,env=utf8_child_env(env or self.env),stdin='stdin text',timeout=15)

    def test_default_cli_commands_preserve_process_contract(self):
        for name,tool in olnm._STDLIB_TOOLS.items():
            r=self.cli(name,'--help','arg with spaces','$(touch INJECTED)',env=dict(self.env,BACKEND_EXIT='7'))
            self.assertEqual(r.returncode,7,r.stderr)
            d=r.json();self.assertEqual(d['stdin'],'stdin text');self.assertEqual(d['cwd'],str(self.work))
            self.assertEqual(d['argv'][:3],['tool','run','--from'])
            self.assertTrue(d['argv'][3].endswith('@'+tool['commit']))
            self.assertEqual(d['argv'][4:],[tool['command'],'--help','arg with spaces','$(touch INJECTED)'])
            self.assertIn('backend diagnostic',r.stderr);self.assertFalse((self.work/'INJECTED').exists())

    def test_failure_diagnosis_delegates_without_interpreting_evidence(self):
        args = ("squad", "--pipeline-receipt", "run with spaces.jsonl",
                "--pipeline-plan", "plan.json", "--report-json", "diagnosis.json")
        (self.work / "dial").write_text("0\n")
        result = self.cli("erroroadrunner", *args, env=dict(self.env, BACKEND_EXIT="7"))
        self.assertEqual(result.returncode, 7, result.stderr)
        self.assertEqual(result.json()["argv"], [
            "--offline", "tool", "run", "--from",
            "git+https://github.com/myon-bioinformatics/Err-o-RoadRunner.git@" +
            olnm._STDLIB_TOOLS["erroroadrunner"]["commit"],
            "erroroadrunner", *args])
        self.assertFalse((self.work / "diagnosis.json").exists())

    def test_makimono_routes_are_canonical_console_scripts(self):
        tool = olnm._STDLIB_TOOLS["makimono"]
        for route, command in tool["routes"].items():
            with self.subTest(route=route):
                r = self.cli("makimono", route, "--help", "space $literal")
                self.assertEqual(r.returncode, 0, r.stderr)
                self.assertEqual(r.json()["argv"][4:], [command, "--help", "space $literal"])
                self.assertEqual(r.json()["stdin"], "stdin text")

    def test_makimono_source_offline_preserves_request_and_exit_code(self):
        (self.work / "dial").write_text("0\n")
        result = self.cli("makimono", "source", "saved post.json",
                          env=dict(self.env, BACKEND_EXIT="2"))
        self.assertEqual(result.returncode, 2, result.stderr)
        self.assertEqual(result.json()["argv"], [
            "--offline", "tool", "run", "--from",
            "git+https://github.com/myon-bioinformatics/MAKIMONO.git@" +
            olnm._STDLIB_TOOLS["makimono"]["commit"],
            "makimono-source", "saved post.json"])
        self.assertEqual(result.json()["stdin"], "stdin text")

    def test_parent_fleet_forwarding(self):
        parent = self.work / "parent checkout"
        script = parent / "tools" / "vendor_fleet_plan.py"
        script.parent.mkdir(parents=True)
        (parent / "pyproject.toml").write_text('[project.entry-points."olnm.checkout"]\nfleet = "tools.vendor_fleet_plan:main"\n')
        script.write_text("def main():\n import json, sys, os\n print(json.dumps({'argv':sys.argv[1:],"
                          "'cwd':os.getcwd(),'stdin':sys.stdin.read()}))\n return 7\n")
        env = dict(self.env, OLNM_FLEET_ROOT=str(parent))
        args = ("test", "--repos", "ONTO,MAKIMONO", "-k", "space $literal")
        result = self.cli("fleet", *args, env=env)
        self.assertEqual(result.returncode, 7, result.stderr)
        self.assertEqual(result.json(), {"argv": list(args), "cwd": str(self.work), "stdin": "stdin text"})
        env.pop("OLNM_FLEET_ROOT")
        self.assertEqual(self.cli("fleet", "targets", env=env).returncode, 127)

    def test_default_python_api(self):
        for name,tool in olnm._STDLIB_TOOLS.items():
            r=run_command(Command((sys.executable,'-c',f'import olnm,sys;sys.exit(olnm.{name}("--help"))')),cwd=self.work,env=self.env,stdin='',timeout=15)
            self.assertEqual(r.returncode,0,r.stderr);self.assertEqual(json.loads(r.stdout)['argv'][-2:],[tool['command'],'--help'])

    def test_bash_zsh_and_run_entrypoints(self):
        for name in olnm._STDLIB_TOOLS:
            self.assertEqual(self.cli('run',name,'--help').returncode,0)
        for shell in ['bash']+(['zsh'] if shutil.which('zsh') else []):
            r=subprocess.run([shell,'-c','eval "$(python3 "$OLNM_PY" init '+shell+')"; xprobe --help'],cwd=self.work,env=self.env,input='',text=True,capture_output=True,timeout=15)
            self.assertEqual(r.returncode,0,r.stderr);self.assertEqual(json.loads(r.stdout)['argv'][-2:],['xprobe','--help'])

    def test_chromepreview_forwards_batch_in_one_pinned_invocation(self):
        args = ["site/first page.html", "site/second page.html", "--site-root", "site",
                "--output-dir", "preview output", "--width", "390", "--json"]
        for shell in ["bash"] + (["zsh"] if shutil.which("zsh") else []):
            with self.subTest(shell=shell):
                result = subprocess.run(
                    [shell, "-c", 'eval "$(python3 "$OLNM_PY" init ' + shell +
                     ')"; chromepreview "$@"', "preview", *args],
                    cwd=self.work, env=dict(self.env, BACKEND_EXIT="7"), input="",
                    text=True, capture_output=True, timeout=15)
                self.assertEqual(result.returncode, 7, result.stderr)
                observed = json.loads(result.stdout)
                self.assertEqual(observed["argv"], [
                    "tool", "run", "--from",
                    "git+https://github.com/myon-bioinformatics/BrowserTestKit.git@" +
                    olnm._STDLIB_TOOLS["btk"]["commit"],
                    "btk", "chrome", "preview", *args])
                self.assertEqual(observed["cwd"], str(self.work))
                self.assertIn("backend diagnostic", result.stderr)

    def test_ontautology_exchange_adds_its_rdf_extra(self):
        pin=f"git+https://github.com/myon-bioinformatics/OnTautoLogy.git@{olnm._STDLIB_TOOLS['ontautology']['commit']}"
        for args,source in ((['--help'],pin),(['exchange','--help'],'ontautology[exchange] @ '+pin)):
            r=self.cli('ontautology',*args)
            self.assertEqual(r.returncode,0,r.stderr);self.assertEqual(r.json()['argv'][3:5],[source,'ontautology'])

    def test_onto_uses_distribution_extra_and_propagates_offline(self):
        self.uv.write_text(self.uv.read_text().replace(
            '"cwd":os.getcwd()', '"cwd":os.getcwd(),"offline":os.environ.get("UV_OFFLINE")'))
        self.env.pop("UV_OFFLINE", None)
        ref = f"git+https://github.com/myon-bioinformatics/ONTO.git@{olnm._STDLIB_TOOLS['onto']['commit']}"
        cases = [
            ("3", ["exchange", "export", "neo4j", "space scope", "--format", "json"], "onto-shared[exchange] @ " + ref),
            ("0", ["otl", "exchange", "--help"], ref),
            ("1", ["otl", "check", "sample.json"], ref),
        ]
        for dial, args, source in cases:
            with self.subTest(dial=dial, args=args):
                (self.work / "dial").write_text(dial)
                result = self.cli("onto", *args)
                self.assertEqual(result.returncode, 0, result.stderr)
                observed = result.json()
                offline = dial in {"0", "1"}
                expected = ["--offline"] if offline else []
                self.assertEqual(observed["argv"], [*expected, "tool", "run", "--from", source, "onto", *args])
                self.assertEqual(observed["offline"], "1" if offline else None)

    def test_dial_zero_uses_uv_offline_cache_mode(self):
        (self.work/'dial').write_text('0\n');r=self.cli('xprobe','--help')
        self.assertEqual(r.returncode,0,r.stderr);self.assertEqual(r.json()['argv'][0],'--offline')

    def test_missing_uv_gives_next_step_and_no_registration(self):
        self.uv.unlink();env=dict(self.env,PATH=str(self.bin));r=self.cli('xprobe','--help',env=env)
        self.assertEqual(r.returncode,127);self.assertIn('docs.astral.sh/uv',r.stderr);self.assertEqual(r.stdout,'')
        self.assertFalse((self.work/'state').exists())

    def test_catalog_has_only_fixed_user_repository_sources(self):
        self.assertEqual(set(olnm._STDLIB_TOOLS),{'xprobe','cli_args','ghi','markdown','ascii_artist','ontautology','onto','erroroadrunner','makimono','pythdragoras','cacherecycle','dragowing','sakanalytics','topontology','taxontoy','blueprobe','evidence_gif','btk'})
        for name,t in olnm._STDLIB_TOOLS.items():
            self.assertRegex(t['commit'],r'^[a-f0-9]{40}$');self.assertIn(name,olnm.names());self.assertIn(name,olnm.public())
        # Both entry aliases must install the same BrowserTestKit provider revision.
        self.assertEqual(olnm._STDLIB_TOOLS["btk"]["commit"], olnm._STDLIB_TOOLS["evidence_gif"]["commit"])


# ─── 🪞 bundled yourself ───

class TestBundledYourself(unittest.TestCase):
    def setUp(self):
        global olnm
        olnm = importlib.import_module('olnm')
        self.work, self.env = scratch_olnm(self, 'olnm yourself ')
        # Only olnm.py is carried to a different directory. No source clone on sys.path.
        self.source = self.work / 'olnm.py'
        shutil.copyfile(ROOT / 'olnm.py', self.source)
        self.env['OLNM_PY'] = str(self.source)
        self.env.pop('PYTHONPATH',None)

    def cli(self,*args):
        return run_cli(self.source,*args,cwd=self.work,env=utf8_child_env(self.env),timeout=20)

    def test_snapshot_integrity_license_and_inert_import(self):
        self.assertEqual(hashlib.sha256(olnm._YOURSELF_SOURCE.encode()).hexdigest(),olnm._YOURSELF_SHA256)
        self.assertEqual(len(olnm._YOURSELF_COMMIT),40)
        self.assertIn('MIT License',olnm._YOURSELF_LICENSE)
        self.assertIn('Copyright (c) 2026 myon',olnm._YOURSELF_LICENSE)
        # Loading the pinned definitions performs no process execution or socket access.
        import socket
        with mock.patch.object(olnm.subprocess,'run',side_effect=AssertionError('unexpected subprocess')), \
             mock.patch.object(socket,'socket',side_effect=AssertionError('unexpected socket')):
            namespace=olnm._yourself_namespace()
        self.assertTrue(callable(namespace['main']))
        self.assertEqual(namespace['process_facts']()['pid'], os.getpid())
        self.assertTrue(namespace['process_facts']()['self'])
        with self.assertRaises(ValueError):
            namespace['process_facts'](0)

    def test_bundled_node_version_rejects_diagnostics_and_nonzero(self):
        from types import SimpleNamespace
        namespace = olnm._yourself_namespace()
        cases = (
            (b'v26.15.0\n', b'', 0, 'measured', '26.15.0'),
            (b'', b'warning v26.15.0\n', 0, 'unrecognized_version', None),
            (b'error: expected 26.15.0', b'', 0, 'unrecognized_version', None),
            (b'v26.15.0\n', b'', 1, 'nonzero_exit', None),
        )
        with mock.patch.object(namespace['shutil'], 'which', return_value='/trusted/node'):
            for stdout, stderr, code, status, version in cases:
                with self.subTest(stdout=stdout, stderr=stderr, code=code), \
                     mock.patch.object(
                         namespace['subprocess'], 'run',
                         return_value=SimpleNamespace(
                             stdout=stdout, stderr=stderr, returncode=code)):
                    self.assertEqual(
                        namespace['command_inventory'](['node'], versions=True),
                        [{'name': 'node', 'available': True,
                          'version': version, 'status': status}])

    def test_sysinfo_reuses_observation_once_and_keeps_missing_distinct(self):
        import socket
        diagnose = mock.Mock(return_value={
            'os': {'system': 'Linux', 'release': '6.8'},
            'os_release': {'ID': 'ubuntu', 'VERSION_ID': '24.04'}})
        resource = mock.Mock(return_value={
            'usable_cpus': 2, 'cpus': 8, 'memory_total_bytes': 2**30,
            'uptime_seconds': 0})
        with mock.patch.object(olnm, '_yourself_namespace', return_value={
                'diagnose': diagnose, 'resource_facts': resource}) as observer, \
             mock.patch.object(olnm.subprocess, 'run', side_effect=AssertionError('unexpected subprocess')), \
             mock.patch.object(socket, 'socket', side_effect=AssertionError('unexpected socket')):
            self.assertEqual(olnm._sysinfo(), '🖥️ ubuntu 24.04 | 6.8 | 2 usable cpu | 1.0 GiB total | 0s uptime')
            observer.assert_called_once_with()
            diagnose.assert_called_once_with(commands=())
            resource.assert_called_once_with()
            diagnose.return_value = {'os': {'system': 'Windows', 'release': '11'}, 'os_release': None}
            resource.return_value = dict.fromkeys(resource.return_value)
            self.assertEqual(olnm._sysinfo(), '🖥️ Windows | 11 | ? cpu | ? mem | ? uptime')
            resource.return_value['cpus'] = 4
            self.assertIn('4 total cpu', olnm._sysinfo())

    def test_sysinfo_uses_bundled_uptime_validation(self):
        namespace = olnm._yourself_namespace()
        proc = self.work / 'proc'
        proc.mkdir()
        (proc / 'meminfo').write_text('MemTotal: 1048576 kB\n')
        observe = mock.Mock(side_effect=lambda: namespace['resource_facts'](
            proc_root=proc, cgroup_root=self.work / 'cg'))
        diagnose = mock.Mock(return_value={
            'os': {'system': 'Linux', 'release': '6.8'}, 'os_release': None})
        with mock.patch.object(olnm, '_yourself_namespace', return_value={
                'diagnose': diagnose, 'resource_facts': observe}):
            for token, expected in [('0.0', '0s'), ('90061.5', '90061s'),
                                    ('-0.1', '?'), ('-1', '?'), ('nan', '?'),
                                    ('inf', '?'), ('1e9999', '?'), ('bad', '?')]:
                with self.subTest(token=token):
                    (proc / 'uptime').write_text(token + ' 100.0\n')
                    observe.reset_mock()
                    diagnose.reset_mock()
                    self.assertTrue(olnm._sysinfo().endswith(
                        '1.0 GiB total | ' + expected + ' uptime'))
                    observe.assert_called_once_with()
                    diagnose.assert_called_once_with(commands=())

    def test_sysinfo_single_file_shell_and_cli(self):
        for args in [('sysinfo',), ('run', 'sysinfo')]:
            result = self.cli(*args)
            self.assertEqual(result.returncode, 0, result.stderr)
            self.assertTrue(result.stdout.startswith('🖥️ '), result.stdout)
            self.assertEqual(len(result.stdout.strip().split(' | ')), 5)
        for shell in ['bash'] + (['zsh'] if shutil.which('zsh') else []):
            result = subprocess.run(
                [shell, '-c', 'eval "$(python3 "$OLNM_PY" init ' + shell + ')"; sysinfo'],
                cwd=self.work, env=utf8_child_env(self.env), text=True,
                capture_output=True, timeout=20)
            self.assertEqual(result.returncode, 0, result.stderr)
            self.assertTrue(result.stdout.startswith('🖥️ '), result.stdout)

    def test_envreport_omits_host_and_executable_paths(self):
        bin_dir = self.work / 'private bin'
        bin_dir.mkdir()
        for tool in ('uv', 'node', 'npm', 'bun', 'git', 'gh'):
            executable = bin_dir / tool
            executable.write_text('#!/bin/sh\nprintf "test-version\\n"\n')
            executable.chmod(0o755)
        hostname = bin_dir / 'hostname'
        hostname.write_text('#!/bin/sh\ntouch hostname-called\nprintf "private-host\\n"\n')
        hostname.chmod(0o755)
        lock = self.work / 'uv.lock'
        lock.write_text('fixture\n')
        env = utf8_child_env(dict(self.env, PATH=str(bin_dir) + os.pathsep + os.environ.get('PATH', '')))
        for shell in ['bash'] + (['zsh'] if shutil.which('zsh') else []):
            with self.subTest(shell=shell):
                init = 'eval "$(python3 "$OLNM_PY" init ' + shell + ')"'
                result = subprocess.run([shell, '-c', init + '; envreport'],
                                        cwd=self.work, env=env, text=True,
                                        capture_output=True, timeout=20)
                self.assertEqual(result.returncode, 0, result.stderr)
                report = (self.work / 'env-report.txt').read_text()
                self.assertEqual(report, result.stdout)
                self.assertIn('🖥️ ', report)
                self.assertIn('test-version', report)
                self.assertIn(hashlib.sha256(lock.read_bytes()).hexdigest(), report)
                self.assertNotIn('private-host', report)
                self.assertNotIn(str(bin_dir), report)
                self.assertFalse((self.work / 'hostname-called').exists())
                direct = subprocess.run([shell, '-c', init + '; ver node'],
                                        cwd=self.work, env=env, text=True,
                                        capture_output=True, timeout=20)
                self.assertEqual(direct.returncode, 0, direct.stderr)
                self.assertIn(str(bin_dir / 'node'), direct.stdout)

    def test_refreshed_observers_preserve_incomplete_and_unmeasured(self):
        namespace = olnm._yourself_namespace()
        root = self.work / 'inventory'
        root.mkdir()
        (root / 'a').write_bytes(b'a')
        (root / 'b').write_bytes(b'bb')
        inventory = namespace['directory_inventory'](root, max_entries=1)
        self.assertFalse(inventory['complete'])
        self.assertEqual(inventory['limits'], ['max_entries'])
        self.assertEqual(inventory['visited'], 1)
        with self.assertRaises(ValueError):
            namespace['process_peak_rss'](scope='tree')
        with mock.patch.object(namespace['sys'], 'platform', 'linux'):
            result = namespace['process_resident_rss'](proc_root=root)
        self.assertFalse(result['measured'])
        self.assertIsNone(result['resident_rss_bytes'])
        self.assertEqual(result['reason'], 'FileNotFoundError')

    def test_combined_usage_is_one_observation_and_preserves_missing(self):
        from types import SimpleNamespace
        namespace = olnm._yourself_namespace()
        usage = mock.Mock(return_value=SimpleNamespace(
            ru_utime=0.0, ru_stime=0.0, ru_maxrss=123))
        resource = SimpleNamespace(RUSAGE_SELF=0, RUSAGE_CHILDREN=-1,
                                   getrusage=usage)
        with mock.patch.dict(sys.modules, {'resource': resource}), \
             mock.patch.object(namespace['sys'], 'platform', 'linux'):
            result = namespace['process_usage'](scope='waited_children')
            usage.assert_called_once_with(-1)
            self.assertEqual(result['cpu'], {
                'measured': True, 'cpu_seconds': 0.0, 'reason': None})
            self.assertEqual(result['peak_rss'], {
                'measured': True, 'peak_rss_bytes': 123 * 1024, 'reason': None})
            usage.reset_mock()
            usage.return_value.ru_maxrss = -1
            result = namespace['process_usage'](scope='self')
            usage.assert_called_once_with(0)
            self.assertEqual(result['cpu']['cpu_seconds'], 0.0)
            self.assertIsNone(result['peak_rss']['peak_rss_bytes'])
            self.assertEqual(result['peak_rss']['reason'], 'invalid_counter')
            with self.assertRaises(ValueError):
                namespace['process_usage'](scope='tree')
        with mock.patch.dict(sys.modules, {'resource': None}), \
             mock.patch.object(namespace['sys'], 'platform', 'win32'):
            result = namespace['process_usage']()
            self.assertIsNone(result['cpu']['cpu_seconds'])
            self.assertEqual(result['cpu']['reason'], 'unsupported_resource_module')
            self.assertIsNone(result['peak_rss']['peak_rss_bytes'])
            self.assertEqual(result['peak_rss']['reason'], 'unsupported_platform')

    def test_bundled_process_snapshot_keeps_partial_and_bounded_observations(self):
        namespace = olnm._yourself_namespace()
        root = self.work / 'proc'
        root.mkdir()
        for pid, ppid, pages in ((42, 1, 0), (7, 42, 3)):
            directory = root / str(pid)
            directory.mkdir()
            fields = ['S', str(ppid)] + ['0'] * 19 + [str(pages)]
            (directory / 'stat').write_bytes(
                (f'{pid} (private name) with )) ' + ' '.join(fields)).encode())
        (root / '9').mkdir()  # process disappeared or stat unavailable
        (root / '10').mkdir()
        (root / '10' / 'stat').write_bytes(b'not a stat row')
        with mock.patch.object(namespace['sys'], 'platform', 'linux'), \
             mock.patch.object(namespace['os'], 'sysconf', return_value=4096, create=True), \
             mock.patch.object(Path, 'open', autospec=True, side_effect=Path.open) as read:
            result = namespace['process_rss_snapshot'](proc_root=root)
            self.assertCountEqual(
                [call.args[0] for call in read.call_args_list],
                [root / str(pid) / 'stat' for pid in (42, 7, 9, 10)])
            self.assertEqual(result['rows'], [
                {'pid': 7, 'ppid': 42, 'resident_rss_bytes': 12288},
                {'pid': 42, 'ppid': 1, 'resident_rss_bytes': 0},
            ])
            self.assertFalse(result['complete'])
            self.assertEqual(result['reason'], 'partial')
            self.assertEqual(result['errors'], {'FileNotFoundError': 1, 'invalid_stat': 1})
            self.assertEqual(result['visited'], 4)
            self.assertNotIn('private name', json.dumps(result))
            read.reset_mock()
            bounded = namespace['process_rss_snapshot'](proc_root=root, max_entries=1)
            self.assertEqual(bounded['visited'], 1)
            self.assertEqual(bounded['reason'], 'max_entries')
            self.assertFalse(bounded['complete'])
            read.assert_called_once()
            with self.assertRaises(ValueError):
                namespace['process_rss_snapshot'](proc_root=root, max_entries=0)
        with mock.patch.object(namespace['sys'], 'platform', 'win32'), \
             mock.patch.object(namespace['os'], 'scandir',
                               side_effect=AssertionError('unexpected scan')):
            unsupported = namespace['process_rss_snapshot'](proc_root=root)
        self.assertFalse(unsupported['complete'])
        self.assertEqual(unsupported['reason'], 'unsupported_platform')
        self.assertEqual(unsupported['rows'], [])

    def test_cli_equals_pinned_upstream_on_minimal_report(self):
        result=self.cli('yourself','--minimal','--format','json')
        self.assertEqual(result.returncode,0,result.stderr)
        upstream=self.work/'reference.py';upstream.write_text(olnm._YOURSELF_SOURCE)
        expected=run_cli(upstream,'--minimal','--format','json',cwd=self.work,env=utf8_child_env(self.env),timeout=20)
        self.assertEqual(result.json(), expected.json())
        self.assertEqual(result.json()['schema_version'],1)
        self.assertFalse((self.work/'state').exists())

    def test_full_report_shares_docker_presence_with_all_probes(self):
        namespace = olnm._yourself_namespace()
        output = io.StringIO()
        with mock.patch.object(shutil, 'which', return_value=None) as lookup, \
             contextlib.redirect_stdout(output):
            namespace['main'](['--no-network', '--directory', str(self.work), '--format', 'json'])
        report = json.loads(output.getvalue())
        self.assertEqual(sum(call.args[0] == 'docker' for call in lookup.call_args_list), 1)
        probes = [row for key, row in report['probes'].items() if key.startswith('docker.')]
        self.assertTrue(probes)
        self.assertTrue(all(row['error'] == 'not_installed' for row in probes))

    def test_full_version_report_observes_git_once(self):
        # Exercise the standalone consumer, with one trusted local fake Git.
        bindir = self.work / 'bin'
        bindir.mkdir()
        calls = self.work / 'git-calls'
        git = bindir / 'git'
        git.write_text('#!/bin/sh\nprintf "%s\\n" "$*" >> "$OLNM_TEST_GIT_CALLS"\nprintf "git version 2.38.0\\n"\n')
        git.chmod(0o755)
        env = dict(self.env, PATH=str(bindir), OLNM_TEST_GIT_CALLS=str(calls))
        result = run_cli(self.source, 'yourself', '--versions', '--no-network',
                         '--no-probes', '--format', 'json', cwd=self.work,
                         env=utf8_child_env(env), timeout=20)
        self.assertEqual(result.returncode, 0, result.stderr)
        report = result.json()
        observed = next(row for row in report['commands'] if row['name'] == 'git')
        self.assertEqual(observed['version'], '2.38.0')
        self.assertEqual(observed['status'], 'measured')
        self.assertEqual(report['runtimes']['git'], {
            'version': '2.38.0', 'status': 'measured', 'merge_tree_write_tree': True})
        self.assertEqual(calls.read_text().splitlines(), ['--version'])

    def test_api_without_args_is_default_upstream_main_and_returns_exit_code(self):
        entry=mock.Mock(return_value=0)
        with mock.patch.object(olnm,'_yourself_namespace',return_value={'main':entry}):
            self.assertEqual(olnm.yourself(),0)
        entry.assert_called_once_with([])
        out=io.StringIO()
        with contextlib.redirect_stdout(out):
            self.assertEqual(olnm.yourself('--minimal','--format','json'),0)
        self.assertEqual(json.loads(out.getvalue())['schema_version'],1)

    def test_api_help_and_argument_error_return_codes(self):
        out,err=io.StringIO(),io.StringIO()
        with contextlib.redirect_stdout(out),contextlib.redirect_stderr(err):
            self.assertEqual(olnm.yourself('--help'),0)
            self.assertEqual(olnm.yourself('--format','invalid'),2)
        self.assertIn('--minimal',out.getvalue())
        self.assertIn('invalid',err.getvalue())
        self.assertEqual(self.cli('yourself','--format','invalid').returncode,2)
        self.assertEqual(self.cli('yourself','--runner-env-json').returncode,2)

    def test_shell_run_and_uv_file_entrypoints(self):
        for args in [('run','yourself','--minimal','--format','json'),
                     ('yourself','--','--minimal','--format','json')]:
            result=self.cli(*args)
            self.assertEqual(result.returncode,0,result.stderr)
            self.assertEqual(result.json()['schema_version'],1)
        for shell in ['bash']+(['zsh'] if shutil.which('zsh') else []):
            result=subprocess.run([shell,'-c','eval "$(python3 "$OLNM_PY" init '+shell+')"; yourself --minimal --format json'],
                                  cwd=self.work,env=self.env,text=True,capture_output=True,timeout=20)
            self.assertEqual(result.returncode,0,result.stderr)
            self.assertEqual(json.loads(result.stdout)['schema_version'],1)
        if shutil.which('uv'):
            result=subprocess.run(['uv','run','--offline','--no-project',self.source,'yourself','--minimal','--format','json'],
                                  cwd=self.work,env=self.env,text=True,capture_output=True,timeout=20)
            self.assertEqual(result.returncode,0,result.stderr)
            self.assertEqual(json.loads(result.stdout)['schema_version'],1)

    def test_default_completion_uses_upstream_declarations(self):
        for route in (["yourself"], ["olnm", "yourself"], ["olnm", "run", "yourself"]):
            for tail, expected in ((["--fo"], ["--format"]),
                                   (["--format", ""], ["json", "markdown", "text"])):
                with self.subTest(route=route, tail=tail), mock.patch.object(
                        olnm, "_yourself_completion", wraps=olnm._yourself_completion) as dispatch:
                    self.assertEqual(olnm._completion(route + tail), expected)
                    dispatch.assert_called_once_with(tail)
        with mock.patch.object(olnm, "_yourself_completion", wraps=olnm._yourself_completion) as dispatch:
            self.assertEqual(olnm._completion(["yourself"]), olnm._completion(["yourself", ""]))
            self.assertEqual(dispatch.call_args_list, [mock.call([""]), mock.call([""])])
        with mock.patch.object(olnm, "_yourself_completion", side_effect=AssertionError("premature dispatch")):
            self.assertEqual(olnm._completion(["olnm", "yourself"]), ["yourself"])
            self.assertEqual(olnm._completion(["olnm", "run", "yourself"]), ["yourself"])
        self.assertIn('yourself',olnm.names())
        self.assertIn('yourself',olnm.public())

    def test_report_stdout_has_no_wrapper_messages_even_when_mise_is_missing(self):
        bindir=self.work/'bin';bindir.mkdir();(bindir/'python3').symlink_to(sys.executable)
        env=dict(self.env,PATH=str(bindir))
        result=run_cli(self.source,'yourself','--minimal','--format','json',cwd=self.work,env=env,timeout=20)
        self.assertEqual(result.returncode,0,result.stderr)
        self.assertEqual(result.stderr,'')
        result.json()

    def test_snapshot_refresh_is_idempotent_and_rejects_uncommitted_source(self):
        upstream=self.work/'upstream';upstream.mkdir()
        (upstream/'yourself.py').write_text('def main(argv=None):\n    return 0\n')
        (upstream/'LICENSE').write_text('MIT License\n')
        def git(*args):
            return subprocess.run(['git',*args],cwd=upstream,env=self.env,text=True,capture_output=True,check=True)
        git('init','-q');git('add','yourself.py','LICENSE')
        git('-c','user.name=test','-c','user.email=test@example.invalid','commit','-qm','snapshot')
        target=self.work/'target.py';target.write_text('if __name__ == "__main__":\n    pass\n')
        result=run_cli(ROOT/'scripts/update_yourself.py',upstream,'--target',target,env=utf8_child_env(self.env),timeout=15)
        self.assertEqual(result.returncode,0,result.stderr)
        expected=target.read_bytes()
        self.assertEqual(run_cli(ROOT/'scripts/update_yourself.py',upstream,'--target',target,env=utf8_child_env(self.env)).returncode,0)
        self.assertEqual(target.read_bytes(),expected)
        (upstream/'yourself.py').write_text('def main(argv=None):\n    return 1\n')
        result=run_cli(ROOT/'scripts/update_yourself.py',upstream,'--target',target,env=utf8_child_env(self.env),timeout=15)
        self.assertNotEqual(result.returncode,0)
        self.assertIn('differs from the pinned',result.stderr)
        self.assertEqual(target.read_bytes(),expected)


class CheckoutDelegation(unittest.TestCase):
    def test_uniform_provider_contract(self):
        import olnm
        commands = [(name, spec["repo"], spec["command"], [])
                    for name, spec in olnm._STDLIB_TOOLS.items()]
        commands.extend((name, repo, name, []) for name, repo in olnm._CHECKOUT_TOOLS.items())
        commands.extend([("yourself", "yourself", "yourself", []),
                         ("nagoyaction", "NagoyAction", "nagoyaction", []),
                         ("fleet", "myon-bioinformatics", "fleet", []),
                         ("makimono", "MAKIMONO", "makimono-source", ["source"])])
        self.assertEqual(len({repo for _, repo, _, _ in commands}), 29)
        with tempfile.TemporaryDirectory(prefix="trusted roots ") as directory:
            env = dict(os.environ, OLNM_CHECKOUTS=directory, NAGOYACTION="missing",
                       OLNM_FLEET_ROOT="missing")
            for name, repo, command, prefix in commands:
                root = Path(directory) / repo
                root.mkdir(exist_ok=True)
                project = root / "pyproject.toml"
                project.write_text(f'[project.entry-points."olnm.checkout"]\n"{command}" = "provider:run"\n')
                (root / "provider.py").write_text(
                    "import os,sys,json\ndef run():\n print(json.dumps([sys.argv,os.getcwd(),sys.stdin.read()]))\n return 7\n")
                with self.subTest(name=name, command=command):
                    argv = [sys.executable, str(ROOT / "olnm.py"), name,
                            *prefix, "--help", "a b", "$(exit 9)"]
                    result = subprocess.run(argv, env=env, input="日本語", cwd=directory,
                                            capture_output=True, text=True)
                    self.assertEqual(result.returncode, 7, result.stderr)
                    self.assertEqual(json.loads(result.stdout),
                                     [[command, "--help", "a b", "$(exit 9)"], directory, "日本語"])
            with mock.patch.dict(os.environ, env):
                project.write_text("[project.scripts]\nmakimono-source = \"provider:run\"\n")
                self.assertEqual(olnm.main(["makimono", "source"]), 127)
                project.write_text('[project.entry-points."olnm.checkout"]\nmakimono-source = "provider:run"\n'
                                   '[project.scripts]\nmakimono-source = "provider:other"\n')
                self.assertEqual(olnm.main(["makimono", "source"]), 127)
                project.write_text('[project.entry-points."olnm.checkout"]\nmakimono-source = "missing:run"\n')
                self.assertEqual(olnm.main(["makimono", "source"]), 127)


class DottedModuleRoute(unittest.TestCase):
    """🧭 `olnm TOOL pkg.module ARGS`: a module the provider ships runs as `python -m`; anything else stays an argument."""

    TOOL = "import sys\nif __name__ == '__main__':\n    print('tool', sys.argv[1:], __name__)\n    raise SystemExit(5)\n"
    QUIET = '"' * 3 + "__main__ is mentioned in documentation only" + '"' * 3 + "\nVALUE = 1\n"
    # No guard, but a top-level main(): called with the remaining arguments, its return value is the exit code.
    CALLED = "# __main__ is not a guard\nimport sys\ndef main(argv=None):\n    print('called', argv, sys.argv[0], __name__)\n    return 6\n"
    BARE = "def _main():\n    print('bare')\n"
    NESTED = "class Tool:\n    def main(self):\n        return 9\n"
    # 🔌 pkg.module:function — JSON in, JSON out; what the function prints goes to stderr.
    API = ('def add(a, b=1, *, scale=1):\n    """Add, then scale.\n\n    More."""\n    print("working")\n    return {"sum": (a + b) * scale, "日本語": None}\n'
           "class Box:\n    def __init__(self, v):\n        self.v = v\n    def __str__(self):\n        return f'Box {self.v}'\n"
           "def _hidden():\n    return 1\nVALUE = 3\n")
    PROVIDER = "import sys, json\ndef run():\n    print(json.dumps(sys.argv))\n    return 7\n"

    def run_olnm(self, *args, env):
        return subprocess.run([sys.executable, str(ROOT / "olnm.py"), *args], env=env, capture_output=True, text=True)

    def test_toon_flag_converts_through_the_pinned_codec_and_keeps_the_exit_code(self):
        # 📜 --toon: non-JSON arguments are read as TOON, the result is written as TOON; both through btklib.json_structure.
        import contextlib
        import io
        from types import SimpleNamespace
        from unittest import mock

        import olnm

        def fake(codec_fails=False, code=0, result='{"n": [1, 2]}\n'):
            calls = []

            def run(argv, **options):
                calls.append(argv[2:])
                if argv[2] == "btk":
                    name, value = argv[3].partition(":")[2], json.loads(argv[4])[0]
                    if codec_fails:
                        return SimpleNamespace(returncode=1, stdout="", stderr="Traceback\nToonDecodeError: line 2: bad\n")
                    return SimpleNamespace(returncode=0, stderr="", stdout=json.dumps({"read": value} if name == "parse_toon" else f"toon {value}\n"))
                return SimpleNamespace(returncode=code, stdout=result, stderr="")
            return calls, run

        def route(*argv, **scripted):
            calls, run = fake(**scripted)
            out, err = io.StringIO(), io.StringIO()
            with mock.patch.object(olnm.subprocess, "run", run), contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
                code = olnm.main(list(argv))
            return code, out.getvalue(), err.getvalue(), calls

        code, out, _, calls = route("onto", "lib.api:add", "[1]", "--toon", "--kwargs", "k: 2")
        self.assertEqual((code, out), (0, "toon {'n': [1, 2]}\n"))
        self.assertEqual(calls, [["btk", "btklib.json_structure:parse_toon", '["k: 2"]'],
                                 ["onto", "lib.api:add", "[1]", "--kwargs", '{"read": "k: 2"}'],
                                 ["btk", "btklib.json_structure:dump_toon", '[{"n": [1, 2]}]']])
        code, out, _, calls = route("ironmate", "lib.api:add", "--toon", code=127, result="")
        self.assertEqual((code, out, calls), (127, "", [["ironmate", "lib.api:add"]]))  # the call's own failure, no conversion
        code, out, err, _ = route("onto", "lib.api:add", "a: 1\n b: 2", "--toon", codec_fails=True)
        self.assertEqual((code, out), (2, ""))
        self.assertIn("ToonDecodeError: line 2: bad", err)
        for untouched in (("onto", "lib.api", "--toon"), ("onto", "lib.api:", "--toon"), ("onto", "README.md", "--toon")):
            with mock.patch.object(olnm, "_toon_route", side_effect=AssertionError), mock.patch.object(olnm, "_stdlib_tool", return_value=9):
                self.assertEqual(olnm.main(list(untouched)), 9, untouched)

    def test_esmcall_passes_an_absolute_file_the_export_and_json_arguments_to_makimono(self):
        # 🟩 esmcall FILE EXPORT [JSON] [--toon]: one function-route call of MAKIMONO's call_node, nothing else
        with tempfile.TemporaryDirectory() as directory:
            Path(directory, "sub").mkdir()
            Path(directory, "sub/m.mjs").write_text("export const f = () => 1;\n")
            script = ('eval "$(python3 "$1" init bash)"; makimono() { printf "%s\\n" "$@"; }; cd "$2"; '
                      "esmcall sub/m.mjs f '[2, \"あ\"]' --toon; echo --; esmcall sub/m.mjs f; echo --; esmcall sub/m.mjs; echo \"rc=$?\"")
            ran = subprocess.run(["bash", "-c", script, "test", str(ROOT / "olnm.py"), directory], capture_output=True, text=True, timeout=60)
            first, second, last = ran.stdout.split("--\n")
            path = str(Path(directory).resolve() / "sub/m.mjs")
            self.assertEqual(first.splitlines(), ["makimonolib.esm:call_node", json.dumps([path, "f", [2, "あ"]]), "--toon"], ran.stderr)
            self.assertEqual(second.splitlines(), ["makimonolib.esm:call_node", json.dumps([path, "f", []])])
            self.assertEqual(last, "rc=2\n")
            self.assertIn("usage: esmcall", ran.stderr)

    def test_structural_entry_kind(self):
        import ast
        import olnm

        namespace = {"ast": ast}
        exec(olnm._ENTRY_KIND, namespace)
        classify = namespace["entry_kind"]
        for filename, text, expected in (
            ("tool.py", self.TOOL, "run"),
            ("tool.py", "if '__main__' == __name__:\n    pass", "run"),
            ("tool.py", "# __main__\nVALUE = 1", None),
            ("tool.py", self.QUIET, None),
            ("tool.py", self.CALLED, "call"),
            ("tool.py", "x = '__main__'", None),
            ("tool.py", "if __name__ != '__main__':\n    pass", None),
            ("tool.py", "# __main__\ndef main(:", None),
            ("tool.py", self.BARE, "call"),
            ("tool.py", self.NESTED, None),
            ("__main__.py", "print(1)", "run"),
        ):
            with self.subTest(filename=filename, text=text):
                self.assertEqual(classify(Path(filename), text), expected)

    def test_pinned_tools_launch_the_module_inside_the_pinned_environment(self):
        import olnm
        with tempfile.TemporaryDirectory() as directory:
            uv = Path(directory) / "uv"
            uv.write_text("#!" + sys.executable + "\nimport json,sys\nprint(json.dumps(sys.argv[1:]))\n")
            uv.chmod(0o755)
            env = {key: value for key, value in os.environ.items() if key != "OLNM_CHECKOUTS"}
            env.update(PATH=directory + os.pathsep + os.environ["PATH"], HOME=directory, XDG_CONFIG_HOME=directory,
                       OLNM_HOME=directory + "/.olnm")
            tool = olnm._STDLIB_TOOLS["btk"]
            source = "git+https://github.com/myon-bioinformatics/BrowserTestKit.git@" + tool["commit"]
            sent = json.loads(self.run_olnm("btk", "btklib.hit_probe", "a b", "$(exit 9)", env=env).stdout)
            self.assertEqual(sent[sent.index("--from"):],
                             ["--from", source, "python", "-P", "-c", olnm._MODULE, "btk", "btklib.hit_probe", "a b", "$(exit 9)"])
            sent = json.loads(self.run_olnm("btk", "--modules", env=env).stdout)
            self.assertEqual(sent[sent.index("--from"):], ["--from", source, "python", "-P", "-c", olnm._MODULE, "btk", "--modules"])
            remembered = json.loads((Path(directory) / ".olnm/modules/btk.json").read_text())
            self.assertEqual(remembered, {"source": tool["commit"], "modules": [], "functions": {}})
            for routed in (["btklib.hit_probe:factorize", "[1]"], ["btklib.hit_probe:"], ["btk:run"], ["btk:"]):
                sent = json.loads(self.run_olnm("btk", *routed, env=env).stdout)
                self.assertEqual(sent[sent.index("--from"):], ["--from", source, "python", "-P", "-c", olnm._MODULE, "btk", *routed], routed)
            for plain in (["observe", "x.y"], ["--help"], [], [".hidden.py"], ["a..b"], ["1a.b"], ["a.b-c"], ["observe", "--modules"],
                          ["a.b:_c"], ["a.b:c.d"], ["a:b:c"], [":x"], ["http://x.y"], ["observe", "a.b:c"]):
                sent = json.loads(self.run_olnm("btk", *plain, env=env).stdout)
                self.assertEqual(sent[sent.index("--from"):], ["--from", source, "btk", *plain], plain)

    def test_launcher_runs_only_what_the_owning_distribution_ships(self):
        import olnm
        with tempfile.TemporaryDirectory() as site:
            base = Path(site)
            (base / "demolib").mkdir()
            (base / "demolib/__init__.py").write_text("")
            (base / "demolib/tool.py").write_text(self.TOOL)
            (base / "demolib/quiet.py").write_text(self.QUIET)
            (base / "demolib/foreign.py").write_text(self.TOOL)
            (base / "demolib/pkg").mkdir()
            (base / "demolib/pkg/__init__.py").write_text("")
            (base / "demolib/pkg/__main__.py").write_text(self.TOOL)
            shadow = base / "shadow"
            (shadow / "demolib").mkdir(parents=True)
            (shadow / "demolib/__init__.py").write_text("")
            (shadow / "demolib/tool.py").write_text(self.TOOL)
            (base / "demo.py").write_text(self.PROVIDER)
            (base / "stray.py").write_text(self.TOOL)  # importable, but not shipped by the distribution
            info = base / "demo-1.dist-info"
            info.mkdir()
            (info / "METADATA").write_text("Metadata-Version: 2.1\nName: demo\nVersion: 1\n")
            (info / "entry_points.txt").write_text("[console_scripts]\ndemo = demo:run\n")
            (base / "demolib/called.py").write_text(self.CALLED)
            (base / "demolib/bare.py").write_text(self.BARE)
            (base / "demolib/nested.py").write_text(self.NESTED)
            (base / "demolib/api.py").write_text(self.API)
            (base / "demolib/fails.py").write_text("import subprocess\ndef node():\n    raise subprocess.CalledProcessError(1, ['node'], stderr=b'\\nTypeError: ES module export is not callable: nope\\n\\n')\n")
            (info / "RECORD").write_text("demolib/fails.py,,\ndemo.py,,\ndemolib/__init__.py,,\ndemolib/tool.py,,\ndemolib/quiet.py,,\n"
                                         "demolib/called.py,,\ndemolib/bare.py,,\ndemolib/nested.py,,\ndemolib/api.py,,\n"
                                         "demolib/pkg/__init__.py,,\ndemo-1.dist-info/METADATA,,\n")

            def launch(*args, shadowed=False):
                path = os.pathsep.join((str(shadow), site)) if shadowed else site
                return subprocess.run([sys.executable, "-P", "-c", olnm._MODULE, *args], capture_output=True, text=True,
                                      env=dict(os.environ, PYTHONPATH=path), cwd=site, timeout=10)

            ran = launch("demo", "demolib.tool", "a b", "--x")
            self.assertEqual((ran.returncode, ran.stdout), (5, "tool ['a b', '--x'] __main__\n"), ran.stderr)
            for argument in ("README.md", "os.path", "stray.tool", "demolib.missing", "json.tool", "demolib.foreign", "demo.missing"):
                kept = launch("demo", argument, "rest")  # not shipped by demo: the console script receives it unchanged
                self.assertEqual((kept.returncode, json.loads(kept.stdout)), (7, ["demo", argument, "rest"]), argument)
            kept = launch("demo", "demolib.tool", "rest", shadowed=True)
            self.assertEqual((kept.returncode, json.loads(kept.stdout)), (7, ["demo", "demolib.tool", "rest"]))
            package = launch("demo", "demolib.pkg")
            self.assertEqual((package.returncode, package.stdout), (127, ""))
            quiet = launch("demo", "demolib.quiet")
            self.assertEqual((quiet.returncode, quiet.stdout), (127, ""))
            self.assertIn("no command entry", quiet.stderr)
            # 🧭 no guard, but a top-level main()/_main(): called, not started as __main__; a method named main is no entry.
            called = launch("demo", "demolib.called", "a b", "--x")
            self.assertEqual((called.returncode, called.stdout), (6, "called ['a b', '--x'] demolib.called demolib.called\n"), called.stderr)
            bare = launch("demo", "demolib.bare", "ignored")
            self.assertEqual((bare.returncode, bare.stdout), (0, "bare\n"), bare.stderr)
            self.assertEqual(launch("demo", "demolib.nested").returncode, 127)
            self.assertEqual(launch("absent", "demolib.tool").returncode, 127)
            # 🔌 pkg.module:function (and module:function for a shipped top-level file)
            done = launch("demo", "demolib.api:add", "[2]", "--kwargs", '{"scale": 10}')
            self.assertEqual((done.returncode, done.stdout, done.stderr), (0, '{"sum": 30, "日本語": null}\n', "working\n"))
            self.assertEqual(launch("demo", "demolib.api:add", "[2, 3]").stdout, '{"sum": 5, "日本語": null}\n')
            self.assertEqual(launch("demo", "demolib.api:Box", "[4]").stdout, '"Box 4"\n')
            self.assertEqual(launch("demo", "demolib.quiet:VALUE").returncode, 127)
            self.assertEqual(launch("demo", "demolib.api:missing").returncode, 127)
            for wrong in (["{}"], ["[1]", "[2]"], ["[1]", "--kwargs", "[]"], ["not json"], ["--kwargs"]):
                refused = launch("demo", "demolib.api:add", *wrong)
                self.assertEqual((refused.returncode, refused.stdout), (2, ""), wrong)
            self.assertEqual(launch("demo", "demolib.api:add", "[]").returncode, 1)  # the function's own TypeError
            # 🔎 a failed child process: its own last words come before the traceback
            broken = launch("demo", "demolib.fails:node")
            self.assertEqual((broken.returncode, broken.stdout), (1, ""))
            self.assertEqual(broken.stderr.splitlines()[:2], ["TypeError: ES module export is not callable: nope", "Traceback (most recent call last):"])
            self.assertEqual(launch("demo", "demolib.api:").stdout.splitlines(),
                             ["🔌 add(a, b=1, *, scale=1)  Add, then scale.", "🔌 Box"])
            top = launch("demo", "demo:run")
            self.assertEqual((top.returncode, top.stdout.splitlines()[-1]), (0, "7"), top.stderr)
            for argument in ("stray:run", "demolib.foreign:run", "os.path:join", "json:dumps"):
                kept = launch("demo", argument, "rest")  # not shipped by demo: an ordinary argument
                self.assertEqual((kept.returncode, json.loads(kept.stdout)), (7, ["demo", argument, "rest"]), argument)
            # 📖 --modules lists exactly what the route can start: shipped, dotted, with a command entry.
            listed = launch("demo", "--modules")
            self.assertEqual(listed.returncode, 0, listed.stderr)
            names = [line.split()[1] for line in listed.stdout.splitlines()]
            self.assertEqual(names, ["demolib.bare", "demolib.called", "demolib.tool"])
            self.assertTrue(all(line.startswith("🧭 ") for line in listed.stdout.splitlines()))
            for hidden in ("demo", "demolib", "demolib.quiet", "demolib.foreign", "stray", "stray.tool"):
                self.assertNotIn(hidden, names)
            for name in names:
                self.assertNotEqual(launch("demo", name).returncode, 127, name)
            self.assertEqual(launch("absent", "--modules").returncode, 127)

    def test_checkouts_run_their_own_module_files_and_nothing_else(self):
        with tempfile.TemporaryDirectory(prefix="trusted roots ") as directory:
            outside = Path(directory) / "outside.py"
            outside.write_text(self.TOOL)
            for repo, command in (("BrowserTestKit", "btk"), ("SciSeqInfSuites", "ssis"), ("Aoi", "aoi")):
                root = Path(directory) / repo
                (root / "lib/deep").mkdir(parents=True)
                (root / "tests").mkdir()
                (root / "vendor").mkdir()
                (root / "pyproject.toml").write_text(f'[project.entry-points."olnm.checkout"]\n{command} = "provider:run"\n')
                (root / "provider.py").write_text(self.PROVIDER)
                (root / "lib/tool.py").write_text(self.TOOL)
                (root / "lib/deep/tool.py").write_text(self.TOOL)
                (root / "lib/quiet.py").write_text(self.QUIET)
                (root / "tests/tool.py").write_text(self.TOOL)
                (root / "vendor/tool.py").write_text(self.TOOL)
                (root / "lib/escape.py").symlink_to(outside)
                (root / "lib/doc.py").write_text('"""First line.\n\nMore."""\n' + self.TOOL)
                (root / "lib/called.py").write_text(self.CALLED)
                # Its own ValueError / OSError is the module's failure, never "invalid olnm.checkout".
                (root / "lib/broken.py").write_text("if __name__ == '__main__':\n    raise ValueError('own failure')\n")
                # A plain directory (no __init__.py) holds scripts: neighbours import as under `python FILE`.
                (root / "scripts").mkdir()
                (root / "scripts/neighbour.py").write_text("WORD = 'beside'\n")
                (root / "scripts/job.py").write_text("import neighbour\nif __name__ == '__main__':\n    print(neighbour.WORD)\n")
                (root / "lib/__init__.py").write_text("")
                (root / "lib/neighbour.py").write_text("WORD = 'package'\n")
                (root / "lib/job.py").write_text("import neighbour\nif __name__ == '__main__':\n    print(neighbour.WORD)\n")
                (root / "fixtures").mkdir()
                (root / "fixtures/tool.py").write_text(self.TOOL)
                (root / "lib/api.py").write_text(self.API)
                (root / "tests/api.py").write_text(self.API)
                (root / "lib/nested.py").write_text(self.NESTED)
            env = dict(os.environ, OLNM_CHECKOUTS=directory, OLNM_HOME=directory + "/.olnm")
            for name in ("btk", "ssis"):
                with self.subTest(name=name):
                    for module in ("lib.tool", "lib.deep.tool"):
                        ran = self.run_olnm(name, module, "a b", "--x", env=env)
                        self.assertEqual((ran.returncode, ran.stdout), (5, "tool ['a b', '--x'] __main__\n"), ran.stderr)
                    for argument in ("README.md", "tests.tool", "vendor.tool", "fixtures.tool", "lib.missing", "lib.escape", "os.path"):
                        kept = self.run_olnm(name, argument, "rest", env=env)
                        self.assertEqual((kept.returncode, json.loads(kept.stdout)), (7, [name, argument, "rest"]), argument)
                    quiet = self.run_olnm(name, "lib.quiet", env=env)
                    self.assertEqual((quiet.returncode, quiet.stdout), (127, ""))
                    listed = self.run_olnm(name, "--modules", env=env)
                    self.assertEqual((listed.returncode, listed.stdout.splitlines()),
                                     (0, ["🧭 lib.broken", "🧭 lib.called", "🧭 lib.deep.tool", "🧭 lib.doc  First line.", "🧭 lib.job",
                                          "🧭 lib.tool", "🧭 scripts.job"]), listed.stderr)
                    done = self.run_olnm(name, "lib.api:add", "[2]", "--kwargs", '{"scale": 10}', env=env)
                    self.assertEqual((done.returncode, done.stdout, done.stderr), (0, '{"sum": 30, "日本語": null}\n', "working\n"))
                    self.assertEqual(self.run_olnm(name, "lib.api:", env=env).stdout.splitlines(),
                                     ["🔌 add(a, b=1, *, scale=1)  Add, then scale.", "🔌 Box"])
                    top = self.run_olnm(name, "provider:run", env=env)
                    self.assertEqual((top.returncode, top.stdout.splitlines()[-1]), (0, "7"), top.stderr)
                    self.assertEqual(self.run_olnm(name, "lib.api:missing", env=env).returncode, 127)
                    self.assertEqual(self.run_olnm(name, "lib.api:add", "{}", env=env).returncode, 2)
                    for argument in ("tests.api:add", "lib.api:_hidden", "lib.nowhere:add", "os.path:join"):
                        kept = self.run_olnm(name, argument, "rest", env=env)
                        self.assertEqual((kept.returncode, json.loads(kept.stdout)), (7, [name, argument, "rest"]), argument)
                    broken = self.run_olnm(name, "lib.broken", env=env)
                    self.assertEqual(broken.returncode, 1)
                    self.assertIn("ValueError: own failure", broken.stderr)
                    self.assertNotIn("invalid olnm.checkout", broken.stderr)
                    script = self.run_olnm(name, "scripts.job", env=env)
                    self.assertEqual((script.returncode, script.stdout), (0, "beside\n"), script.stderr)
                    packaged = self.run_olnm(name, "lib.job", env=env)  # a package's files do not see each other as top-level
                    self.assertEqual(packaged.returncode, 1)
                    self.assertIn("ModuleNotFoundError", packaged.stderr)
                    called = self.run_olnm(name, "lib.called", "a b", "--x", env=env)
                    self.assertEqual((called.returncode, called.stdout), (6, "called ['a b', '--x'] lib.called lib.called\n"), called.stderr)
                    self.assertEqual(self.run_olnm(name, "lib.nested", env=env).returncode, 127)
            kept = self.run_olnm("aoi", "--modules", env=env)
            self.assertEqual((kept.returncode, json.loads(kept.stdout)), (7, ["aoi", "--modules"]))
            # ⌨ Tab: the names the last --modules listed, only while the checkout (or pinned commit) is the one it listed.
            done = self.run_olnm("complete", "olnm", "btk", "lib.d", env=env)
            self.assertEqual(done.stdout.split(), ["lib.deep.tool", "lib.doc"], done.stderr)
            remembered = Path(directory) / ".olnm/modules/btk.json"
            self.assertEqual(json.loads(remembered.read_text())["source"], "checkout " + str(Path(directory).resolve() / "BrowserTestKit"))
            # 🔌 Tab after "module:": the functions `olnm TOOL module:` listed; zsh hands one word, bash hands module, ":", prefix.
            self.assertEqual(self.run_olnm("complete", "olnm", "ssis", "lib.api", ":", env={**env, "OLNM_HOME": directory + "/fresh"}).stdout.split(), [])
            self.assertEqual(self.run_olnm("btk", "lib.api:", env=env).stdout.splitlines(),
                             ["🔌 add(a, b=1, *, scale=1)  Add, then scale.", "🔌 Box"])
            self.assertEqual(json.loads(remembered.read_text())["functions"], {"lib.api": ["add", "Box"]})
            self.assertEqual(len(json.loads(remembered.read_text())["modules"]), 7)   # the module names stay remembered
            for words, expected in ((["olnm", "btk", "lib.api:"], ["lib.api:Box", "lib.api:add"]), (["btk", "lib.api:a"], ["lib.api:add"]),
                                    (["olnm", "btk", "lib.api", ":"], ["Box", "add"]), (["olnm", "btk", "lib.api", ":", "B"], ["Box"]),
                                    (["btk", "lib.api", ":", "a"], ["add"]), (["olnm", "btk", "lib.other:"], []),
                                    (["olnm", "btk", "x", "lib.api:"], []), (["olnm", "aoi", "lib.api:"], []),
                                    (["olnm", "btk", "lib.d"], ["lib.deep.tool", "lib.doc"])):
                self.assertEqual(self.run_olnm("complete", *words, env=env).stdout.split(), expected, words)
            self.run_olnm("btk", "--modules", env=env)
            self.assertEqual(json.loads(remembered.read_text())["functions"], {"lib.api": ["add", "Box"]})  # and the other way round
            for damaged in ("", "[]", '{"source": 1}', '{"modules": 3, "source": "x"}', '{"source": "x", "modules": [], "functions": []}'):
                kept = remembered.read_text()
                remembered.write_text(damaged)
                self.assertEqual(self.run_olnm("complete", "olnm", "btk", "lib.d", env=env).stdout.split(), [], damaged)
                remembered.write_text(kept)
            self.assertEqual(self.run_olnm("complete", "btk", "lib.c", env=env).stdout.split(), ["lib.called"])
            self.assertEqual(self.run_olnm("complete", "olnm", "btk", "--m", env=env).stdout.split(), ["--modules"])
            self.assertEqual(self.run_olnm("complete", "olnm", "aoi", "lib.", env=env).stdout.split(), [])
            self.assertEqual(self.run_olnm("complete", "olnm", "btk", "lib.tool", "lib.", env=env).stdout.split(), [])
            for other in ({"OLNM_CHECKOUTS": directory + "/elsewhere"}, {"OLNM_CHECKOUTS": ""}):
                stale = self.run_olnm("complete", "olnm", "btk", "lib.d", env={**env, **other})
                self.assertEqual(stale.stdout.split(), [], other)
            # Aoi resolves dotted names itself (research.unitcalc): its own entry receives them.
            kept = self.run_olnm("aoi", "lib.api:add", "[1]", env=env)
            self.assertEqual((kept.returncode, json.loads(kept.stdout)), (7, ["aoi", "lib.api:add", "[1]"]))
            kept = self.run_olnm("aoi", "lib.tool", "rest", env=env)
            self.assertEqual((kept.returncode, json.loads(kept.stdout)), (7, ["aoi", "lib.tool", "rest"]))


if __name__ == "__main__":
    unittest.main()
