"""🧪 olnm core: catalog, shell functions, dial, doctor and call interop — `python -m unittest discover`."""
import contextlib, io, os, re, shutil, subprocess, sys, tempfile, unittest
from pathlib import Path
from unittest import mock

ROOT = Path(__file__).resolve().parent.parent
TMP = Path(tempfile.mkdtemp(prefix="olnm-"))
os.environ.update(OLNM_HOME=str(TMP / "home"), DIAL_FILE=str(TMP / "dial"), GIT_CONFIG_GLOBAL=str(TMP / "gitconfig"))
sys.path.insert(0, str(ROOT))
import olnm  # noqa: E402


from tests.cli_support import cli_args, fleet_check, utf8_child_env

run_cli = cli_args.run_cli
run_node = cli_args.run_node

PY = str(ROOT / "olnm.py")


def reset_forge():
    shutil.rmtree(olnm.FORGE_STATE.parent, ignore_errors=True)
    olnm.DIAL_FILE.unlink(missing_ok=True)


def bash(script: str, path_extra: str = "") -> subprocess.CompletedProcess:
    env = dict(os.environ, PATH=f"{path_extra}:{os.environ['PATH']}" if path_extra else os.environ["PATH"])
    return subprocess.run(["bash", "-c", f'eval "$(python3 {PY} init bash)"\n{script}'], text=True, capture_output=True, env=env)


class TestStructure(unittest.TestCase):
    def test_init_is_valid_bash(self):
        result = run_cli(PY, "init", "bash")
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(subprocess.run(["bash", "-n"], input=result.stdout, text=True).returncode, 0)

    def test_every_help_line_defines_a_function_and_names_are_unique(self):
        r = bash('for f in $(python3 "$OLNM_PY" call names | tr -d \'[]",\'); do declare -F "$f" >/dev/null || echo "MISSING $f"; done')
        self.assertNotIn("MISSING", r.stdout + r.stderr)
        defined = re.findall(r"^([A-Za-z_0-9]+)\(\)", olnm.META + olnm.SHELL, re.M)
        self.assertEqual(len(defined), len(set(defined)))

    def test_sections_and_marks(self):
        self.assertEqual(olnm._sections()[:3], ["meta", "uv", "python"])
        net = {e["name"] for e in olnm.entries() if e["net"]}
        self.assertIn("myip", net)
        self.assertNotIn("ghpr", net)   # 🎛️ routed, never stubbed
        self.assertNotIn("gp", net)     # origin follows the dial


class TestDoctorObservation(unittest.TestCase):
    def test_one_path_observation_per_tool_and_exact_uv_executable(self):
        for uv_present in (True, False):
            with self.subTest(uv_present=uv_present), tempfile.TemporaryDirectory() as tmp:
                home = Path(tmp)
                present = {"python3", "node", "go", "olnm"} | ({"uv"} if uv_present else set())
                lookups, commands = [], []

                def which(name):
                    self.assertNotIn(name, lookups)
                    lookups.append(name)
                    return str(home / name) if name in present else None

                def run(argv, **kwargs):
                    commands.append(argv)
                    self.assertTrue(kwargs["capture_output"])
                    self.assertTrue(kwargs["text"])
                    if argv[0] == str(home / "node"):
                        raise subprocess.TimeoutExpired(argv, kwargs["timeout"])
                    return subprocess.CompletedProcess(argv, 0, stdout="1.2.3\n", stderr="")

                with mock.patch.object(olnm.shutil, "which", side_effect=which), \
                     mock.patch.object(olnm.subprocess, "run", side_effect=run), \
                     mock.patch.object(olnm.Path, "home", return_value=home), \
                     mock.patch.object(olnm, "FORGE_STATE", home / "missing-forge"), \
                     mock.patch.object(olnm, "dial"), contextlib.redirect_stdout(io.StringIO()) as output:
                    result = olnm.doctor()
                self.assertEqual(lookups, [*olnm.TOOLS, "olnm"])
                self.assertEqual(result, {name: name in present for name in olnm.TOOLS})
                self.assertIn("node: version unavailable", output.getvalue())
                expected = [[str(home / "node"), "--version"], [str(home / "go"), "version"]]
                if uv_present:
                    uv = str(home / "uv")
                    expected = [[uv, "--version"], *expected,
                                [uv, "python", "list", "--only-installed", "--managed-python"],
                                [uv, "tool", "list"]]
                self.assertEqual(commands, expected)


    def test_unreadable_command_output_does_not_abort_doctor(self):
        real_run = subprocess.run
        for failing, message in (
            (("node", "--version"), "node: version unavailable"),
            (("uv", "python", "list", "--only-installed", "--managed-python"),
             "Could not inspect uv-managed Python versions"),
            (("uv", "tool", "list"), "Could not inspect uv tools"),
        ):
            with self.subTest(failing=failing), tempfile.TemporaryDirectory() as tmp:
                home = Path(tmp)
                present = {"python3", "node", "uv", "olnm"}
                commands = []

                def which(name):
                    return str(home / name) if name in present else None

                def run(argv, **kwargs):
                    command = (Path(argv[0]).name, *argv[1:])
                    commands.append(command)
                    if command == failing:
                        return real_run(
                            [sys.executable, "-c", "import sys; sys.stdout.buffer.write(bytes([255]))"],
                            encoding="utf-8", **kwargs,
                        )
                    return subprocess.CompletedProcess(argv, 0, stdout="1.2.3\n", stderr="")

                with mock.patch.object(olnm.shutil, "which", side_effect=which), \
                     mock.patch.object(olnm.subprocess, "run", side_effect=run), \
                     mock.patch.object(olnm.Path, "home", return_value=home), \
                     mock.patch.object(olnm, "FORGE_STATE", home / "missing-forge"), \
                     mock.patch.object(olnm, "dial") as dial, contextlib.redirect_stdout(io.StringIO()) as output:
                    result = olnm.doctor()
                self.assertEqual(result, {name: name in present for name in olnm.TOOLS})
                self.assertIn(message, output.getvalue())
                self.assertEqual(commands.count(failing), 1)
                self.assertIn(("uv", "tool", "list"), commands)
                dial.assert_called_once_with()


