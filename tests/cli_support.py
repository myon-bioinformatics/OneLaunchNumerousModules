"""Load the pinned CLI tools used by the unittest suite."""
import importlib.util
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]


def load_vendored(name, relpath):
    """Load a vendored file by path under a repo-unique name (cli_args README: Loading a vendored copy)."""
    if name not in sys.modules:
        spec = importlib.util.spec_from_file_location(name, ROOT / relpath)
        module = importlib.util.module_from_spec(spec)
        sys.modules[name] = module
        spec.loader.exec_module(module)
    return sys.modules[name]


cli_args = load_vendored("onelaunchnumerousmodules_cli_args", "vendor/cli_args.py")
fleet_check = load_vendored("onelaunchnumerousmodules_fleet_check", "vendor/fleet_check.py")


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
