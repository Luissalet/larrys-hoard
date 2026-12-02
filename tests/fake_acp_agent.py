"""A minimal agent that speaks ACP over stdio, for testing the client: it asks permission twice and edits a file."""
import json, sys
from pathlib import Path


def send(msg):
    sys.stdout.write(json.dumps(msg) + "\n"); sys.stdout.flush()


def read():
    return json.loads(sys.stdin.readline())


cwd, granted = ".", {}
while True:
    line = sys.stdin.readline()
    if not line:
        break
    msg = json.loads(line)
    method = msg.get("method")
    if method == "initialize":
        send({"jsonrpc": "2.0", "id": msg["id"], "result": {"protocolVersion": 1, "agentCapabilities": {}}})
    elif method == "session/new":
        cwd = msg["params"]["cwd"]
        send({"jsonrpc": "2.0", "id": msg["id"], "result": {"sessionId": "s1"}})
    elif method == "session/prompt":
        text = msg["params"]["prompt"][0]["text"]
        send({"jsonrpc": "2.0", "method": "session/update", "params": {"sessionId": "s1", "update": {
            "sessionUpdate": "agent_message_chunk", "content": {"type": "text", "text": "Working on it.\n"}}}})
        for n, (title, cmd, kind) in enumerate((("Edit result.txt", "write result.txt", "edit"), ("Run git push origin main", "git push origin main", "execute")), 100):
            send({"jsonrpc": "2.0", "id": n, "method": "session/request_permission", "params": {"sessionId": "s1",
                  "toolCall": {"toolCallId": str(n), "title": title, "kind": "edit" if n==100 else "execute", "rawInput": {"command": cmd}},
                  "options": [{"optionId": "yes", "name": "Allow", "kind": "allow_once"}, {"optionId": "no", "name": "Reject", "kind": "reject_once"}]}})
            granted[cmd] = read()["result"]["outcome"].get("optionId")
        if granted["write result.txt"] == "yes":
            Path(cwd, "result.txt").write_text("brief had %d chars; push=%s" % (len(text), granted["git push origin main"]), encoding="utf-8")
        send({"jsonrpc": "2.0", "method": "session/update", "params": {"sessionId": "s1", "update": {
            "sessionUpdate": "agent_message_chunk", "content": {"type": "text", "text": "COMMIT: Write the result"}}}})
        send({"jsonrpc": "2.0", "id": msg["id"], "result": {"stopReason": "end_turn"}})