class TestHelpers(unittest.TestCase):
    def test_like_and_grep(self):
        self.assertEqual(olnm.like("uvtets")[0], "uvtest")
        self.assertTrue(olnm.like("hash"))
        self.assertEqual(olnm.like("zzzzqqq"), [])
        self.assertTrue(all("json" in (e["name"] + e["desc"]).lower() for e in olnm.grep("json")))

    def test_command_not_found_hint(self):
        r = bash("uvtets")
        self.assertEqual(r.returncode, 127)
        self.assertIn("did you mean: uvtest", r.stderr)

    def test_b64_binary_pipe_and_invalid_input(self):
        data = bytes(range(256))
        for shell in ["bash"] + (["zsh"] if shutil.which("zsh") else []):
            init_result = run_cli(PY, "init", shell)
            self.assertEqual(init_result.returncode, 0, init_result.stderr)
            init = init_result.stdout
            def run(command, raw=b""):
                return subprocess.run([shell, "-c", init + "\n" + command], input=raw, capture_output=True)
            with self.subTest(shell=shell):
                result = run("set -o pipefail; b64 | b64 -d", data)
                self.assertEqual(result.returncode, 0, result.stderr)
                self.assertEqual(result.stdout, data)
                self.assertEqual(run("b64 hello world").stdout.strip(), b"aGVsbG8gd29ybGQ=")
                invalid = run("b64 -d", b"!")
                self.assertNotEqual(invalid.returncode, 0)
                self.assertEqual(invalid.stdout, b"")

    def test_one_liners_work(self):
        cases = {"calc '2**10'": "1024", "calc --engine node '2**10'": "1024", "printf '1\\n2\\n' | nums": "n=2 sum=3 avg=1.5 min=1 max=2",
                 "echo 'x a@b.co 10.0.0.1' | redact": "x <email> <ip>", "printf 'x=1\\n' | t2j | tr -d ' \\n'": '{"x":1}'}
        for cmd, want in cases.items():
            with self.subTest(cmd):
                self.assertEqual(bash(cmd).stdout.strip(), want)

    def test_hashdir_verifydir(self):
        d = TMP / "hd"; d.mkdir(exist_ok=True); (d / "a").write_text("hi")
        self.assertIn("✅", bash(f"hashdir {d} >/dev/null && verifydir {d}").stdout)


