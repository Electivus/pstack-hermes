"""Prints, for each delegation section on stdin, the child that Hermes's default backend builds from it: provider,
model and fallback chain. tests/test_roles_cli.py runs it with the Python that hosts Hermes, named by
PSTACK_HERMES_PYTHON, to check its branch table against Hermes's own functions. It makes no model call.

Usage: PSTACK_HERMES_PYTHON=<python> python3 -m unittest discover -s tests -k HermesPinBranches"""
import json
import sys

from run_agent import AIAgent
from tools.delegate_tool_config import _resolve_child_runtime, _resolve_delegation_credentials

SESSION = json.loads(sys.argv[1])


class Parent:
    provider, model, base_url = SESSION["provider"], SESSION["model"], SESSION["base_url"]
    requested_provider = provider
    api_mode = "chat_completions"
    request_overrides = None
    reasoning_config = None
    acp_command, acp_args = None, []
    _fallback_chain = [{"provider": "nous", "model": "parent-fallback"}]


children = []
for cfg in json.load(sys.stdin):
    creds = _resolve_delegation_credentials(cfg, Parent())
    kwargs = _resolve_child_runtime(
        Parent(), cfg, "parent-key", model=creds["model"], override_provider=creds["provider"],
        override_base_url=creds["base_url"], override_api_key=creds["api_key"], override_api_mode=creds["api_mode"],
        override_acp_command=creds.get("command"), override_acp_args=creds.get("args"))
    child = AIAgent(model=kwargs["model"], provider=kwargs["provider"], base_url=kwargs["base_url"],
                    api_key=kwargs["api_key"] or "x", api_mode=kwargs["api_mode"], quiet_mode=True,
                    skip_context_files=True, skip_memory=True)
    children.append({"provider": child.provider, "model": child.model, "fallback_chain": kwargs["fallback_model"]})
print(json.dumps(children))
