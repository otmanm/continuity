#!/usr/bin/env python3
"""
Read a Codex rollout (.jsonl) as the Claude Code record shape the audit helpers already read.

mi_change_check.py and postmortem_prepare.py were written for Claude Code transcripts. This module maps
each Codex line to one Claude shaped record, line for line, so their rules (who typed what, which files
were written, where a compaction sits, where the audit marker is) run unchanged on Codex sessions.
The shape is described in docs/codex-rollout-shape.md.

Mapping (Codex -> Claude shape):
- message, role user, typed text (make_record.codex_user_kind) -> type user, one text block
- message, role user, question reply (card)                    -> type user, a tool_result block saying "User has answered"
- message, role user, injected text / interrupt / developer    -> type codex_other (never human input)
- message, role assistant                                      -> type assistant, one text block
- custom_tool_call / function_call                             -> type assistant, one tool_use named Bash with the call text
  as its command, plus one tool_use named Write per "*** Add File:" / "*** Update File:" / "*** Move to:" line
- compacted, or response_item compaction                       -> type user with isCompactSummary
- function_call_output of request_user_input with answers      -> type user, a tool_result block saying "User has answered"
- anything else                                                -> type codex_other

Patch targets are also read inside JavaScript strings (exec input is JavaScript calling tools.*, so a
patch often sits in a string with escaped newlines). A relative target is joined to the session's working
folder (session_meta or turn_context cwd), never to the checker's.

Limits: a file written by a script's own code (without a shell redirect, cp, tee or a patch target) is not
seen; JavaScript text can add a junk written path (that errs toward RERUN, never toward REUSE); agents
spawned by Codex write separate rollouts, which are not read.

Standard library only.
"""
import json, os, re, sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import make_record as mr  # noqa: E402  (codex_user_kind: the shared rule for Codex user text)

PATCH_TARGET_RE = re.compile(r"^\*\*\* (?:Add File|Update File|Delete File|Move to): (.+?)\s*$", re.M)
CARD_TOOLS = {"request_user_input", "request_user_input_async"}
CODEX_TOP_TYPES = {"session_meta", "response_item", "event_msg", "turn_context", "compacted", "world_state",
                   "token_usage_record"}


def is_codex_rollout(path):
    """True when the first JSON line of the file is a Codex rollout record."""
    try:
        with open(path, "rb") as f:
            for raw in f:
                if not raw.strip():
                    continue
                try:
                    o = json.loads(raw)
                except (ValueError, UnicodeDecodeError):
                    return False
                return isinstance(o, dict) and o.get("type") in CODEX_TOP_TYPES and isinstance(o.get("payload"), dict)
    except OSError:
        return False
    return False


def _texts(content):
    if isinstance(content, str):
        return [content]
    if not isinstance(content, list):
        return []
    return [b.get("text", "") for b in content if isinstance(b, dict) and isinstance(b.get("text"), str)]


def _unescape_js(s):
    return s.replace("\\r\\n", "\n").replace("\\n", "\n").replace('\\"', '"').replace("\\'", "'")


def _patch_targets(call, cwd):
    seen, out = set(), []
    for text in (call, _unescape_js(call)):
        for m in PATCH_TARGET_RE.finditer(text):
            path = m.group(1).strip().strip("\"'")
            if path and not os.path.isabs(path) and not path.startswith("~") and cwd:
                path = os.path.join(cwd, path)
            if path and path not in seen:
                seen.add(path)
                out.append((m.start(), path))
    return out


def _card_answers(output):
    """Answer texts from a request_user_input output, or None."""
    try:
        d = json.loads(output) if isinstance(output, str) else output
    except ValueError:
        return None
    ans = d.get("answers") if isinstance(d, dict) else None
    if not isinstance(ans, dict):
        return None
    texts = []
    for v in ans.values():
        a = v.get("answers") if isinstance(v, dict) else v
        texts += [str(x) for x in (a if isinstance(a, list) else [a]) if x not in (None, "")]
    return texts or None


def normalize(o, line_no, state=None):
    """One Codex record (dict) -> one Claude shaped record (dict), or None for an unreadable line.
    `state` carries the session's cwd and the names of earlier tool calls (read_codex_records fills it)."""
    if not isinstance(o, dict):
        return None
    state = state if state is not None else {"cwd": None, "calls": {}}
    ts = o.get("timestamp")
    p = o.get("payload")
    if not isinstance(p, dict):
        p = {}
    pid = p.get("id")
    uid = pid if isinstance(pid, str) and pid else f"codex-line-{line_no}"
    base = {"timestamp": ts, "uuid": uid, "isSidechain": False}
    t, pt = o.get("type"), p.get("type")
    if t in ("session_meta", "turn_context") and isinstance(p.get("cwd"), str) and p.get("cwd"):
        state["cwd"] = p["cwd"]
    if t == "compacted" or (t == "response_item" and pt == "compaction"):
        return dict(base, type="user", isCompactSummary=True,
                    message={"role": "user", "content": "[codex compacted record]"})
    if t != "response_item":
        return dict(base, type="codex_other")
    if pt == "message":
        role = p.get("role")
        text = "".join(_texts(p.get("content")))
        if role == "assistant":
            return dict(base, type="assistant", message={"role": "assistant", "id": uid,
                                                          "content": [{"type": "text", "text": text}]})
        if role != "user":
            return dict(base, type="codex_other")
        kind, _rule, req = mr.codex_user_kind(text)
        if kind == "card":
            return dict(base, type="user", message={"role": "user", "content": [
                {"type": "tool_result", "tool_use_id": uid, "content": "User has answered: " + text}]})
        if kind == "typed" or (kind == "attachment" and req):
            return dict(base, type="user", message={"role": "user", "content": [{"type": "text", "text": req}]})
        return dict(base, type="codex_other")
    if pt in ("custom_tool_call", "function_call"):
        call = p.get("input") if pt == "custom_tool_call" else p.get("arguments")
        call = call if isinstance(call, str) else json.dumps(call)
        cid = p.get("call_id") or uid
        state["calls"][cid] = p.get("name")
        blocks = [{"type": "tool_use", "id": cid, "name": "Bash",
                   "input": {"command": call, "codex_tool": p.get("name")}}]
        for pos, path in _patch_targets(call, state.get("cwd")):
            blocks.append({"type": "tool_use", "id": f"{cid}-patch-{pos}", "name": "Write",
                           "input": {"file_path": path}})
        return dict(base, type="assistant", message={"role": "assistant", "id": uid, "content": blocks})
    if pt in ("function_call_output", "custom_tool_call_output") and state["calls"].get(p.get("call_id")) in CARD_TOOLS:
        answers = _card_answers(p.get("output"))
        if answers:
            return dict(base, type="user", message={"role": "user", "content": [
                {"type": "tool_result", "tool_use_id": p.get("call_id"), "content": "User has answered: " + " | ".join(answers)}]})
    return dict(base, type="codex_other")


def read_codex_records(path):
    """(line number, Claude shaped record or None, raw bytes) for every line, like mi_change_check.read_records."""
    out, state = [], {"cwd": None, "calls": {}}
    with open(path, "rb") as f:
        for i, raw in enumerate(f, 1):
            try:
                o = json.loads(raw)
            except (ValueError, UnicodeDecodeError):
                o = None
            out.append((i, normalize(o, i, state), raw))
    return out


def iter_records(path):
    """Claude shaped records of a Codex rollout, in order, unreadable lines skipped."""
    for _i, o, _raw in read_codex_records(path):
        if o is not None:
            yield o