class TestDial(unittest.TestCase):
    def setUp(self):
        reset_forge()

    def test_default_dial_is_3_and_net_allowed(self):
        self.assertEqual(olnm.read_dial(), 3)
        self.assertNotIn("needs dial", bash("declare -f myip").stdout)

    def test_dial_0_stubs_net_one_liners(self):
        olnm.dial(0)
        r = bash("myip; echo rc=$?")
        self.assertIn("needs dial mirror or github (now 🔌 offline)", r.stderr); self.assertIn("rc=1", r.stdout)
        self.assertEqual(bash("calc 1+1").stdout.strip(), "2")  # offline ones untouched
        olnm.dial(2)
        self.assertNotIn("needs dial", bash("declare -f myip").stdout)

    def test_names_are_accepted_and_shown_first_but_the_file_keeps_the_digit(self):
        for given, level in (("offline", 0), ("Local", 1), ("mirror", 2), ("github", 3), ("2", 2), (1, 1)):
            with self.subTest(given=given):
                self.assertEqual(olnm.dial_level(given), level)
        for bad in ("4", "mirorr", "", True):
            with self.subTest(bad=bad), self.assertRaises(ValueError):
                olnm.dial_level(bad)
        self.assertEqual(olnm.dial("mirror"), 2)
        self.assertEqual(olnm.DIAL_FILE.read_text(), "2\n")
        self.assertEqual(olnm.dial_label(2), "🔁 mirror (2)")
        with self.assertRaises(SystemExit):
            olnm.dial("mirorr")
        self.assertEqual(olnm.read_dial(), 2)

    def test_cli_dial_names_and_typo_hint(self):
        env = utf8_child_env(os.environ)
        r = run_cli(PY, "dial", "offline", env=env)
        self.assertEqual(r.stdout, "🎛️  → 🔌 offline (0)  🌍 one-liners stubbed\n")
        r = run_cli(PY, "dial", "mirorr", env=env)
        self.assertEqual(r.returncode, 2)
        self.assertIn("did you mean: mirror", r.stderr)
        self.assertEqual(olnm.DIAL_FILE.read_text(), "0\n")

    def test_existing_forge_without_nagoyaction_refuses_to_move_the_dial(self):
        # Origins follow the dial; changing only the file would leave pushes going to the old place.
        olnm.FORGE_STATE.parent.mkdir(parents=True); olnm.FORGE_STATE.write_text('{"port": 3123}')
        olnm._write_dial(3)
        with mock.patch.object(olnm, "_nagoyaction", return_value=None), self.assertRaises(SystemExit) as e:
            olnm.dial("offline")
        self.assertEqual(e.exception.code, 127)
        self.assertEqual(olnm.read_dial(), 3)
        self.assertEqual(olnm.hub_url(), "http://localhost:3123/")

    def test_cli_parser(self):
        ap = olnm.build_parser()
        self.assertEqual(ap.parse_args(["dial", "mirror"]).level, "mirror")
        self.assertEqual(ap.parse_args(["hub", "issue", "new", "t", "--label", "bug"]).args, ["new", "t", "--label", "bug"])
        for bad in (["dial", "9"], ["hub"], ["hub", "isue"]):
            with self.assertRaises(SystemExit):
                ap.parse_args(bad)


def bare_bash(script: str, bindir: Path, **env) -> subprocess.CompletedProcess:
    """bash with PATH limited to `bindir` (+ python3), to prove what a one-liner needs."""
    bindir.mkdir(parents=True, exist_ok=True)
    if not (bindir / "python3").exists():
        (bindir / "python3").symlink_to(sys.executable)
    return subprocess.run([shutil.which("bash"), "-c", f'eval "$(python3 {PY} init bash)"\n{script}'], text=True, capture_output=True,
                          env=dict(os.environ, PATH=str(bindir), **env))


def fake_tool(bindir: Path, name: str, body: str = 'echo "$(basename "$0") $*"') -> None:
    bindir.mkdir(parents=True, exist_ok=True)
    (bindir / name).write_text(f"#!/bin/sh\n{body}\n")
    (bindir / name).chmod(0o755)


