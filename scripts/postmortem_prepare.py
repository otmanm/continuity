#!/usr/bin/env python3
"""
postmortem_prepare.py  (finds, cuts and counts one session for the missed-instructions skill: deterministic, no AI)

Prepares one finished Claude Code session for an independent postmortem review.

  Meter only:  postmortem_prepare.py --codex-meter
      Reads the Codex WEEKLY limit (a rate limit window of 10080 minutes, primary or secondary)
      from the newest token_count event under ~/.codex/sessions. Missing or malformed is UNKNOWN,
      never zero.

  Prepare:     postmortem_prepare.py ([<session>] --marker TEXT | <session> --until ISO | <session> --through-uuid UUID) --out NEW_DIR
      1. Find: with a session and --marker, that session. With --marker alone, the one file whose FIRST
         user or assistant record containing TEXT is an assistant record; two such files are refused (the closing session's call that started the postmortem). The worker
         session also contains TEXT, but in a user record, so it is never chosen.
      2. Cut: a frozen raw prefix. --marker stops before the first line containing TEXT; --through-uuid
         keeps lines up to and including that record; --until (manual runs) stops at the first record
         whose parsed, timezone aware timestamp is later than the instant given.
      3. Record: make_record.py (same folder) on the cut plus the session's subagent transcripts.
      4. Counts and manifest: computed from the cut only. The manifest lists every file the session
         wrote, edited or read through tools, with its current modification time and whether it changed
         after the boundary (then the reviewer must use a historical copy or mark it unavailable).
      NEW_DIR must not exist: every run gets its own folder, so no earlier evidence is ever replaced.

Standard library only. Never writes to an input file. Prints one JSON object to stdout.
"""
import argparse, datetime, glob, json, os, re, subprocess, sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import codex_transcript  # noqa: E402  (Codex rollouts, mapped to the Claude record shape)

VERSION = "4.1.1"
HERE = os.path.dirname(os.path.abspath(__file__))
U = "UNKNOWN"
UUID_PREFIX = re.compile(r"^[0-9a-f]{8}(-[0-9a-f]{4}){0,3}(-[0-9a-f]{0,12})?$")
PROJECTS = os.path.expanduser(os.environ.get("CONTINUITY_PROJECTS_DIR", "~/.claude/projects"))  # override for tests only


def parse_ts(value):
    if not isinstance(value, str):
        return None
    try:
        t = datetime.datetime.fromisoformat(value.replace("Z", "+00:00"))
    except ValueError:
        return None
    return t.astimezone(datetime.timezone.utc) if t.tzinfo else None


def load(raw):
    try:
        o = json.loads(raw)
    except (ValueError, UnicodeDecodeError):
        return None
    return o if isinstance(o, dict) else None


def records(path):
    """Records of a transcript in the Claude shape; a Codex rollout goes through codex_transcript.py."""
    if codex_transcript.is_codex_rollout(path):
        yield from codex_transcript.iter_records(path)
        return
    for raw in open(path, "rb"):
        yield load(raw)


# ---------- find the reviewed transcript ----------

def resolve(session):
    path = os.path.realpath(os.path.expanduser(session))
    if os.path.isfile(path):
        return path
    s = session.lower()
    if not UUID_PREFIX.match(s):
        sys.exit(f"not a file and not a session uuid or uuid prefix: {session!r}")
    hits = [h for h in glob.glob(os.path.join(PROJECTS, "*", glob.escape(s) + "*.jsonl"))]
    if len(hits) != 1:
        sys.exit(f"session {session!r} matches {len(hits)} transcripts; exactly one is required")
    return hits[0]


MARKER = re.compile(r"^pm-req-[0-9a-f]{8}$")


def starts_in_assistant(path, marker):
    """True when the first user or assistant record holding the marker is an assistant one. Other record
    types are skipped: Claude Code writes a `call-started` record with the same text just before it."""
    with open(path, "rb") as f:
        for raw in f:
            if marker.encode() in raw:
                o = load(raw)
                if o and o.get("type") in ("user", "assistant"):
                    return o["type"] == "assistant"
    return False


