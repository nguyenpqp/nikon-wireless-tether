"""Stands in for the tailscale CLI in tests: python fake_tailscale.py <state.json> <tailscale args>."""

import json
import os
import sys
from pathlib import Path

state_path = Path(sys.argv[1])
args = sys.argv[2:]
state = json.loads(state_path.read_text())
state.setdefault("calls", []).append(args)


def save():
    # The program's own background thread may run this beside a request, so a reader never sees half a file.
    partial = state_path.with_name(state_path.name + f".{os.getpid()}")
    partial.write_text(json.dumps(state))
    os.replace(partial, state_path)


def host() -> str:
    return state["status"]["Self"]["DNSName"].rstrip(".")


if state.get("fail"):
    save()
    print(state["fail"], file=sys.stderr)
    sys.exit(1)
if args == ["status", "--json", "--peers=false"]:
    print(json.dumps(state["status"]))
elif args == ["funnel", "status", "--json"]:
    print(json.dumps(state.get("serve", {})))
elif args[:4] == ["funnel", "--bg", "--yes", "--https=443"] and len(args) == 5 and args[4].isdigit():
    hostport = f"{host()}:443"
    state["serve"] = {
        "TCP": {"443": {"HTTPS": True}},
        "Web": {hostport: {"Handlers": {"/": {"Proxy": f"http://127.0.0.1:{args[4]}"}}}},
        "AllowFunnel": {hostport: True},
    }
    print(f"Available on the internet:\n\nhttps://{host()}/\n|-- proxy http://127.0.0.1:{args[4]}")
elif args == ["funnel", "--https=443", "--yes", "off"]:
    state["serve"] = {}
else:
    save()
    print(f"fake tailscale: unexpected arguments {args}", file=sys.stderr)
    sys.exit(2)
save()
