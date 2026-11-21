#!/usr/bin/env python3
import os
import sys
import json
import threading
import time
import urllib.request
import urllib.error
import re

URL = os.environ.get("MCP_SERVER_URL", "http://127.0.0.1:8000/mcp")

# Global mapping to translate cleaned tool names back to original names
CLEANED_TO_ORIGINAL = {}
STDOUT_LOCK = threading.Lock()


def write_stdout(data_str: str) -> None:
    with STDOUT_LOCK:
        sys.stdout.write(data_str + "\n")
        sys.stdout.flush()


def send_error(req_id, code, message):
    res = {
        "jsonrpc": "2.0",
        "id": req_id,
        "error": {
            "code": code,
            "message": message
        }
    }
    write_stdout(json.dumps(res))


def sse_listener_worker() -> None:
    sse_url = URL + "/sse"
    print(f"Bridge SSE listener connecting to {sse_url}...", file=sys.stderr, flush=True)
    while True:
        try:
            req = urllib.request.Request(sse_url, headers={"Accept": "text/event-stream"})
            with urllib.request.urlopen(req) as response:
                print("Bridge SSE connection established.", file=sys.stderr, flush=True)
                current_event = None
                current_data = []
                while True:
                    line = response.readline()
                    if not line:
                        break
                    line_str = line.decode("utf-8").strip()
                    if not line_str:
                        if current_data or current_event:
                            data_text = "\n".join(current_data)
                            if current_event == "message" or current_event is None:
                                try:
                                    msg = json.loads(data_text)
                                    if isinstance(msg, dict) and "method" in msg and "id" not in msg:
                                        print(f"Bridge forwarding SSE notification: {msg.get('method')}", file=sys.stderr, flush=True)
                                        write_stdout(json.dumps(msg))
                                except Exception as e:
                                    print(f"Bridge error decoding SSE data: {e}", file=sys.stderr, flush=True)
                        current_event = None
                        current_data = []
                        continue

                    if line_str.startswith(":"):
                        continue
                    if line_str.startswith("event:"):
                        current_event = line_str[len("event:"):].strip()
                    elif line_str.startswith("data:"):
                        current_data.append(line_str[len("data:"):].strip())
        except Exception:
            time.sleep(2)


def start_sse_listener() -> None:
    t = threading.Thread(target=sse_listener_worker, daemon=True)
    t.start()


def main():
    if hasattr(sys.stdin, 'reconfigure'):
        sys.stdin.reconfigure(encoding='utf-8')
    if hasattr(sys.stdout, 'reconfigure'):
        sys.stdout.reconfigure(encoding='utf-8')
        
    print("Bridge started, waiting for input...", file=sys.stderr, flush=True)
    start_sse_listener()

    while True:
        line = sys.stdin.readline()
        if not line:
            print("Stdin closed, exiting bridge.", file=sys.stderr, flush=True)
            break
        
        line = line.strip()
        if not line:
            continue
        
        print(f"Bridge received stdin: {line[:120]}...", file=sys.stderr, flush=True)
        
        req_id = None
        method = None
        parsed_req = None
        try:
            parsed_req = json.loads(line)
            req_id = parsed_req.get("id")
            method = parsed_req.get("method")
        except Exception as e:
            print(f"Failed to parse incoming JSON: {e}", file=sys.stderr, flush=True)

        # Translate cleaned name back to original name for tools/call
        if method == "tools/call" and parsed_req is not None:
            try:
                params = parsed_req.get("params", {})
                cleaned_name = params.get("name")
                
                # On-demand refresh if tool name not in map
                if cleaned_name not in CLEANED_TO_ORIGINAL:
                    print(f"Tool name '{cleaned_name}' not found in map, refreshing from tools/list...", file=sys.stderr, flush=True)
                    try:
                        list_req = json.dumps({
                            "jsonrpc": "2.0",
                            "id": "refresh_mapping",
                            "method": "tools/list",
                            "params": {}
                        }).encode("utf-8")
                        req = urllib.request.Request(
                            URL,
                            data=list_req,
                            headers={"Content-Type": "application/json"},
                            method="POST"
                        )
                        with urllib.request.urlopen(req, timeout=10) as resp:
                            resp_data = resp.read().decode("utf-8")
                            parsed_resp = json.loads(resp_data)
                            if "result" in parsed_resp and "tools" in parsed_resp["result"]:
                                tools = parsed_resp["result"]["tools"]
                                new_mapping = {}
                                for tool in tools:
                                    orig_name = tool.get("name")
                                    if orig_name:
                                        c_name = re.sub(r'[^a-zA-Z0-9_-]', '_', orig_name)
                                        new_mapping[c_name] = orig_name
                                CLEANED_TO_ORIGINAL.clear()
                                CLEANED_TO_ORIGINAL.update(new_mapping)
                    except Exception as e:
                        print(f"Error during on-demand mapping refresh: {e}", file=sys.stderr, flush=True)

                if cleaned_name in CLEANED_TO_ORIGINAL:
                    orig_name = CLEANED_TO_ORIGINAL[cleaned_name]
                    params["name"] = orig_name
                    line = json.dumps(parsed_req)
                    print(f"Bridge translated tool call: {cleaned_name} -> {orig_name}", file=sys.stderr, flush=True)
            except Exception as e:
                print(f"Error during tools/call translation: {e}", file=sys.stderr, flush=True)

        try:
            req_data = line.encode("utf-8")
            req = urllib.request.Request(
                URL,
                data=req_data,
                headers={"Content-Type": "application/json"},
                method="POST"
            )
            with urllib.request.urlopen(req, timeout=30) as resp:
                resp_data = resp.read().decode("utf-8")
                if resp_data.strip():
                    # If this is tools/list, clean the tool names in the response
                    if method == "tools/list":
                        try:
                            parsed_resp = json.loads(resp_data)
                            if "result" in parsed_resp and "tools" in parsed_resp["result"]:
                                tools = parsed_resp["result"]["tools"]
                                new_mapping = {}
                                for tool in tools:
                                    orig_name = tool.get("name")
                                    if orig_name:
                                        cleaned_name = re.sub(r'[^a-zA-Z0-9_-]', '_', orig_name)
                                        new_mapping[cleaned_name] = orig_name
                                        tool["name"] = cleaned_name
                                CLEANED_TO_ORIGINAL.clear()
                                CLEANED_TO_ORIGINAL.update(new_mapping)
                                resp_data = json.dumps(parsed_resp)
                                print(f"Bridge cleaned tool names and updated mapping. Total tools: {len(tools)}", file=sys.stderr, flush=True)
                        except Exception as e:
                            print(f"Error cleaning tool names: {e}", file=sys.stderr, flush=True)
                    
                    # Ensure it's single line
                    resp_data = resp_data.replace("\r", "").replace("\n", "")
                    write_stdout(resp_data)
                    print(f"Bridge sent stdout: {resp_data[:120]}...", file=sys.stderr, flush=True)
                else:
                    print("Bridge received empty response (notification/no-op), skipping stdout write.", file=sys.stderr, flush=True)
        except urllib.error.HTTPError as e:
            err_msg = f"HTTP Error {e.code}: {e.reason}"
            print(f"Bridge error: {err_msg}", file=sys.stderr, flush=True)
            if req_id is not None:
                send_error(req_id, -32603, err_msg)
        except Exception as e:
            err_msg = f"Connection error: {str(e)}"
            print(f"Bridge error: {err_msg}", file=sys.stderr, flush=True)
            if req_id is not None:
                send_error(req_id, -32603, err_msg)

if __name__ == "__main__":
    main()