def find_by_marker(marker, session=None):
    """With a session, only that transcript is read. Without one, every transcript is searched and a marker
    found in more than one is refused: a wrong guess would audit another session."""
    if not MARKER.match(marker):
        sys.exit(f"marker {marker!r} is not of the form pm-req-<8 lowercase hex characters>")
    why = "(was it produced by a command instead of written in the launch call?)"
    if session:
        path = resolve(session)
        if not starts_in_assistant(path, marker):
            sys.exit(f"marker {marker!r} does not start an assistant record in session {session} {why}")
        return path
    hits = [p for p in glob.glob(os.path.join(PROJECTS, "*", "*.jsonl")) if starts_in_assistant(p, marker)]
    if not hits:
        sys.exit(f"marker {marker!r} starts an assistant record in 0 transcripts {why}")
    if len(hits) > 1:
        sys.exit(f"marker {marker!r} is in {len(hits)} transcripts; give the session id with it: <session id> --marker {marker}")
    return hits[0]


def subagent_files(path):
    base = path[:-6]
    return sorted(glob.glob(os.path.join(glob.escape(base), "subagents", "*.jsonl")))


# ---------- cut ----------

def cut(src, dst, marker=None, through_uuid=None, until=None):
    limit = parse_ts(until) if until else None
    if until and limit is None:
        sys.exit(f"--until is not a timezone aware ISO time: {until!r}")
    kept, found, last_uuid = [], False, None
    with open(src, "rb") as f:
        for raw in f:
            o = load(raw)
            if marker is not None and marker.encode() in raw:
                found = True
                break
            if limit is not None and o is not None:
                t = parse_ts(o.get("timestamp"))
                if t is not None and t > limit:
                    found = True
                    break
            kept.append(raw)
            if o is not None and isinstance(o.get("uuid"), str):
                last_uuid = o["uuid"]
            if through_uuid is not None and o is not None and o.get("uuid") == through_uuid:
                found = True
                break
    if (marker is not None or through_uuid is not None) and not found:
        sys.exit("boundary not found in the transcript; no cut written")
    with open(dst, "xb") as out:
        out.write(b"".join(kept))
    return len(kept), last_uuid


# ---------- counts ----------

def counts(path):
    seen, assistant_ids, blocked_replies, tool_block_ids = set(), set(), set(), set()
    typed = pasted = card_answers = attachments_only = compaction = 0
    stamps = []
    for o in records(path):
        if o is None or o.get("isSidechain"):
            continue
        u = o.get("uuid")
        if isinstance(u, str) and u:
            if u in seen:
                continue
            seen.add(u)
        t = parse_ts(o.get("timestamp"))
        if t:
            stamps.append(t)
        att = o.get("attachment") if isinstance(o.get("attachment"), dict) else {}
        if att.get("type") == "hook_blocking_error" and att.get("hookEvent") == "Stop":
            blocked_replies.add(att.get("toolUseID") or u)
        m = o.get("message") if isinstance(o.get("message"), dict) else {}
        if o.get("type") == "assistant" and m.get("id") and m.get("model") != "<synthetic>":
            assistant_ids.add(m["id"])
        if o.get("type") != "user":
            continue
        if o.get("isCompactSummary"):
            compaction += 1
            continue
        c = m.get("content")
        blocks = [{"type": "text", "text": c}] if isinstance(c, str) else (c if isinstance(c, list) else [])
        for b in blocks:  # blocked tool results: separate pass, never skipped by human text
            if isinstance(b, dict) and b.get("type") == "tool_result":
                body = json.dumps(b.get("content"))
                if "BLOCKED by" in body or "hook error" in body:
                    tool_block_ids.add(b.get("tool_use_id") or u)
                if "User has answered" in body or "answered your question" in body.lower():
                    card_answers += 1
        if o.get("isMeta"):
            continue
        texts = [b.get("text", "") for b in blocks if isinstance(b, dict) and b.get("type") == "text"]
        images = [b for b in blocks if isinstance(b, dict) and b.get("type") == "image"]
        human_text = [s for s in texts if s.lstrip().startswith("<pasted") or not s.lstrip().startswith("<")]
        if human_text:
            if any(s.lstrip().startswith("<pasted") or "<pasted_content" in s for s in human_text):
                pasted += 1
            else:
                typed += 1
        elif images:
            attachments_only += 1
    wall = U
    if len(stamps) >= 2:
        wall = round((max(stamps) - min(stamps)).total_seconds() / 60)
    return {"typed_messages": typed, "pasted_messages": pasted, "attachment_only_messages": attachments_only,
            "card_answers": card_answers, "compaction_summaries_excluded": compaction,
            "blocked_replies_stop_hooks": len(blocked_replies), "blocked_tool_results": len(tool_block_ids),
            "assistant_responses": len(assistant_ids),
            "elapsed_minutes": wall, "first": min(stamps).isoformat() if stamps else U,
            "last": max(stamps).isoformat() if stamps else U,
            "definitions": "elapsed is first to last record, not active work; assistant_responses counts distinct assistant message ids, not API requests"}