class TestOneNamePerJob(unittest.TestCase):
    """🧹 Functions that did the same job were merged; the survivor covers what the removed names did."""

    def setUp(self):
        reset_forge()

    def test_removed_names_are_gone(self):
        for old in ("pyjson", "njson", "bjson", "pyhash", "pyepoch", "pyv", "nv", "bv", "nhttp", "dpsa", "hubsync", "olnm_steps"):
            with self.subTest(old=old):
                self.assertNotIn(old, olnm.names())
        for survivor in ("jsonf", "sha", "epoch", "ver", "pyhttp", "dps", "hubdial", "loc"):
            self.assertIn(survivor, olnm.names())
        r = bash("pyjson; echo rc=$?")
        self.assertIn("rc=127", r.stdout)

    def test_jsonf_output_is_the_same_with_and_without_jq(self):
        want = '{\n  "あ": [\n    1\n  ]\n}\n'
        doc = TMP / "doc with space.json"
        doc.write_text('{"あ":[1]}')
        without_jq = bare_bash(f'printf \'{{"あ":[1]}}\' | jsonf; jsonf "{doc}"', TMP / "only-python")
        self.assertEqual(without_jq.stdout, want * 2, without_jq.stderr)
        if shutil.which("jq"):
            self.assertEqual(bash(f'jsonf "{doc}"').stdout, want)

    def test_ver_shows_version_and_path_and_marks_what_is_missing(self):
        for shell in ["bash"] + (["zsh"] if shutil.which("zsh") else []):
            with self.subTest(shell=shell):
                r = subprocess.run([shell, "-c", f'eval "$(python3 {PY} init {shell})"\nver python3 no-such-tool; ver | wc -l'], text=True, capture_output=True)
                first, missing, count = r.stdout.splitlines()
                self.assertRegex(first, r"^python3  Python \d+\.\d+")
                self.assertTrue(first.endswith("  " + shutil.which("python3")), first)
                self.assertEqual(missing, "no-such-tool ❌ not on PATH")
                self.assertEqual(int(count), 7)  # the default list is not word-split away in zsh

    def test_epoch_is_now_or_a_conversion(self):
        r = subprocess.run(["bash", "-c", f'eval "$(python3 {PY} init bash)"\nepoch; epoch 1700000000'], text=True, capture_output=True, env=dict(os.environ, TZ="UTC"))
        now, converted = r.stdout.splitlines()
        self.assertTrue(now.isdigit())
        self.assertEqual(converted, "2023-11-14T22:13:20+00:00")

    def test_shell_olnm_routes_every_cli_command_from_the_parser(self):
        result = run_cli(PY, "init", "bash")
        self.assertEqual(result.returncode, 0, result.stderr)
        code = result.stdout
        self.assertIn(f"_OLNM_COMMANDS='{' '.join(olnm._commands())}'", code)
        self.assertIn("gp() {", bash("olnm show gp").stdout)                     # a command added later needs no second list
        self.assertIn("gs ", bash("olnm git").stdout)                             # one word that is a section still lists it
        self.assertIn("no section", bash("olnm nope").stdout)                     # anything else is a section name
        self.assertEqual(bash("olnm calc 6 mul 7").stdout.strip(), "42")

    def test_reload_follows_the_running_shell_not_the_login_shell(self):
        for shell, login in [("bash", "/bin/zsh")] + ([("zsh", "/bin/bash")] if shutil.which("zsh") else []):
            with self.subTest(shell=shell):
                r = subprocess.run([shell, "-c", f'eval "$(python3 {PY} init {shell})"\nolnm_reload && uvtets'], text=True, capture_output=True,
                                   env=dict(os.environ, SHELL=login))
                self.assertIn("🔄", r.stdout)
                self.assertTrue(r.stderr.startswith("🤔 uvtets → did you mean: uvtest"), r.stderr)  # no syntax error, typo hook still installed

    def test_readme_tables_match_the_code(self):
        import importlib.util
        spec = importlib.util.spec_from_file_location("update_readme", ROOT / "scripts" / "update_readme.py")
        module = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(module)
        readme = (ROOT / "README.md").read_text()
        self.assertEqual(module.updated(readme), readme, "run: python3 scripts/update_readme.py")
        api = readme.split("<!-- python-api:start -->")[1].split("<!-- python-api:end -->")[0]
        self.assertEqual(sorted(re.findall(r"^\| `([a-z_0-9]+)\(", api, re.M)), olnm.public())
        self.assertIn(f"**{len(olnm.names())} 個のシェル関数**", readme)
        self.assertIn(f"**{len(olnm.public())} 個の Python API**", readme)
        self.assertIn(f"全 {len(olnm.names())} 関数", readme)


