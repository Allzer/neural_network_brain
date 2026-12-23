#!/usr/bin/env python3
"""Raw JSON-RPC stdio probe for a Hermes MCP server (reproduces Hermes' stripped env).

Usage: python3 mcp_probe.py '[ ["tool_name", {"arg": 1}], ... ]' [server_command]
Default server_command: /home/denis/.hermes/profiles/glupi/mcp/kde_desktop/run.sh
Must be run with a python that has the `mcp` package (the Hermes install venv python3).
"""
import json
import os
import subprocess
import sys
import time

DEFAULT_RUN = "/home/denis/.hermes/profiles/glupi/mcp/kde_desktop/run.sh"


def main():
    calls = json.loads(sys.argv[1]) if len(sys.argv) > 1 else []
    run = sys.argv[2] if len(sys.argv) > 2 else DEFAULT_RUN
    env = {k: os.environ[k] for k in ("PATH", "HOME", "USER") if k in os.environ}
    env.update({"LANG": "C.UTF-8", "TERM": "dumb", "SHELL": "/bin/bash"})
    p = subprocess.Popen([run], stdin=subprocess.PIPE, stdout=subprocess.PIPE,
                         stderr=subprocess.PIPE, text=True, bufsize=1, env=env)

    def send(obj):
        p.stdin.write(json.dumps(obj) + "\n")
        p.stdin.flush()

    def recv(want_id, timeout=120):
        deadline = time.time() + timeout
        while time.time() < deadline:
            line = p.stdout.readline()
            if not line:
                raise SystemExit("server closed stdout; stderr:\n" + p.stderr.read())
            try:
                msg = json.loads(line)
            except Exception:
                continue
            if msg.get("id") == want_id:
                return msg
        raise SystemExit(f"timeout waiting for id {want_id}")

    send({"jsonrpc": "2.0", "id": 1, "method": "initialize", "params": {
        "protocolVersion": "2025-06-18", "capabilities": {},
        "clientInfo": {"name": "probe", "version": "0"}}})
    recv(1, 30)
    send({"jsonrpc": "2.0", "method": "notifications/initialized"})
    send({"jsonrpc": "2.0", "id": 2, "method": "tools/list"})
    tl = recv(2, 30)
    print("TOOLS:", [t["name"] for t in tl.get("result", {}).get("tools", [])])
    rid = 10
    for name, args in calls:
        rid += 1
        send({"jsonrpc": "2.0", "id": rid, "method": "tools/call",
              "params": {"name": name, "arguments": args}})
        res = recv(rid, 180)
        print(f"\n=== {name}({json.dumps(args, ensure_ascii=False)}) ===")
        if "error" in res:
            print("PROTOCOL ERROR:", res["error"])
            continue
        for c in res.get("result", {}).get("content", []):
            print(c["text"] if c.get("type") == "text" else f"[non-text: {c.get('type')}]")
    p.stdin.close()
    p.wait(timeout=10)


if __name__ == "__main__":
    main()