# ---------- manifest ----------

def manifest(path, boundary):
    files = {}
    for o in records(path):
        if o is None or o.get("type") != "assistant":
            continue
        m = o.get("message") if isinstance(o.get("message"), dict) else {}
        for b in m.get("content") or []:
            if not isinstance(b, dict) or b.get("type") != "tool_use":
                continue
            inp = b.get("input") if isinstance(b.get("input"), dict) else {}
            p = inp.get("file_path") or inp.get("notebook_path")
            if not isinstance(p, str):
                continue
            role = "read" if b.get("name") == "Read" else "written"
            e = files.setdefault(p, {"path": p, "roles": set(), "first_line_uuid": o.get("uuid")})
            e["roles"].add(role)
    out = []
    for p, e in sorted(files.items()):
        row = {"path": p, "roles": sorted(e["roles"]), "first_seen_record": e["first_line_uuid"]}
        if os.path.exists(p):
            mt = datetime.datetime.fromtimestamp(os.path.getmtime(p), datetime.timezone.utc)
            row["mtime_utc"] = mt.isoformat()
            row["changed_after_boundary"] = bool(boundary and mt > boundary)
        else:
            row["mtime_utc"] = U
            row["changed_after_boundary"] = U
        out.append(row)
    return out


# ---------- usage: mode one (transcript, always) and mode two (telemetry, when healthy) ----------

USAGE_KEYS = ("input", "output", "cache_read", "cache_write")


def transcript_usage(paths, since=None):
    per_id = {}
    for path in paths:
        for raw in open(path, "rb"):
            o = load(raw)
            if o is None or o.get("type") != "assistant":
                continue
            if since and (o.get("timestamp") or "") < since:
                continue  # comparison window only: same text format (ISO, Z) as telemetry times
            m = o.get("message") if isinstance(o.get("message"), dict) else {}
            mid, u = m.get("id"), m.get("usage")
            if not mid or not isinstance(u, dict) or m.get("model") == "<synthetic>":
                continue
            cur = per_id.setdefault(mid, dict.fromkeys(USAGE_KEYS, 0))
            for k, src in (("input", "input_tokens"), ("output", "output_tokens"),
                           ("cache_read", "cache_read_input_tokens"), ("cache_write", "cache_creation_input_tokens")):
                v = u.get(src)
                if isinstance(v, int) and v > cur[k]:
                    cur[k] = v  # one message's usage repeats on each of its lines; keep the largest, count it once
    tot = {k: sum(x[k] for x in per_id.values()) for k in USAGE_KEYS}
    tot.update(messages=len(per_id), label="transcript estimate (message.usage per unique assistant message id, "
                                           "session plus subagents; tokens only, no price; counts can be placeholders)")
    return tot


