# MCP Tool Call Debugging Skill

Use this skill when model-initiated tool calls fail, return empty data unexpectedly, or use wrong argument names.

This repository already has strong plugin patterns and schema generation. This guide helps you diagnose failures quickly and fix root causes.

---

## 1) Fast Triage Checklist

- [ ] Confirm plugin is loaded: `python -m mcp_host plugins`
- [ ] Inspect live tool schema via MCP `tools/list`
- [ ] Compare model-sent arguments with schema properties exactly
- [ ] Reproduce using direct `tools/call` from a Python one-liner
- [ ] Classify error type (schema mismatch, validation error, remote API failure, parsing issue)
- [ ] Patch code + tests + docs
- [ ] Re-run tests and smoke checks

---

## 2) Common Failure Modes and Fixes

### A. Wrong argument names from model

Symptoms:

- `Invalid tool arguments: ... unexpected keyword argument ...`

Root cause:

- Model used names that do not match handler signature.

Fix:

1. Verify signature in plugin handler.
2. Verify schema from `tools/list` (`inputSchema.properties`).
3. Ensure `src/mcp_host/schema_utils.py` correctly maps required/optional args.
4. Add/adjust tests in `tests/test_schema_utils.py` and plugin tests.

---

### B. Optional parameter treated as required

Symptoms:

- Model says field is required when it should be optional.

Root cause:

- Signature/schema mismatch (missing default or optional type handling bug).

Fix:

- Use optional with default in handler signatures, e.g. `train_id: str | None = None`.
- Ensure schema logic handles `X | None` as optional.
- Add schema regression test.

---

### C. String `"null"` instead of JSON `null`

Symptoms:

- Tool returns empty result when optional filter should be disabled.
- Example: `{"train_id":"null"}` returns no trains.

Root cause:

- Some model/tool stacks serialize null as string.

Fix:

- Normalize known nullable string inputs in service/plugin layer.
- Example: convert `"null"` -> `None` before building API query.
- Add test to lock behavior.

---

### D. Remote API errors (403/429/5xx)

Symptoms:

- MCP `-32000` server error wrapping HTTP failure.

Root cause:

- Upstream API restrictions, auth/headers issues, or temporary outage.

Fix:

- Add robust fetch layer:
  - explicit `User-Agent` and `Accept` headers,
  - retries/fallback strategy where appropriate,
  - clear wrapped error messages.
- Add tests with monkeypatched `urlopen` failure scenarios.

---

### E. Empty payload due to strict parsing assumptions

Symptoms:

- API returns data but parser yields empty list/partial fields.

Root cause:

- Parser requires fields that are sometimes missing/renamed.

Fix:

- Make parser tolerant for optional fields.
- Validate minimal required fields only.
- Add fixture-like tests for alternate payload shapes.

---

## 3) Standard Debug Workflow

1. **Reproduce with MCP path (not direct function call only)**
   - Build host, register plugin, run `StdioMCPServer.process_message` for `tools/call`.
2. **Inspect schema first**
   - Call `tools/list` and check `inputSchema` for the target tool.
3. **Compare with model call args**
   - Ensure exact name/type alignment.
4. **Trace into plugin/service/parser layers**
   - plugin: argument validation/normalization
   - service: HTTP request, query params, headers
   - parser: robust extraction
5. **Patch and lock behavior with tests**
   - at least one regression test for the failure mode.

---

## 4) Minimal Reproduction Snippets

### Inspect tool schema quickly

```powershell
python -c "from mcp_host.host import MCPHost; from mcp_host.stdio_server import StdioMCPServer; from mcp_host.plugins.miami_metromover.plugin import get_plugin; import json; h=MCPHost(version='0.1.0'); h.register_plugin(get_plugin()); s=StdioMCPServer(h); r=s.process_message({'jsonrpc':'2.0','id':1,'method':'tools/list','params':{}}); tools={t['name']:t for t in r['result']['tools']}; print(json.dumps(tools['miami_metromover.get_trains']['inputSchema'], indent=2))"
```

### Reproduce model call directly

```powershell
python -c "from mcp_host.host import MCPHost; from mcp_host.stdio_server import StdioMCPServer; from mcp_host.plugins.miami_metromover.plugin import get_plugin; h=MCPHost(version='0.1.0'); h.register_plugin(get_plugin()); s=StdioMCPServer(h); r=s.process_message({'jsonrpc':'2.0','id':1,'method':'tools/call','params':{'name':'miami_metromover.get_trains','arguments':{'train_id':'null'}}}); print(r)"
```

---

## 5) Required Test Updates Per Bugfix

When fixing tool-call issues, add or update tests for:

- schema exposure (`tools/list`) for affected tool,
- plugin/service behavior for bad inputs,
- regression case that failed in model usage.

Typical files:

- `tests/test_schema_utils.py`
- `tests/test_<plugin>_plugin.py`
- `tests/test_<plugin>_service.py`

---

## 6) Documentation Update Rules

If a fix changes expected arguments or behavior, update `README.md`:

- tool name list,
- example arguments,
- any special notes (e.g., nullable normalization, limits, defaults).

---

## 7) Done Checklist (Tool-Call Reliability)

- [ ] Repro case captured and understood
- [ ] Root cause fixed in correct layer
- [ ] Regression tests added
- [ ] `python -m pytest -q` passes
- [ ] `tools/list` shows correct `inputSchema`
- [ ] At least one MCP `tools/call` smoke test succeeds
- [ ] README updated if argument/behavior changed

