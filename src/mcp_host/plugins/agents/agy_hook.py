"""Antigravity PreToolUse hook. Usage: python agy_hook.py <hook_url> <token_file>  (hook JSON on stdin).

Stdlib only. Forwards agy's payload to the MCP host and prints {"decision", "reason"} for agy.
Any failure answers deny and exits 0, so a broken host can never let a call through.
"""
import json
import sys
import urllib.request


def main(argv):
    try:
        url, token_file = argv[1], argv[2]
        payload = sys.stdin.buffer.read()
        with open(token_file, encoding="utf-8") as fh:
            token = fh.read().strip()
        request = urllib.request.Request(
            url, data=payload, method="POST",
            headers={"Content-Type": "application/json", "X-Approval-Token": token},
        )
        opener = urllib.request.build_opener(urllib.request.ProxyHandler({}))  # localhost: never via a proxy
        with opener.open(request, timeout=25) as resp:
            data = json.loads(resp.read().decode("utf-8"))
        decision = data.get("decision", "deny")
        if decision == "ask":
            decision = "force_ask"
        if decision not in ("allow", "deny", "force_ask"):
            decision = "deny"
        out = {"decision": decision, "reason": str(data.get("reason", ""))}
    except Exception as exc:  # noqa: BLE001
        out = {"decision": "deny", "reason": f"MCP host hook failed: {type(exc).__name__}: {exc}"}
    sys.stdout.write(json.dumps(out))
    sys.stdout.flush()
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv))