def usage(src, raw_cut, subs, session_id, until):
    t = transcript_usage([raw_cut, *subs])
    until_z = None
    if until:
        until_z = until.strftime("%Y-%m-%dT%H:%M:%S.") + f"{until.microsecond // 1000:03d}Z"  # telemetry time format
    health = []
    try:
        sys.path.insert(0, HERE)
        import otel_usage
        otel_usage.rebuild()
        o = otel_usage.session(session_id, until_z)
        health = otel_usage.health(session_id, src)
    except ModuleNotFoundError:
        o = {"status": U, "cause": "no telemetry reader in this release"}
    except Exception as e:  # telemetry must never stop mode one
        o = {"status": U, "cause": f"telemetry reader failed: {e.__class__.__name__}: {e}"}
    gap = flag = overlap = U
    only_telemetry = []
    if o.get("status") == "OK":
        # Compare like with like: transcript messages inside the telemetry window, against telemetry sources that
        # leave transcripts (main thread, normal subagents). Workflow agents and side model calls (web search,
        # web fetch) leave no message transcript: they are listed apart as seen only by telemetry.
        overlap = transcript_usage([raw_cut, *subs], since=o.get("first"))
        rows = o.get("by_source") or []
        only_telemetry = [r for r in rows if str(r["source"]).startswith("agent:builtin:workflow") or r["source"] in SIDE_SOURCES]
        a = sum(overlap[k] for k in USAGE_KEYS)
        b = sum(r["tokens"] or 0 for r in rows if r not in only_telemetry)
        if max(a, b):
            gap = round(abs(a - b) / max(a, b) * 100, 1)
            flag = gap > 10
    return {"transcript_estimate": t, "workflow_state_total_tokens": workflow_tokens(src),
            "transcript_in_telemetry_window": overlap, "telemetry_estimate": o, "seen_only_by_telemetry": only_telemetry,
            "token_gap_percent": gap, "gap_over_10_percent": flag,
            "gap_rule": "telemetry window only; main thread and normal subagents only; workflow agents and side model calls listed apart",
            "telemetry_health": health}


SIDE_SOURCES = {"web_search_tool", "web_fetch_apply"}  # side model calls; no transcript records them


def workflow_tokens(src):
    """Total tokens per workflow agent from the session's workflows/wf_*.json state files (no split, no times)."""
    total, files = 0, glob.glob(os.path.join(glob.escape(src[:-6]), "workflows", "wf_*.json"))
    for path in files:
        try:
            text = open(path, encoding="utf-8").read()
        except OSError:
            continue
        total += sum(int(n) for n in re.findall(r'"totalTokens"\s*:\s*(\d+)', text))
    return {"files": len(files), "total_tokens": total if files else U,
            "label": "workflow state files: one total per agent, whole session, not cut at the boundary"}


# ---------- meter ----------

def weekly_window(rate_limits):
    if not isinstance(rate_limits, dict):
        return None
    for name in ("primary", "secondary"):
        item = rate_limits.get(name)
        if not isinstance(item, dict) or item.get("window_minutes") != 10080:
            continue
        v, r = item.get("used_percent"), item.get("resets_at")
        if isinstance(v, (int, float)) and not isinstance(v, bool) and 0 <= v <= 100 and isinstance(r, (int, float)):
            return item
    return None