class TestShow(unittest.TestCase):
    """👁️ Read a one-liner before running it."""

    def test_python_cli_and_unknown_name(self):
        printed = io.StringIO()
        with contextlib.redirect_stdout(printed):
            text = olnm.show("gp")
        self.assertEqual(printed.getvalue(), text + "\n")
        self.assertTrue(text.startswith("# 🚀 gp: push current branch"))
        self.assertIn('\ngp() { git push -u origin', text)
        r = run_cli(PY, "show", "uvtets")
        self.assertEqual((r.returncode, r.stdout), (127, ""))
        self.assertIn("did you mean: uvtest", r.stderr)
        called = run_cli(PY, "call", "show", '["mkcd"]', env=utf8_child_env(os.environ)).json()
        self.assertTrue(called.startswith("# 📁 mkcd: "))

    def test_every_name_can_be_shown_and_completed(self):
        with contextlib.redirect_stdout(io.StringIO()):
            for name in olnm.names():
                with self.subTest(name=name):
                    self.assertIn(f"\n{name}() {{ ", olnm.show(name))
            self.assertEqual(olnm.complete("olnm_show", "uvte"), ["uvtest"])
            self.assertEqual(olnm.complete("olnm", "show", "uvte"), ["uvtest"])
        self.assertIn("olnm_show", bash("olnm_show olnm_show").stdout)


class TestOfflineDial(unittest.TestCase):
    """🔌 offline / local: uv and npm use only their caches; the way back undoes only what olnm set."""

    def setUp(self):
        reset_forge()
        self.addCleanup(reset_forge)

    def test_exports_and_undo(self):
        olnm.dial(0)
        r = bash('echo "[$UV_OFFLINE][$npm_config_offline]"; olnm_dial github >/dev/null; echo "[${UV_OFFLINE-}][${npm_config_offline-}][${_OLNM_OFFLINE-}]"')
        self.assertEqual(r.stdout.splitlines(), ["[1][true]", "[][][]"], r.stderr)
        r = bash('echo "[${UV_OFFLINE-}]"; export UV_OFFLINE=1; olnm_reload >/dev/null; echo "[$UV_OFFLINE]"')  # github: a value the user set stays
        self.assertEqual(r.stdout.splitlines(), ["[]", "[1]"])

    def test_offline_roundtrip_preserves_user_environment(self):
        for shell in ["bash"] + (["zsh"] if shutil.which("zsh") else []):
            for uv, npm in [("1", "true"), ("false", "false"), ("", "")]:
                with self.subTest(shell=shell, uv=uv, npm=npm):
                    olnm.dial(0)
                    script = (f'eval "$(python3 {PY} init {shell})"; '
                              'olnm_reload >/dev/null; olnm_dial github >/dev/null; '
                              'printf "[%s][%s][%s][%s]" "${UV_OFFLINE+x}" "$UV_OFFLINE" "${npm_config_offline+x}" "$npm_config_offline"')
                    r = subprocess.run([shell, "-c", script], text=True, capture_output=True,
                                       env=dict(os.environ, UV_OFFLINE=uv, npm_config_offline=npm))
                    self.assertEqual(r.returncode, 0, r.stderr)
                    self.assertEqual(r.stdout, f"[x][{uv}][x][{npm}]")

    def test_offline_roundtrip_keeps_changes_made_by_user(self):
        for shell in ["bash"] + (["zsh"] if shutil.which("zsh") else []):
            with self.subTest(shell=shell):
                olnm.dial(0)
                script = (f'eval "$(python3 {PY} init {shell})"; '
                          'export UV_OFFLINE=false npm_config_offline=false; '
                          'olnm_dial github >/dev/null; '
                          'printf "[%s][%s]" "$UV_OFFLINE" "$npm_config_offline"')
                r = subprocess.run([shell, "-c", script], text=True, capture_output=True)
                self.assertEqual(r.returncode, 0, r.stderr)
                self.assertEqual(r.stdout, "[false][false]")

    @unittest.skipUnless(shutil.which("uv"), "requires uv")
    def test_uv_refuses_the_network_at_once(self):
        olnm.dial("local")
        r = bash("echo olnm-no-such-package-xyz | uv pip compile -")  # resolution only: needs no environment to install into
        self.assertNotEqual(r.returncode, 0)
        self.assertIn("network was disabled", r.stderr)

    def test_nclean_does_not_delete_what_it_cannot_reinstall(self):
        project = TMP / "node project"
        (project / "node_modules").mkdir(parents=True)
        self.assertIn("nclean", olnm.net())
        olnm.dial(0)
        r = bash(f'cd "{project}" && nclean; echo rc=$?')
        self.assertIn("rc=1", r.stdout)
        self.assertIn("needs dial mirror or github", r.stderr)
        self.assertTrue((project / "node_modules").is_dir())


