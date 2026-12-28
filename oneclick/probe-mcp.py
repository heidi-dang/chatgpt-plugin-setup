#!/usr/bin/env python3
"""Local authenticated MCP protocol probe; never print credentials or tool results."""
import json
import sys
import urllib.request
import urllib.error
from pathlib import Path

class NoRedirect(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        raise ValueError("MCP redirect refused")


def probe(env_path):
    env = dict(line.split("=", 1) for line in Path(env_path).read_text().splitlines())
    port = int(env["PORT"])
    if not 1024 <= port <= 65535 or env.get("HOST") != "127.0.0.1":
        raise ValueError("Invalid MCP loopback listener")
    url = f"http://127.0.0.1:{port}/mcp"
    headers = {"Content-Type": "application/json", "Accept": "application/json, text/event-stream"}
    opener = urllib.request.build_opener(urllib.request.ProxyHandler({}), NoRedirect())
    def request(method, params, ident=None, authenticated=True):
        payload = {"jsonrpc": "2.0", "method": method, "params": params}
        if ident is not None:
            payload["id"] = ident
        h = dict(headers)
        if authenticated:
            h["Authorization"] = "Bearer " + env["MCP_ACCESS_TOKEN"]
        req = urllib.request.Request(url, json.dumps(payload).encode(), h)
        with opener.open(req, timeout=10) as response:
            session = response.headers.get("Mcp-Session-Id")
            if session:
                headers["Mcp-Session-Id"] = session
            if ident is None:
                return None
            if "text/event-stream" in response.headers.get("Content-Type", ""):
                for line in response:
                    if line.startswith(b"data:"):
                        result = json.loads(line[5:])
                        if result.get("id") == ident:
                            return result
                raise ValueError("Missing MCP response")
            return json.load(response)
    params = {"protocolVersion": "2025-03-26", "capabilities": {}, "clientInfo": {"name": "cptr-readiness", "version": "1"}}
    try:
        request("initialize", params, 1, False)
    except urllib.error.HTTPError as error:
        if error.code not in (401, 403):
            raise
    else:
        raise ValueError("Unauthenticated MCP request accepted")
    initialized = request("initialize", params, 2)
    headers["MCP-Protocol-Version"] = initialized["result"]["protocolVersion"]
    request("notifications/initialized", {})
    tools = request("tools/list", {}, 3)["result"]["tools"]
    if not tools or not all(isinstance(tool.get("name"), str) for tool in tools):
        raise ValueError("Invalid or empty MCP catalog")
    print("Authenticated MCP discovery passed")

def main():
    try:
        probe(sys.argv[1])
    except urllib.error.HTTPError as error:
        print(f"MCP readiness failed: HTTP status {error.code}", file=sys.stderr)
        raise SystemExit(75 if error.code in (502, 503, 504) else 65)
    except (TimeoutError, urllib.error.URLError):
        print("MCP readiness failed: transport unavailable or timed out", file=sys.stderr)
        raise SystemExit(75)
    except (ValueError, KeyError, TypeError):
        print("MCP readiness failed: invalid protocol response or configuration", file=sys.stderr)
        raise SystemExit(65)
    except Exception:
        print("MCP readiness failed; inspect protected service diagnostics", file=sys.stderr)
        raise SystemExit(65)

if __name__ == "__main__":
    main()
