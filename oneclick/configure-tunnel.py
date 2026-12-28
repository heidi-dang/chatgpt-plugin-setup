"""Prepare a tunnel profile using protected files, never command-line secrets."""
import getpass
import json
import os
import re
import sys
from pathlib import Path


def configure(bundle, tunnel_id, runtime_key):
    bundle = Path(bundle).resolve(strict=True)
    if not re.fullmatch(r"tunnel_(?:[a-zA-Z0-9]{4}_)?[a-f0-9]{32}", tunnel_id):
        raise ValueError("Invalid tunnel identifier")
    if not re.fullmatch(r"sk-[A-Za-z0-9_-]{20,512}", runtime_key) or runtime_key.startswith("sk-admin-"):
        raise ValueError("A restricted runtime key is required")
    env = dict(line.split("=", 1) for line in (bundle / "mcp.env").read_text().splitlines())
    bearer = env["MCP_ACCESS_TOKEN"]
    if not re.fullmatch(r"[A-Za-z0-9_-]{64}", bearer):
        raise ValueError("Invalid MCP bearer")
    port = env.get('PORT', '')
    if not port.isdecimal() or not 1024 <= int(port) <= 65535 or env.get('HOST') != '127.0.0.1':
        raise ValueError('Invalid MCP listener in sealed bundle')
    profile = {
        "config_version": 1,
        "control_plane": {"tunnel_id": tunnel_id, "api_key": "file:" + str(bundle / "runtime.key")},
        "mcp": {"server_urls": [{"channel": "main", "url": f"http://127.0.0.1:{int(port)}/mcp"}],
                "extra_headers": {"Authorization": "file:" + str(bundle / "mcp.header")},
                "discovery_extra_headers": {"Authorization": "file:" + str(bundle / "mcp.header")}},
        "health": {"listen_addr": "127.0.0.1:8788"},
    }
    if not re.fullmatch(r"/[A-Za-z0-9_./-]+", str(bundle)):
        raise ValueError("Unsupported service path")
    unit = f"""[Unit]
Description=CPTR OpenAI Secure MCP Tunnel
Requires=cptr-mcp.service
After=cptr-mcp.service network-online.target
Wants=network-online.target

[Service]
User=cptr
Group=cptr
ExecStart={bundle}/tunnel-client run --profile-file {bundle}/tunnel.yaml
Restart=on-failure
RestartSec=5
UMask=0077
NoNewPrivileges=true
PrivateTmp=true

[Install]
WantedBy=multi-user.target
"""
    created = []
    try:
        for name, value in (("runtime.key", runtime_key), ("mcp.header", "Bearer " + bearer),
                            ("tunnel.yaml", json.dumps(profile, indent=2)), ("units/cptr-tunnel.service", unit)):
            path = bundle / name
            fd = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_EXCL | os.O_NOFOLLOW, 0o600)
            created.append(path)
            with os.fdopen(fd, "w") as stream:
                stream.write(value + "\n")
                stream.flush()
                os.fsync(stream.fileno())
    except BaseException:
        for path in reversed(created):
            path.unlink()
        raise


if __name__ == "__main__":
    if len(sys.argv) != 2 or not sys.stdin.isatty():
        raise SystemExit("Usage: configure-tunnel.py BUNDLE (interactive terminal required)")
    print("Register a tunnel at https://platform.openai.com/settings/organization/tunnels")
    print("Use a runtime key with Tunnels Read and Use, not an administrative key.")
    tunnel_id = input("Tunnel ID: ").strip()
    configure(sys.argv[1], tunnel_id, getpass.getpass("Runtime API key: "))
    print("Profile prepared. Runtime authorization and readiness have not been verified.")