class TestAddedOneLiners(unittest.TestCase):
    def setUp(self):
        reset_forge()

    def test_jget_reads_values_without_jq(self):
        doc = '{"a":{"b":[10,{"c":"あ"}]},"n":null}'
        for path, want in (("a.b.1.c", "あ"), ("a.b.0", "10"), ("a.b", '[10, {"c": "あ"}]'), ("n", "null"), ("", doc.replace(":", ": ").replace(",", ", "))):
            with self.subTest(path=path):
                r = bare_bash(f"printf '%s' '{doc}' | jget {path}", TMP / "only-python")
                self.assertEqual(r.stdout.strip(), want, r.stderr)
        self.assertNotEqual(bare_bash(f"printf '%s' '{doc}' | jget a.zz", TMP / "only-python").returncode, 0)

    def test_thin_wrappers_pass_arguments_through(self):
        tools = TMP / "echo-tools"
        for name in ("uv", "npm", "systemctl", "journalctl"):
            fake_tool(tools, name)
        cases = {"uvsync --no-dev": "uv sync --locked --no-dev", "uvout": "uv tree --outdated --depth 1", "ni 'left pad'": "npm install left pad",
                 "nt -- --watch": "npm test -- --watch", "svc ssh": "systemctl status --no-pager ssh", "jlog ssh 5": "journalctl -u ssh -n 5 -f",
                 "jlog ssh": "journalctl -u ssh -n 100 -f"}
        for command, want in cases.items():
            with self.subTest(command=command):
                self.assertEqual(bash(command, str(tools)).stdout.strip(), want)

    def test_gsync_rebases_onto_the_default_branch_of_origin_and_gpop_restores(self):
        base = TMP / "gsync"
        identity = dict(os.environ, GIT_AUTHOR_NAME="t", GIT_AUTHOR_EMAIL="t@example.com", GIT_COMMITTER_NAME="t", GIT_COMMITTER_EMAIL="t@example.com")

        def git(*args, cwd):
            return subprocess.run(["git", *args], cwd=cwd, text=True, capture_output=True, check=True, env=identity).stdout.strip()

        def commit(repo, name):
            (repo / name).write_text(name)
            git("add", "-A", cwd=repo)
            git("commit", "-qm", name, cwd=repo)

        base.mkdir()
        git("init", "-q", "--bare", "-b", "trunk", "origin.git", cwd=base)  # not `main`: the default branch is read, not assumed
        git("clone", "-q", "origin.git", "seed", cwd=base)
        git("switch", "-qc", "trunk", cwd=base / "seed")
        commit(base / "seed", "c1")
        git("push", "-q", "origin", "trunk", cwd=base / "seed")
        git("clone", "-q", "origin.git", "work", cwd=base)
        work = base / "work"
        git("switch", "-qc", "feat", cwd=work)
        commit(work, "f1")
        commit(base / "seed", "c2")
        git("push", "-q", "origin", "trunk", cwd=base / "seed")
        (work / "f1").write_text("edited, not committed")  # autostash keeps it
        r = subprocess.run(["bash", "-c", f'eval "$(python3 {PY} init bash)"\ncd "{work}" && gsync && gstash later >/dev/null && git status --short | wc -l && gpop >/dev/null'],
                           text=True, capture_output=True, env=identity)
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertEqual(git("log", "--format=%s", cwd=work).splitlines(), ["f1", "c2", "c1"])
        self.assertEqual(r.stdout.strip().splitlines()[-1], "0")                    # gstash left a clean tree …
        self.assertEqual((work / "f1").read_text(), "edited, not committed")       # … and gpop brought the edit back

    def test_dsave_names_the_archive_and_reports_a_failed_save(self):
        tools, out = TMP / "docker-tools", TMP / "images"
        out.mkdir()
        fake_tool(tools, "docker", '[ -z "$FAIL" ] || exit 1\ncase "$1" in save) printf "image:%s" "$2" > "$4";; load) echo "docker $*";; esac')
        r = bash(f'cd "{out}" && dsave reg.local/team/app:1.2 >/dev/null && gunzip -c reg.local_team_app_1.2.tar.gz && dsave x:y "my file.tar.gz" >/dev/null && ls', str(tools))
        self.assertEqual(r.stdout.splitlines(), ["image:reg.local/team/app:1.2my file.tar.gz", "reg.local_team_app_1.2.tar.gz"], r.stderr)
        r = bash(f'cd "{out}" && FAIL=1 dsave bad:1; echo "rc=$?"; ls', str(tools))
        self.assertIn("rc=1", r.stdout)
        self.assertNotIn("bad_1", r.stdout)                                         # a failed save leaves no archive that looks complete
        self.assertEqual(bash('dload "a b.tar.gz"', str(tools)).stdout.strip(), "docker load -i a b.tar.gz")

    def test_ghchecks_and_ghrerun_ask_gh_for_this_branch(self):
        tools, repo, log = TMP / "gh-tools", TMP / "gh repo", TMP / "gh.log"
        fake_tool(tools, "gh", f'echo "$*" >> "{log}"\nif [ "$1 $2" = "run list" ]; then echo 777; fi')
        repo.mkdir()
        subprocess.run(["git", "init", "-q", "-b", "feat/x", str(repo)], check=True)
        r = bash(f'cd "{repo}" && ghchecks 12 && ghrerun', str(tools))
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertEqual(log.read_text().splitlines(), ["pr checks 12", "run list --branch feat/x --limit 1 --json databaseId -q .[0].databaseId", "run rerun 777 --failed"])


