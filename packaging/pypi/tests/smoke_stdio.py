"""Exercise the installed wheel's MCP handshake using only stdio."""

import json
import subprocess
import sys


REQUESTS = [
    {
        "jsonrpc": "2.0",
        "id": 1,
        "method": "initialize",
        "params": {
            "protocolVersion": "2025-03-26",
            "capabilities": {},
            "clientInfo": {"name": "package-smoke", "version": "1"},
        },
    },
    {"jsonrpc": "2.0", "id": 2, "method": "tools/list", "params": {}},
]


def main() -> None:
    payload = "".join(json.dumps(request) + "\n" for request in REQUESTS)
    completed = subprocess.run(
        [sys.executable, "-m", "marketmirror.cli"],
        input=payload,
        text=True,
        capture_output=True,
        timeout=20,
        check=True,
    )
    replies = [json.loads(line) for line in completed.stdout.splitlines() if line]
    by_id = {reply.get("id"): reply for reply in replies}
    assert by_id[1]["result"]["protocolVersion"] == "2025-03-26"
    tools = by_id[2]["result"]["tools"]
    assert tools and all(tool.get("name") for tool in tools)


if __name__ == "__main__":
    main()