def codex_meter(rollout=None):
    paths = [rollout] if rollout else sorted(glob.glob(os.path.expanduser("~/.codex/sessions/*/*/*/rollout-*.jsonl")), key=os.path.getmtime)[-30:]
    best = None
    for path in paths:
        try:
            fh = open(path, "rb")
        except OSError:
            continue
        with fh:
            for raw in fh:
                if b'"token_count"' not in raw:
                    continue
                o = load(raw)
                if not o:
                    continue
                w = weekly_window((o.get("payload") or {}).get("rate_limits"))
                t = parse_ts(o.get("timestamp"))
                if w and t and (best is None or t > best[0]):
                    best = (t, w, path)
    if best is None:
        return {"used_percent": U, "observed_utc": U, "age_minutes": U, "resets_at": U, "source": None}
    t, w, path = best
    now = datetime.datetime.now(datetime.timezone.utc)
    reset = datetime.datetime.fromtimestamp(w["resets_at"], datetime.timezone.utc)
    if reset < now:
        return {"used_percent": 0, "observed_utc": t.isoformat(), "age_minutes": round((now - t).total_seconds() / 60),
                "resets_at": reset.isoformat(), "source": path, "note": "window reset after last observation; fresh window assumed"}
    return {"used_percent": w["used_percent"], "observed_utc": t.isoformat(),
            "age_minutes": round((now - t).total_seconds() / 60), "resets_at": reset.isoformat(), "source": path}


# ---------- main ----------

def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("session", nargs="?")
    ap.add_argument("--marker")
    ap.add_argument("--until")
    ap.add_argument("--through-uuid")
    ap.add_argument("--out")
    ap.add_argument("--codex-meter", action="store_true")
    a = ap.parse_args()
    if a.session is None and a.marker is None:
        if a.codex_meter and not (a.out or a.until or a.through_uuid):
            print(json.dumps({"script": VERSION, "codex_meter": codex_meter()}, indent=1))
            return
        ap.error("a session or --marker is required, except for standalone --codex-meter")
    modes = [x for x in (a.marker, a.until, a.through_uuid) if x]
    if len(modes) != 1:
        ap.error("give exactly one boundary: --marker, --until or --through-uuid")
    if not a.out:
        ap.error("--out NEW_DIR is required")
    src = find_by_marker(a.marker, a.session) if a.marker else resolve(a.session)
    os.umask(0o077)  # the run folder holds the raw session: readable by this user only
    os.makedirs(a.out, exist_ok=False)
    os.chmod(a.out, 0o700)
    sid = os.path.basename(src)[:-6]
    prefix = "" if codex_transcript.is_codex_rollout(src) else "session_"  # make_record.py knows a Codex file by its rollout- name
    raw_cut = os.path.join(a.out, f"{prefix}{sid}_cut.jsonl")
    record = os.path.join(a.out, f"RECORD_{sid}.md")
    lines, last_uuid = cut(src, raw_cut, marker=a.marker, through_uuid=a.through_uuid, until=a.until)
    subs = subagent_files(src)
    r = subprocess.run([sys.executable, os.path.join(HERE, "make_record.py"), raw_cut, *subs, record], capture_output=True, text=True)
    if r.returncode != 0:
        sys.exit(f"make_record.py failed: {r.stderr.strip()}")
    c = counts(raw_cut)
    boundary = parse_ts(c["last"]) if c["last"] != U else None
    man = manifest(raw_cut, boundary)
    man_path = os.path.join(a.out, "MANIFEST.json")
    with open(man_path, "x") as fh:
        json.dump(man, fh, indent=1)
    res = {"script": VERSION, "session": sid, "source": src, "boundary": {"marker": a.marker, "until": a.until, "through_uuid": a.through_uuid, "last_kept_uuid": last_uuid},
           "lines_kept": lines, "subagent_sources": subs, "raw_cut": raw_cut, "record": record,
           "record_bytes": os.path.getsize(record), "manifest": man_path, "manifest_files": len(man),
           "manifest_changed_after_boundary": sum(1 for x in man if x["changed_after_boundary"] is True), "counts": c,
           "usage": usage(src, raw_cut, subs, sid, boundary)}
    if a.codex_meter:
        res["codex_meter"] = codex_meter()
    print(json.dumps(res, indent=1))


if __name__ == "__main__":
    main()