class TestInterop(unittest.TestCase):
    def test_call_rejects_private(self):
        for name in ("_forge", "main", "nope"):
            with self.assertRaises(SystemExit):
                olnm.call(name)

    def test_cli_call_json(self):
        result = run_cli(PY, "call", "like", '["uvtets"]')
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(result.json()[0], "uvtest")

    def test_node_and_bun_run(self):
        js = 'const {execFileSync}=require("child_process");process.stdout.write(execFileSync("python3",[process.argv[1],"run","calc","6*7"]).toString())'
        node = fleet_check.node()
        if node:
            with self.subTest("node"):
                result = run_node("-e", js, PY, node=node)
                self.assertEqual(result.returncode, 0, result.stderr)
                self.assertEqual(result.stdout.strip(), "42")
        elif shutil.which("node"):
            self.skipTest("Node 26+ unavailable")
        if shutil.which("bun"):
            with self.subTest("bun"):
                self.assertEqual(subprocess.run(["bun", "-e", js, PY], text=True, capture_output=True, check=True).stdout.strip(), "42")


# ─── 🩺 doctor: runtimes and old shell settings, without changing anything ───

class DoctorMigrationTest(unittest.TestCase):
    def test_reports_running_and_uv_managed_python(self):
        with tempfile.TemporaryDirectory() as tmp:
            home = Path(tmp)
            uv = home / 'uv'
            uv.write_text('#!/bin/sh\nif [ "$1 $2" = "python list" ]; then printf "cpython-3.12.7 /managed/python\\n"; fi\n')
            uv.chmod(0o755)
            node = home / 'node'
            node.write_text('#!/bin/sh\nprintf "v26.0.0\\n"\n')
            node.chmod(0o755)
            env = dict(os.environ, HOME=tmp, PATH=tmp, OLNM_HOME=str(home / 'state'), DIAL_FILE=str(home / 'dial'))
            result = run_cli(PY, 'doctor', env=env, timeout=15)
            self.assertEqual(result.returncode, 0, result.stderr)
            self.assertIn('Python running olnm: ' + sys.version.split()[0], result.stdout)
            self.assertIn('python3 on PATH: not found', result.stdout)
            self.assertIn('cpython-3.12.7 /managed/python', result.stdout)
            self.assertIn('node: v26.0.0 (' + str(node) + ')', result.stdout)
            self.assertIn('bun: not found on PATH', result.stdout)

    def test_uv_tool_registration_changes_guidance(self):
        with tempfile.TemporaryDirectory() as tmp:
            home = Path(tmp)
            uv = home / 'uv'
            uv.write_text('#!/bin/sh\nprintf "one-launch-numerous-modules v0.1.0\\n"\n')
            uv.chmod(0o755)
            env = dict(os.environ, HOME=tmp, PATH=tmp, OLNM_HOME=str(home / 'state'),
                       DIAL_FILE=str(home / 'dial'))
            result = run_cli(PY, 'doctor', env=env, timeout=15)
            self.assertEqual(result.returncode, 0, result.stderr)
            self.assertIn('uv tool upgrade one-launch-numerous-modules', result.stdout)
            self.assertNotIn('uv tool install --force', result.stdout)

    def test_detects_old_settings_without_disclosure_or_changes(self):
        with tempfile.TemporaryDirectory() as tmp:
            home = Path(tmp)
            startup = home / '.bashrc'
            original = '# olnm comment\nexport OLNM_URL=secret-value\neval "$(python3 ~/.olnm.py init)"\n'
            startup.write_text(original)
            (home / '.olnm.py').write_text('old file')
            env = dict(os.environ, HOME=tmp, OLNM_HOME=str(home / 'state'),
                       DIAL_FILE=str(home / 'dial'), OLNM_URL='another-secret')
            result = run_cli(PY, 'doctor', env=env, timeout=15)
            self.assertEqual(result.returncode, 0, result.stderr)
            self.assertIn('.bashrc:2', result.stdout)
            self.assertIn('.bashrc:3', result.stdout)
            self.assertNotIn('.bashrc:1 ', result.stdout)
            self.assertIn('OLNM_URL', result.stdout)
            self.assertIn('.olnm.py', result.stdout)
            self.assertNotIn('secret-value', result.stdout)
            self.assertNotIn('another-secret', result.stdout)
            self.assertEqual(startup.read_text(), original)
            self.assertTrue((home / '.olnm.py').exists())


