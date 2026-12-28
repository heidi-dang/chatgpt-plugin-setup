"""Render a new private MCP environment without printing credentials."""
import argparse
import os
import re
import secrets
import stat


def render(source: str, destination: str, backend_port: int = 8000, mcp_port: int = 8787) -> None:
    if any(type(port) is not int or not 1024 <= port <= 65535 for port in (backend_port, mcp_port)) or backend_port == mcp_port:
        raise ValueError("Invalid host port allocation")
    fd = os.open(source, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK)
    with os.fdopen(fd) as stream:
        info = os.fstat(stream.fileno())
        if (not stat.S_ISREG(info.st_mode) or info.st_uid != os.geteuid()
                or info.st_nlink != 1 or info.st_mode & 0o077):
            raise ValueError("Unsafe backend credential file")
        match = re.fullmatch(r"CPTR_API_TOKEN=([A-Za-z0-9_-]{64})\n", stream.read(256))
        if not match:
            raise ValueError("Invalid backend credential")
    values = {
        "NODE_ENV": "production",
        "CPTR_TRANSPORT": "openai-tunnel",
        "HOST": "127.0.0.1",
        "PORT": str(mcp_port),
        "CPTR_BASE_URL": f"http://127.0.0.1:{backend_port}",
        "CPTR_API_TOKEN": match.group(1),
        "MCP_ACCESS_TOKEN": secrets.token_urlsafe(48),
        "CPTR_LIVE_TICKET_SECRET": secrets.token_urlsafe(48),
        "CPTR_LIVE_TICKET_DB": "/var/lib/cptr/mcp/live-ticket.sqlite",
        "MCP_ALLOWED_ORIGINS": "https://chatgpt.com",
        "CPTR_MCP_TOOL_SURFACE": "compact",
    }
    fd = os.open(destination, os.O_WRONLY | os.O_CREAT | os.O_EXCL | os.O_NOFOLLOW, 0o600)
    with os.fdopen(fd, "w") as stream:
        os.fchmod(stream.fileno(), 0o600)
        stream.writelines(f"{key}={value}\n" for key, value in values.items())
        stream.flush()
        os.fsync(stream.fileno())


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("source")
    parser.add_argument("destination")
    parser.add_argument("backend_port", nargs="?", type=int, default=8000)
    parser.add_argument("mcp_port", nargs="?", type=int, default=8787)
    args = parser.parse_args()
    render(args.source, args.destination, args.backend_port, args.mcp_port)
