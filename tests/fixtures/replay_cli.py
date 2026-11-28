"""Lightweight JSON-RPC stdio protocol replayer for Codex / Agy / DSH / Generic ACP tests."""

import json
import sys
from pathlib import Path

FIXTURES = json.loads((Path(__file__).resolve().parent / "protocol_replays.json").read_text(encoding="utf-8"))


def _send(obj):
    sys.stdout.write(json.dumps(obj, ensure_ascii=False) + "\n")
    sys.stdout.flush()


def _record(log_path, entry):
    if not log_path:
        return
    with open(log_path, "a", encoding="utf-8") as fh:
        fh.write(json.dumps(entry, ensure_ascii=False) + "\n")


def _read_msg():
    line = sys.stdin.readline()
    if not line:
        return None
    line = line.strip()
    if not line:
        return {}
    return json.loads(line)


def run_codex(log_path):
    cfg = FIXTURES["codex"]
    turn_idx = 0
    thread_counter = 0
    while True:
        msg = _read_msg()
        if msg is None:
            break
        if not msg:
            continue
        _record(log_path, {"dir": "in", "msg": msg})
        method = msg.get("method")
        req_id = msg.get("id")
        params = msg.get("params") or {}

        if method == "initialize":
            _send({"jsonrpc": "2.0", "id": req_id, "result": cfg["initialize"]})
            _send({"jsonrpc": "2.0", "method": "account/updated", "params": {"workspaceRoutingReady": True}})
        elif method == "account/rateLimits/read":
            _send({"jsonrpc": "2.0", "id": req_id, "result": {"rateLimits": cfg["rate_limits"]}})
        elif method == "thread/start":
            thread_counter += 1
            tid = f"codex_thread_{thread_counter}"
            _send({"jsonrpc": "2.0", "id": req_id, "result": {"thread": {"id": tid}, "threadId": tid}})
        elif method == "thread/resume":
            tid = params.get("threadId") or f"codex_thread_{max(1, thread_counter)}"
            _send({"jsonrpc": "2.0", "id": req_id, "result": {"thread": {"id": tid}, "threadId": tid}})
        elif method == "turn/start":
            tid = params.get("threadId") or f"codex_thread_{max(1, thread_counter)}"
            tcfg = cfg["turns"][min(turn_idx, len(cfg["turns"]) - 1)]
            turn_idx += 1
            _send({"jsonrpc": "2.0", "id": req_id, "result": {"turn": {"id": tcfg["turn_id"], "threadId": tid}}})
            inp = params.get("input") or []
            inp_txt = " ".join(str(x.get("text") or "") for x in inp if isinstance(x, dict))
            if "__WAIT_STEER__" in inp_txt:
                # Hold turn open until a turn/steer arrives, then acknowledge and finish
                while True:
                    next_msg = _read_msg()
                    if next_msg is None:
                        return
                    if not next_msg:
                        continue
                    _record(log_path, {"dir": "in", "msg": next_msg})
                    nm = next_msg.get("method")
                    nid = next_msg.get("id")
                    if nm == "turn/steer":
                        if nid is not None:
                            _send({"jsonrpc": "2.0", "id": nid, "result": {"ok": True}})
                        break
                    elif nid is not None:
                        _send({"jsonrpc": "2.0", "id": nid, "result": {}})
            for notif in tcfg["notifications"]:
                np = dict(notif.get("params") or {})
                np["threadId"] = tid
                _send({"jsonrpc": "2.0", "method": notif["method"], "params": np})
        elif req_id is not None:
            _send({"jsonrpc": "2.0", "id": req_id, "result": {}})


def run_acp(mode, log_path):
    cfg = FIXTURES[mode]
    turn_idx = 0
    srv_req_id = 1000
    while True:
        msg = _read_msg()
        if msg is None:
            break
        if not msg:
            continue
        _record(log_path, {"dir": "in", "msg": msg})
        method = msg.get("method")
        req_id = msg.get("id")
        params = msg.get("params") or {}

        if method == "initialize":
            _send({"jsonrpc": "2.0", "id": req_id, "result": cfg["initialize"]})
        elif method == "session/new":
            _send({"jsonrpc": "2.0", "id": req_id, "result": cfg["session_new"]})
        elif method in ("session/resume", "session/load"):
            sid = params.get("sessionId") or cfg["session_new"]["sessionId"]
            _send({"jsonrpc": "2.0", "id": req_id, "result": {"sessionId": sid, "models": cfg["session_new"].get("models")}})
        elif method in ("session/set_model", "session/set_config_option"):
            _send({"jsonrpc": "2.0", "id": req_id, "result": {"ok": True}})
        elif method == "session/prompt":
            sid = params.get("sessionId") or cfg["session_new"]["sessionId"]
            tcfg = cfg["turns"][min(turn_idx, len(cfg["turns"]) - 1)]
            turn_idx += 1
            prompt_blocks = params.get("prompt") or []
            p_txt = " ".join(str(b.get("text") or "") for b in prompt_blocks if isinstance(b, dict))
            if "__WAIT_CANCEL__" in p_txt:
                _send({
                    "jsonrpc": "2.0",
                    "method": "session/update",
                    "params": {"sessionId": sid, "update": {"sessionUpdate": "agent_thought_chunk", "content": {"type": "text", "text": "waiting..."}}},
                })
                while True:
                    next_msg = _read_msg()
                    if next_msg is None:
                        return
                    if not next_msg:
                        continue
                    _record(log_path, {"dir": "in", "msg": next_msg})
                    if next_msg.get("method") == "session/cancel":
                        _send({"jsonrpc": "2.0", "id": req_id, "result": {"stopReason": "cancelled"}})
                        break
                continue
            for upd in tcfg.get("updates") or []:
                _send({"jsonrpc": "2.0", "method": "session/update", "params": {"sessionId": sid, "update": upd}})
            for preq in tcfg.get("permission_requests") or []:
                srv_req_id += 1
                p_params = dict(preq)
                p_params["sessionId"] = sid
                _send({
                    "jsonrpc": "2.0",
                    "id": srv_req_id,
                    "method": "session/request_permission",
                    "params": p_params,
                })
                # Wait for client permission decision response
                while True:
                    reply = _read_msg()
                    if reply is None:
                        return
                    if not reply:
                        continue
                    _record(log_path, {"dir": "in", "msg": reply})
                    if reply.get("id") == srv_req_id:
                        break
            for upd in tcfg.get("after_updates") or []:
                _send({"jsonrpc": "2.0", "method": "session/update", "params": {"sessionId": sid, "update": upd}})
            res = {"stopReason": "end_turn"}
            if tcfg.get("usage"):
                res["usage"] = tcfg["usage"]
            _send({"jsonrpc": "2.0", "id": req_id, "result": res})
        elif req_id is not None:
            _send({"jsonrpc": "2.0", "id": req_id, "result": {}})


def main():
    mode = sys.argv[1] if len(sys.argv) > 1 else "generic_acp"
    log_path = sys.argv[2] if len(sys.argv) > 2 else ""
    if mode == "codex":
        run_codex(log_path)
    else:
        run_acp(mode, log_path)


if __name__ == "__main__":
    main()
