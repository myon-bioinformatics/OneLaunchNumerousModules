"""Load the pinned CLI tools used by the unittest suite."""
import os
import runpy
import sys
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
_source = ROOT / "vendor/cli_args.py"
_load = getattr(sys.modules.get("onelaunchnumerousmodules_cli_args"), "load_vendored", None) or runpy.run_path(str(_source))["load_vendored"]
cli_args = _load("onelaunchnumerousmodules_cli_args", _source)  # vendored cli_args loads and source-checks itself (its README bootstrap)
fleet_check = cli_args.load_vendored("onelaunchnumerousmodules_fleet_check", ROOT / "vendor/fleet_check.py")


def utf8_child_env(env):
    """Copy env and pin PYTHONIOENCODING=utf-8, replacing any other spelling of that key.

    run_cli decodes stdout and stderr as UTF-8. The inherited environment keeps the parent's locale.
    """
    child = dict(env)
    for key in list(child):
        if key.upper() == "PYTHONIOENCODING":
            del child[key]
    child["PYTHONIOENCODING"] = "utf-8"
    return child


def scratch_olnm(case, prefix, **env):
    """(work, env) for one test: a scratch directory removed by case.addCleanup, and os.environ with olnm's
    state kept inside it (OLNM_HOME=work/state, DIAL_FILE=work/dial, GIT_CONFIG_GLOBAL=work/gitconfig), then ENV."""
    tmp = tempfile.TemporaryDirectory(prefix=prefix)
    case.addCleanup(tmp.cleanup)
    work = Path(tmp.name)
    return work, {**os.environ, "OLNM_HOME": str(work / "state"), "DIAL_FILE": str(work / "dial"),
                  "GIT_CONFIG_GLOBAL": str(work / "gitconfig"), **env}