class TestRustSubcommand(unittest.TestCase):
    def test_rust_help_and_unknown_subcommand(self):
        help_res = run_cli(PY, "rust", "--help", timeout=15)
        self.assertEqual(help_res.returncode, 0, help_res.stderr)
        for sub in ("build", "install", "deploy", "check", "test", "vendor", "clean", "adapter"):
            self.assertIn(sub, help_res.stdout)
        bad = run_cli(PY, "rust", "nope", timeout=15)
        self.assertEqual(bad.returncode, 2)

    def test_rust_adapter_delegates_to_makimono_rust_adapter(self):
        with tempfile.TemporaryDirectory() as tmp:
            work = Path(tmp)
            bin_dir = work / "fakebin"
            bin_dir.mkdir()
            uv = bin_dir / "uv"
            uv.write_text(
                "#!/bin/sh\n"
                "printf '%s\\n' \"$@\"\n"
                "exit \"${FAKE_UV_EXIT:-0}\"\n",
                encoding="utf-8",
            )
            uv.chmod(0o755)
            env = dict(os.environ, PATH=f"{bin_dir}:{os.environ['PATH']}", FAKE_UV_EXIT="3")
            env.pop("OLNM_CHECKOUTS", None)
            res = subprocess.run(
                [sys.executable, PY, "rust", "adapter", "guide", "--json"],
                cwd=work, env=env, text=True, capture_output=True, timeout=15,
            )
            self.assertEqual(res.returncode, 3, res.stderr)
            self.assertEqual(
                res.stdout.splitlines(),
                [
                    "tool", "run", "--from",
                    "git+https://github.com/myon-bioinformatics/MAKIMONO.git@"
                    + olnm._STDLIB_TOOLS["makimono"]["commit"],
                    "makimono-rust-adapter", "guide", "--json",
                ],
            )

    def test_rust_deploy_and_build_with_fake_cargo(self):
        with tempfile.TemporaryDirectory() as tmp:
            work = Path(tmp)
            bin_dir = work / "fakebin"
            dest_dir = work / "deployed"
            rel_dir = work / "target" / "release"
            bin_dir.mkdir()
            rel_dir.mkdir(parents=True)
            app = rel_dir / "mycli"
            app.write_text("#!/bin/sh\necho ok\n", encoding="utf-8")
            app.chmod(0o755)
            (rel_dir / "libfoo.so").write_text("so", encoding="utf-8")
            (rel_dir / "libfoo.so").chmod(0o755)
            cargo = bin_dir / "cargo"
            cargo.write_text("#!/bin/sh\nprintf 'CARGO:%s\\n' \"$*\"\n", encoding="utf-8")
            cargo.chmod(0o755)
            env = dict(os.environ, PATH=f"{bin_dir}:{os.environ['PATH']}")

            res = subprocess.run(
                [sys.executable, PY, "rust", "deploy", str(dest_dir), "--locked"],
                cwd=work, env=env, text=True, capture_output=True, timeout=15,
            )
            self.assertEqual(res.returncode, 0, res.stderr)
            self.assertIn("CARGO:build --release --locked", res.stdout)
            self.assertTrue((dest_dir / "mycli").is_file())
            self.assertFalse((dest_dir / "libfoo.so").exists())

            chk = subprocess.run(
                [sys.executable, PY, "rust", "check", "--all-targets"],
                cwd=work, env=env, text=True, capture_output=True, timeout=15,
            )
            self.assertEqual(chk.returncode, 0, chk.stderr)
            self.assertIn("CARGO:check --all-targets", chk.stdout)


if __name__ == "__main__":
    unittest.main()
