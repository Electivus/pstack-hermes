from __future__ import annotations

import atexit
import contextlib
import importlib.util
import os
import shutil
import subprocess
import sys
import tempfile
import types
from pathlib import Path
from unittest import mock

ROOT = Path(__file__).resolve().parent.parent

_fake_homes = [Path(tempfile.mkdtemp(prefix="pstack-test-home-")).resolve()]
atexit.register(shutil.rmtree, _fake_homes[0], True)
_fake_hermes_constants = types.ModuleType("hermes_constants")
_fake_hermes_constants.__dict__.update(get_hermes_home=lambda: _fake_homes[-1])
sys.modules["hermes_constants"] = _fake_hermes_constants


@contextlib.contextmanager
def hermes_home(path: Path):
    _fake_homes.append(Path(path))
    try:
        yield Path(path)
    finally:
        _fake_homes.pop()


class GatewayStub:
    def __init__(self):
        self.answer: object = None
        self.error: Exception | None = None
        self.calls = 0

    def __call__(self):
        self.calls += 1
        if self.error is not None:
            raise self.error
        return self.answer


HERMES_RELOAD = GatewayStub()
_activation = types.ModuleType("hermes_cli.plugins_activation")
_activation.__dict__.update(reload_running_gateway=HERMES_RELOAD)
sys.modules["hermes_cli.plugins_activation"] = _activation


def load_plugin(*, real_gateway_seam: bool = False):
    spec = importlib.util.spec_from_file_location(
        "pstack_plugin_under_test", ROOT / "__init__.py", submodule_search_locations=[str(ROOT)])
    assert spec is not None and spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    sys.modules[spec.name] = module
    spec.loader.exec_module(module)
    if not real_gateway_seam:
        setattr(module, "_reload_gateway", GatewayStub())
    return module


@contextlib.contextmanager
def hermes_config(config: dict, written: dict | None = None):
    """Stands in for hermes_cli.config. load_config_readonly() returns `config`, the merged view delegate_task reads,
    and read_user_config_raw() returns `written`, config.yaml as written (by default the same)."""
    module = types.ModuleType("hermes_cli.config")
    module.__dict__.update(load_config_readonly=lambda: config,
                           read_user_config_raw=lambda config_path=None: config if written is None else written)
    package = types.ModuleType("hermes_cli")
    package.__dict__.update(config=module)
    with mock.patch.dict(sys.modules, {"hermes_cli": package, "hermes_cli.config": module}):
        yield


class Git:
    """`git rebase -x` in a linked worktree exports GIT_DIR, which would send these commands to that
    worktree's repository."""

    def __init__(self, tmp: Path):
        (tmp / "gitconfig").write_text(
            "[user]\n\tname = Operator\n\temail = operator@example.com\n[init]\n\tdefaultBranch = main\n", encoding="utf-8")
        self.env = {k: v for k, v in os.environ.items() if not k.startswith("GIT_")}
        self.env.update(GIT_CONFIG_GLOBAL=str(tmp / "gitconfig"), GIT_CONFIG_NOSYSTEM="1")

    def __call__(self, where: Path, *args: str, check: bool = True) -> subprocess.CompletedProcess:
        return subprocess.run(["git", "-C", str(where), *args], env=self.env, capture_output=True, text=True, check=check)


def _deep_merge(old, new):
    if not (isinstance(old, dict) and isinstance(new, dict)):
        return new
    return {**old, **{key: _deep_merge(old.get(key), value) for key, value in new.items()}}


class FakeCtx:
    def __init__(self, config: dict, plugins: tuple[str, ...] = ()):
        self.config = config
        self.plugins = plugins
        self.skills: dict[str, dict] = {}
        self.sections: dict[str, str] = {}
        self.cli: list[str] = []
        self.commands: list[str] = []
        self.blueprints: list[str] = []

    def get_config(self, key, default=None):
        return self.config.get(key, default)

    def set_config(self, key, value):
        """Merges the way Hermes's plugin settings writer does: a mapping merges into the stored mapping key by
        key, and any other value replaces what was there."""
        self.config[key] = _deep_merge(self.config.get(key), value)

    def has_plugin(self, plugin_id: str) -> bool:
        return plugin_id in self.plugins

    def register_skill(self, name, path, description="", frontmatter=None):
        self.skills[name] = frontmatter or {}

    def register_system_prompt_section(self, key, text, max_chars=None):
        self.sections[key] = text

    def register_cli_command(self, name, help, setup_fn, handler_fn, description=""):
        self.cli.append(name)
        self.setup_fn, self.handler_fn = setup_fn, handler_fn

    def register_command(self, name, handler, description=""):
        self.commands.append(name)
        self.slash = handler

    def register_automation_blueprint(self, key, **kwargs):
        self.blueprints.append(key)
