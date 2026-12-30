"""Write the test copy's config from the release's own public base config. No client, person or key is in it."""

import json
import sys
from pathlib import Path

import yaml

MODEL = "gemini-4-neon-high"  # production's name for its main model, so screens and rules match
CLIENT = "philly-ecomm-test"


def build(source: Path) -> dict:
    conf = yaml.safe_load((source / "deploy/momentum/workspace.config.yaml").read_text())
    conf["config_version"] = yaml.safe_load((source / "config.example.yaml").read_text())["config_version"]
    conf["models"] = [
        {
            "name": MODEL,
            "display_name": "Test copy AI",
            "use": "langchain_openai:ChatOpenAI",
            "model": "gemini-4-neon-xhigh",
            "api_key": "$MOMOBOT_NEON_BRIDGE_TOKEN",
            "base_url": "http://ai:8145/v1",
            "admission_route": "local",
            "max_tokens": 32768,
            "timeout": 300,
            "stream_chunk_timeout": 300,
            "max_retries": 1,
            "supports_vision": True,
            "supports_thinking": True,
            "supports_reasoning_effort": False,
            "context_window": 1048576,
        }
    ]
    # As in production, every customer chat runs in its own container. One at a time here, to stay under the ceiling.
    conf["sandbox"].update(replicas=1, idle_timeout=300)
    conf["input_polish"]["model_name"] = MODEL
    conf["memory"]["model_name"] = MODEL
    conf["verification"].update(judge_enabled=True, judge_model_name=MODEL)
    conf["scheduler"]["enabled"] = True
    conf["auth"] = {"local": {"allow_registration": False}}
    staff = {"models": {"allow": [MODEL]}, "routes": {"deny": ["fleet:work"]}}
    client = {
        "models": {"allow": [MODEL]},
        "tools": {"allow": ["web_search", "web_fetch", "read_file", "write_file", "present_files", "ask_clarification", "view_image", "task", "tool_search"]},
        "routes": {
            "allow": "*",
            "deny": [f"{area}:{act}" for area in ("team", "board", "academy", "approvals", "projects", "clients") for act in ("read", "write")] + ["projects:delete", "clients:delete", "fleet:work"],
        },
        "sandbox": {"allow": "*"},
        "skills": {"allow": []},
    }
    conf["authorization"] = {
        "enabled": True,
        "fail_closed": True,
        "default_role": "service",
        "provider": {"use": "deerflow.authz.rbac:RbacAuthorizationProvider", "config": {"roles": {"admin": {}, "service": {}, "user": staff, "exec": staff, "client": client}}},
    }
    conf["momobot_max"] = {"enabled": True, "model": MODEL, "base_model": MODEL, "staff_model": MODEL, "default_effort": "high", "clients": [CLIENT]}
    return conf


if __name__ == "__main__":
    root = Path(sys.argv[1])
    # Written in place: the running container holds these files by inode.
    (root / "config.yaml").write_text(yaml.safe_dump(build(root / "src"), sort_keys=False))
    if not (root / "extensions_config.json").exists():
        (root / "extensions_config.json").write_text(json.dumps({"mcpServers": {}, "skills": {}}) + "\n")
