#!/usr/bin/env python3
"""
mi_change_check.py  (helper for the missed-instructions skill: deterministic, no AI)

Decides whether the last missed-instructions audit of a session can be reused or must run again.
Read only towards the project: it reads transcripts, the report and the files the report cites.
Its only write is the seal file beside the report, created new (never overwritten).

  Seal:   mi_change_check.py seal <report> [--print]
      Right after an audit. With --print it writes nothing and prints the seal under "content", for a
      caller whose shell may not write beside the report; that caller saves it with its file tool. Reads the report's AUDIT_META block, then writes
      <report stem>_EVIDENCE.json beside the report: sha256 and size of every file cited in the
      requirement ledger and commitments rows (rows whose first cell is an ID such as R3, R3.2, C1)
      plus every file listed in the run's MANIFEST.json, the report's own sha256, and the transcript
      position of the audit boundary (the marker record, or the cut time in past session mode).

  Check:  mi_change_check.py check <report> [--transcript PATH] [--checkpoint-output PATH ...] [--json]
      At a checkpoint. Prints REUSE or RERUN, then one reason per line. RERUN when any holds:
        a human message, card answer or refusal after the boundary; any sealed evidence file changed,
        vanished or appeared (hash, not mtime); the session wrote or edited a file that is not sealed
        evidence and not on the exclusion list; a compaction record, a record of another session id,
        a handoff call, or a different session file; the report's run status is not FINISHED or its
        coverage is not COMPLETE; AUDIT_META or the seal missing, unreadable or not matching.
      Anything unreadable means RERUN. Exit 0 for REUSE, 1 for RERUN.

  PM11:   mi_change_check.py check <report|NONE> --postmortem --session ID --transcript PATH
                            [--window-end ISO] [--attempt 1|2] [--json]
      Before a postmortem. Prints VALID, RERUN or PROCEED_PARTIAL. VALID needs: AUDIT_META present;
      run status FINISHED; session id equal to ID; source transcript equal to PATH; cut time not
      earlier than the last human record of the window (records up to --window-end); parent file
      stated (a path or NONE); coverage COMPLETE. On attempt 2 a failure gives PROCEED_PARTIAL
      (label the postmortem input "audit PARTIAL"), never a second rerun.
      Exit 0 VALID, 1 RERUN, 3 PROCEED_PARTIAL.

Exclusion list (applies only to the written file test, and only to files that are not sealed
evidence): the report, <stem>_PROMPT.md, <stem>_EVIDENCE.json, the prompt file named in AUDIT_META,
the run folder, the checkpoint's own output (CHECKPOINT.<stamp>.md, CHECKPOINT.<stamp>.checked.md,
and any --checkpoint-output path), and any file named CALIBRATION_LEDGER.md. Temporary paths,
scratchpads, _versions copies and tool results are never counted as written work.

Transcripts are never hashed as evidence: they grow by design and are judged by their records
after the boundary. Written file extraction covers these tools (Write, Edit,
MultiEdit and NotebookEdit file paths; Bash `>`, `>>`, `tee` and `cp` targets); a file written by
a script's own code is not seen.

Standard library only.
"""
import argparse, datetime, hashlib, json, os, re, sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import codex_transcript  # noqa: E402  (Codex rollouts, mapped to the Claude record shape)

VERSION = "1.0.1"
U = "UNKNOWN"
PROJECTS = os.path.expanduser(os.environ.get("CONTINUITY_PROJECTS_DIR", "~/.claude/projects"))  # override for tests only
KEEP_TEMP = os.environ.get("MI_KEEP_TEMP_WRITES") == "1"  # tests only: count temp writes so exclusions are exercised

META_KEYS = ("session_id", "source_transcript", "parent_file", "cut_time", "last_human_time", "lines_audited",
             "coverage", "run_status", "prompt_sha256", "previous_report")
META_RE = re.compile(r"```audit_meta[ \t]*\n(.*?)\n```", re.S)
ROW_ID_RE = re.compile(r"^\|\s*\**((?:R\d+(?:\.\d+)?)|(?:C\d+))\**\s*\|")
TICK_RE = re.compile(r"`([^`\n]+)`")
LINE_SUFFIX_RE = re.compile(r"(?::\d+(?:-\d+)?|#L\d+(?:-L?\d+)?)$")
CHECKPOINT_OUT_RE = re.compile(r"^CHECKPOINT\.\d{4}-\d{2}-\d{2}-\d{4}(?:\.checked)?\.md$")
# Conversation records written by the checkpoint after an audit (conversation-record step 5 naming).
RECORD_OUT_RE = re.compile(r"_conversation-record\.\d{4}-\d{2}-\d{2}-\d{4}\.md$")
TEMP_RE = re.compile(r"^(?:/private)?/tmp/|^(?:/private)?/var/folders/|/scratchpad/|/tool-results/")
IGNORE_RE = re.compile(r"/_versions/|^/dev/|/__pycache__/|\.pyc$|/\.git/")
BASH_TARGET_RE = re.compile(r"(?:>>?|\btee\s+(?:-a\s+)?)\s*[\"']?([~/][^\s\"';|&<>()]+)")
CP_TARGET_RE = re.compile(r"\bcp\s+(?:-\w+\s+)*(?:\"[^\"]+\"|'[^']+'|\S+)\s+[\"']?([~/][^\"';|&<>()]+?)[\"']?(?:\s|$|;|&)")
HANDOVER_RE = re.compile(r"hand\s*-?\s*off|hand\s*-?\s*over|pick(?:ing)?\s+up|continue\s+(?:the|this|my)|resume|from the parent session", re.I)
CARD_RE = re.compile(r"User has answered|Your questions have been answered|answered your question|doesn't want to proceed|user rejected", re.I)


class Unreadable(Exception):
    pass


# ---------- small helpers ----------

def norm(p):
    if not isinstance(p, str) or not p.strip():
        return None
    p = p.strip()
    if p.startswith("~"):
        p = os.path.expanduser(p)
    return os.path.realpath(p)


def parse_ts(value):
    if not isinstance(value, str) or not value.strip():
        return None
    try:
        t = datetime.datetime.fromisoformat(value.strip().replace("Z", "+00:00"))
    except ValueError:
        return None
    return t.astimezone(datetime.timezone.utc) if t.tzinfo else None


def sha256(path):
    h = hashlib.sha256()
    with open(path, "rb") as f:
        for chunk in iter(lambda: f.read(1 << 20), b""):
            h.update(chunk)
    return h.hexdigest()


def file_state(path):
    if os.path.isdir(path):
        return {"exists": True, "kind": "dir"}
    if not os.path.exists(path):
        return {"exists": False}
    return {"exists": True, "kind": "file", "size": os.path.getsize(path), "sha256": sha256(path)}


def read_records(path):
    """List of (line number, record or None, raw) for a JSONL file. Raises Unreadable.
    A Codex rollout is read through codex_transcript.py, which maps each line to the Claude record shape."""
    try:
        if codex_transcript.is_codex_rollout(path):
            return codex_transcript.read_codex_records(path)
        out = []
        with open(path, "rb") as f:
            for i, raw in enumerate(f, 1):
                try:
                    o = json.loads(raw)
                except (ValueError, UnicodeDecodeError):
                    o = None
                out.append((i, o if isinstance(o, dict) else None, raw))
        return out
    except OSError as e:
        raise Unreadable(f"transcript unreadable: {path}: {e}")


def subagent_dir(transcript):
    return transcript[:-6] + "/subagents" if transcript.endswith(".jsonl") else None


def subagent_files(transcript):
    d = subagent_dir(transcript)
    if not d or not os.path.isdir(d):
        return []
    return sorted(os.path.join(d, n) for n in os.listdir(d) if n.endswith(".jsonl"))


def is_live_transcript(path, source):
    if not path.endswith(".jsonl"):
        return False
    if path == source or (subagent_dir(source) and path.startswith(subagent_dir(source) + "/")):
        return True
    return path.startswith(os.path.realpath(PROJECTS) + "/")


# ---------- report ----------

def read_report(report):
    try:
        with open(report, encoding="utf-8") as f:
            text = f.read()
    except (OSError, UnicodeDecodeError) as e:
        raise Unreadable(f"report unreadable: {report}: {e}")
    m = META_RE.search(text)
    if not m:
        raise Unreadable("AUDIT_META block missing (a fenced block opened with ```audit_meta)")
    meta = {}
    for line in m.group(1).splitlines():
        if ":" in line:
            k, v = line.split(":", 1)
            meta[k.strip().lower()] = v.strip()
    missing = [k for k in META_KEYS if not meta.get(k)]
    if missing:
        raise Unreadable("AUDIT_META lacks " + ", ".join(missing))
    return text, meta


def ledger_evidence(text):
    """{normalized path: [row ids]} from table rows whose first cell is a requirement or commitment ID."""
    found = {}
    for line in text.splitlines():
        m = ROW_ID_RE.match(line.strip())
        if not m:
            continue
        rid = m.group(1)
        for tok in TICK_RE.findall(line):
            tok = tok.strip()
            if not (tok.startswith("/") or tok.startswith("~/")):
                continue
            cand = norm(tok)
            if cand and not os.path.exists(cand):
                stripped = LINE_SUFFIX_RE.sub("", tok)
                if stripped != tok:
                    cand = norm(stripped)
            if cand:
                found.setdefault(cand, [])
                if rid not in found[cand]:
                    found[cand].append(rid)
    return found


def unverified_rows(text):
    rows = set()
    for line in text.splitlines():
        m = ROW_ID_RE.match(line.strip())
        if m and re.search(r"\bUNVERIFIED\b", line):
            rows.add(m.group(1))
    return rows


def companions(report):
    stem = report[:-3] if report.endswith(".md") else report
    return stem + "_PROMPT.md", stem + "_EVIDENCE.json"


# ---------- transcript reading ----------

def human_kind(o):
    """A short label when the record carries the human's own input, else None."""
    if o is None or o.get("isSidechain"):
        return None
    if o.get("type") == "attachment":
        att = o.get("attachment") if isinstance(o.get("attachment"), dict) else {}
        if att.get("type") == "queued_command":
            p = att.get("prompt")
            if isinstance(p, str) and p.strip() and not p.lstrip().startswith("<"):
                return "message typed mid turn"
        return None
    if o.get("type") != "user" or o.get("isMeta") or o.get("isCompactSummary"):
        return None
    m = o.get("message") if isinstance(o.get("message"), dict) else {}
    c = m.get("content")
    blocks = [{"type": "text", "text": c}] if isinstance(c, str) else (c if isinstance(c, list) else [])
    for b in blocks:
        if not isinstance(b, dict):
            continue
        if b.get("type") == "text":
            s = (b.get("text") or "").lstrip()
            if not s:
                continue
            if s.startswith("<pasted") or not s.startswith("<"):
                return "typed message"
            if s.startswith("<command-name>"):
                args = re.search(r"<command-args>(.*?)</command-args>", s, re.S)
                if args and args.group(1).strip():
                    return "slash command with arguments"
        elif b.get("type") == "tool_result":
            if CARD_RE.search(json.dumps(b.get("content"))):
                return "card answer or refusal"
    return None


def is_compaction(o):
    return o is not None and (bool(o.get("isCompactSummary")) or (o.get("type") == "system" and o.get("subtype") == "compact_boundary"))


def tool_uses(o):
    m = o.get("message") if isinstance(o.get("message"), dict) else {}
    content = m.get("content")
    if not isinstance(content, list):
        return
    for b in content:
        if isinstance(b, dict) and b.get("type") == "tool_use":
            yield b


def written_paths(o):
    out = set()
    if o is None:
        return out
    for b in tool_uses(o):
        name, inp = b.get("name"), b.get("input") if isinstance(b.get("input"), dict) else {}
        if name in ("Write", "Edit", "MultiEdit", "NotebookEdit"):
            p = inp.get("file_path") or inp.get("notebook_path")
            if isinstance(p, str):
                out.add(p)
        elif name == "Bash":
            cmd = inp.get("command") or ""
            for rx in (BASH_TARGET_RE, CP_TARGET_RE):
                for m in rx.finditer(cmd):
                    out.add(m.group(1).strip())
    clean = set()
    for p in out:
        n = norm(p)
        if not n or IGNORE_RE.search(n) or (TEMP_RE.search(n) and not KEEP_TEMP):
            continue
        clean.add(n)
    return clean


def handoff_call(o):
    for b in tool_uses(o):
        name = str(b.get("name") or "")
        inp = b.get("input") if isinstance(b.get("input"), dict) else {}
        if name.endswith("hand_off_to_session"):
            return name
        if name.endswith("start_session"):
            if str(inp.get("context") or "").lower() == "fork" or HANDOVER_RE.search(str(inp.get("prompt") or "") + " " + str(inp.get("background") or "")):
                return name
    return None


def boundary(meta, recs):
    """(line, uuid, timestamp) of the audit boundary in the source transcript. Raises Unreadable."""
    marker = meta.get("marker", "NONE")
    if marker and marker.upper() != "NONE":
        for i, o, raw in recs:
            if marker.encode() in raw and o and o.get("type") in ("user", "assistant"):  # skips `call-started` records
                if o["type"] == "assistant":
                    return i, o.get("uuid"), o.get("timestamp")
                break
        raise Unreadable(f"marker {marker} does not start an assistant record in the source transcript")
    cut = parse_ts(meta.get("cut_time"))
    if cut is None:
        raise Unreadable("no marker and cut_time is not a timezone aware time")
    line, uuid = 0, None
    for i, o, raw in recs:
        t = parse_ts(o.get("timestamp")) if o else None
        if t is not None and t > cut:
            break
        line, uuid = i, (o.get("uuid") if o else uuid)
    return line, uuid, meta.get("cut_time")


# ---------- seal ----------

def seal(report, to_stdout=False):
    report = norm(report)
    text, meta = read_report(report)
    source = norm(meta["source_transcript"])
    recs = read_records(source)
    line, uuid, ts = boundary(meta, recs)
    ledger = ledger_evidence(text)
    run_folder = norm(meta.get("run_folder", ""))
    manifest_files = []
    if run_folder and meta.get("run_folder", "").upper() != "NONE":
        mp = os.path.join(run_folder, "MANIFEST.json")
        try:
            with open(mp, encoding="utf-8") as f:
                manifest_files = [norm(r["path"]) for r in json.load(f) if isinstance(r, dict) and r.get("path")]
        except (OSError, ValueError, KeyError, TypeError) as e:
            raise Unreadable(f"MANIFEST.json unreadable: {mp}: {e}")
    else:
        raise Unreadable("AUDIT_META names no run_folder, so the run's MANIFEST.json cannot be sealed")
    files, skipped = {}, []
    for p in sorted(set(ledger) | set(x for x in manifest_files if x)):
        if p == report:
            skipped.append({"path": p, "why": "the report itself (sealed by report_sha256)"})
            continue
        if is_live_transcript(p, source):
            skipped.append({"path": p, "why": "live transcript, judged by its records after the boundary"})
            continue
        st = file_state(p)
        st["sources"] = sorted((["ledger"] if p in ledger else []) + (["manifest"] if p in manifest_files else []))
        st["rows"] = ledger.get(p, [])
        files[p] = st
    prompt_md, evidence_json = companions(report)
    out = {"tool": "mi_change_check.py", "version": VERSION,
           "sealed_at": datetime.datetime.now(datetime.timezone.utc).isoformat(),
           "report": report, "report_sha256": sha256(report), "session_id": meta["session_id"],
           "source_transcript": source, "run_folder": run_folder,
           "boundary": {"line": line, "uuid": uuid, "timestamp": ts, "marker": meta.get("marker", "NONE")},
           "unverified_rows": sorted(unverified_rows(text)), "files": files, "skipped": skipped}
    if os.path.exists(evidence_json):
        raise FileExistsError(f"{evidence_json} exists; a seal is never overwritten")
    summary = {"evidence": evidence_json, "files": len(files), "missing_at_seal": sum(1 for v in files.values() if not v["exists"]),
               "skipped": len(skipped), "boundary_line": line}
    if to_stdout:  # the caller saves it with its own file tool (Bash writes can be refused under ~/Documents)
        summary["content"] = out
        return summary
    try:
        with open(evidence_json, "x", encoding="utf-8") as f:  # never overwrite an earlier seal
            json.dump(out, f, indent=1)
    except PermissionError as e:
        raise PermissionError(f"{e}; rerun with --print and save its \"content\" object as {evidence_json} with a file tool")
    return summary


# ---------- check (checkpoint) ----------

def check_checkpoint(report, transcript=None, checkpoint_outputs=()):
    reasons = []
    report = norm(report)
    try:
        text, meta = read_report(report)
    except Unreadable as e:
        return ["RERUN"], [str(e)]
    if meta["run_status"].upper() != "FINISHED":
        reasons.append(f"last report run status is {meta['run_status']}, not FINISHED")
    if meta["coverage"].upper() != "COMPLETE":
        reasons.append(f"last report coverage is {meta['coverage']}, not COMPLETE")
    prompt_md, evidence_json = companions(report)
    try:
        with open(evidence_json, encoding="utf-8") as f:
            ev = json.load(f)
        if not isinstance(ev, dict) or not isinstance(ev.get("files"), dict) or not isinstance(ev.get("boundary"), dict):
            raise ValueError("not a seal")
    except (OSError, ValueError) as e:
        reasons.append(f"seal missing or unreadable ({evidence_json}): {e}")
        return ["RERUN"], reasons
    if ev.get("report_sha256") != sha256(report):
        reasons.append("the report changed after it was sealed")
    if ev.get("session_id") != meta["session_id"]:
        reasons.append("the seal belongs to another session")
    source = norm(meta["source_transcript"])
    current = norm(transcript) if transcript else source
    stem = os.path.basename(current)[:-6] if current.endswith(".jsonl") else os.path.basename(current)
    if stem != meta["session_id"]:
        reasons.append(f"different session file: {os.path.basename(current)} is not session {meta['session_id']}")
        return ["RERUN"], reasons
    try:
        recs = read_records(current)
    except Unreadable as e:
        reasons.append(str(e))
        return ["RERUN"], reasons
    b = ev["boundary"]
    line, uuid = b.get("line"), b.get("uuid")
    if not isinstance(line, int) or line > len(recs) or (uuid and (recs[line - 1][1] or {}).get("uuid") != uuid):
        reasons.append("the sealed boundary record is no longer at its line (transcript rewritten or a different file)")
        return ["RERUN"], reasons
    bts = parse_ts(b.get("timestamp"))
    sealed = set(ev["files"])
    run_folder = ev.get("run_folder") or norm(meta.get("run_folder", ""))
    excluded = {report, prompt_md, evidence_json, norm(meta.get("prompt_file", "")) or ""} | {norm(p) for p in checkpoint_outputs}

    def is_excluded(p):
        base = os.path.basename(p)
        return (p in excluded or (run_folder and (p == run_folder or p.startswith(run_folder.rstrip("/") + "/")))
                or CHECKPOINT_OUT_RE.match(base) is not None or RECORD_OUT_RE.search(base) is not None
                or base == "CALIBRATION_LEDGER.md")

    humans, writes = [], set()
    for i, o, raw in recs[line:]:
        if o is None:
            continue
        k = human_kind(o)
        if k:
            humans.append(f"{k} at line {i} ({o.get('timestamp') or 'no time'})")
        if is_compaction(o):
            reasons.append(f"compaction record at line {i}")
        sid = o.get("sessionId")
        if isinstance(sid, str) and sid and sid != meta["session_id"]:
            reasons.append(f"record of another session ({sid[:8]}) at line {i}: fork or resume")
        h = handoff_call(o) if o.get("type") == "assistant" else None
        if h:
            reasons.append(f"handoff call {h} at line {i}")
        if o.get("type") == "assistant":
            writes |= written_paths(o)
    if humans:
        reasons.append("new human input after the audit: " + "; ".join(humans[:5]) + (f"; and {len(humans) - 5} more" if len(humans) > 5 else ""))
    subs = subagent_files(current) or subagent_files(source)
    for sp in subs:
        try:
            for i, o, raw in read_records(sp):
                t = parse_ts(o.get("timestamp")) if o else None
                if o is not None and o.get("type") == "assistant" and t is not None and bts is not None and t > bts:
                    writes |= written_paths(o)
        except Unreadable as e:
            reasons.append(str(e))
    new_files = sorted(p for p in writes if p not in sealed and not is_excluded(p))
    if new_files:
        reasons.append("files written or edited after the audit that are not sealed evidence: " + ", ".join(new_files[:8])
                       + (f" and {len(new_files) - 8} more" if len(new_files) > 8 else ""))
    changed_rows = set()
    unverified = set(ev.get("unverified_rows") or [])
    for p, st in sorted(ev["files"].items()):
        now = file_state(p)
        if st.get("exists") != now.get("exists"):
            reasons.append(f"evidence file {'vanished' if st.get('exists') else 'appeared'}: {p}")
        elif now.get("kind") == "file" and (st.get("sha256") != now.get("sha256") or st.get("size") != now.get("size")):
            reasons.append(f"evidence file changed (sha256): {p}")
        else:
            continue
        changed_rows |= set(st.get("rows") or [])
    if changed_rows & unverified:
        reasons.append("UNVERIFIED rows whose files changed: " + ", ".join(sorted(changed_rows & unverified)))
    return (["RERUN"] if reasons else ["REUSE"]), reasons


# ---------- check (postmortem, PM11) ----------

def last_human_time(transcript, window_end):
    end = parse_ts(window_end) if window_end else None
    if window_end and end is None:
        raise Unreadable(f"--window-end is not a timezone aware time: {window_end!r}")
    last = None
    for i, o, raw in read_records(transcript):
        if o is None:
            continue
        t = parse_ts(o.get("timestamp"))
        if t is None or (end is not None and t > end):
            continue
        if human_kind(o) and (last is None or t > last):
            last = t
    return last


# After the closeout audit, the one human record allowed
# before the postmortem is the answer to the postmortem question ("Yes, run it"). Any other human record makes the audit stale.
POSTMORTEM_YES = "yes, run it"


def human_text(o):
    m = o.get("message") if isinstance(o.get("message"), dict) else {}
    c = m.get("content")
    if isinstance(c, str):
        return c
    out = []
    for b in c if isinstance(c, list) else []:
        if isinstance(b, dict) and b.get("type") == "text":
            out.append(b.get("text") or "")
        elif isinstance(b, dict) and b.get("type") == "tool_result":
            out.append(json.dumps(b.get("content")))
    return " ".join(out)


def is_postmortem_yes(o, kind):
    text = human_text(o)
    if kind == "typed message":
        return re.sub(r"[^a-z, ]", "", text.strip().lower()).strip(" ,") == POSTMORTEM_YES
    if kind == "card answer or refusal":
        return "postmortem" in text.lower() and POSTMORTEM_YES in text.lower()
    return False


def human_after(transcript, cut, window_end):
    end = parse_ts(window_end) if window_end else None
    if window_end and end is None:
        raise Unreadable(f"--window-end is not a timezone aware time: {window_end!r}")
    found = []
    for i, o, raw in read_records(transcript):
        if o is None:
            continue
        t = parse_ts(o.get("timestamp"))
        if t is None or t <= cut or (end is not None and t > end):
            continue
        kind = human_kind(o)
        if kind:
            found.append((t, kind, o))
    return found


def check_postmortem(report, session, transcript, window_end=None, attempt=1):
    reasons = []
    if not report or report.upper() == "NONE" or not os.path.exists(norm(report)):
        reasons.append("no audit report for this session")
    else:
        try:
            text, meta = read_report(norm(report))
        except Unreadable as e:
            reasons.append(str(e))
        else:
            if meta["run_status"].upper() != "FINISHED":
                reasons.append(f"run status {meta['run_status']}, not FINISHED")
            if meta["session_id"] != session:
                reasons.append(f"report of another session ({meta['session_id']}), not {session}")
            if norm(meta["source_transcript"]) != norm(transcript):
                reasons.append(f"source transcript {meta['source_transcript']} is not the one the postmortem resolved ({transcript})")
            cut = parse_ts(meta["cut_time"])
            if cut is None:
                reasons.append("cut_time is not a timezone aware time")
            else:
                try:
                    after = human_after(norm(transcript), cut, window_end)
                except Unreadable as e:
                    after = []
                    reasons.append(str(e))
                if len(after) == 1 and is_postmortem_yes(after[0][2], after[0][1]):
                    after = []  # the postmortem card click itself; allowed once
                if after:
                    lh = max(t for t, _, _ in after)
                    reasons.append(f"stale: cut {cut.isoformat()} is earlier than the last human record {lh.isoformat()} "
                                   f"({len(after)} human record(s) after the audit, not only the postmortem card click)")
            if meta["parent_file"].upper() in ("UNKNOWN", ""):
                reasons.append("scope does not state the parent history (parent_file UNKNOWN)")
            if meta["coverage"].upper() != "COMPLETE":
                reasons.append(f"coverage {meta['coverage']}, not COMPLETE")
    if not reasons:
        return "VALID", reasons
    if attempt >= 2:
        return "PROCEED_PARTIAL", reasons + ["second validation failed: proceed and label the postmortem input \"audit PARTIAL\"; never a second rerun"]
    return "RERUN", reasons


# ---------- main ----------

def main(argv=None):
    ap = argparse.ArgumentParser(description="REUSE or RERUN for missed-instructions audits (full runs only)")
    sub = ap.add_subparsers(dest="cmd", required=True)
    s = sub.add_parser("seal")
    s.add_argument("report")
    s.add_argument("--print", dest="to_stdout", action="store_true", help="print the seal instead of writing it")
    c = sub.add_parser("check")
    c.add_argument("report")
    c.add_argument("--transcript")
    c.add_argument("--checkpoint-output", action="append", default=[])
    c.add_argument("--postmortem", action="store_true")
    c.add_argument("--session")
    c.add_argument("--window-end")
    c.add_argument("--attempt", type=int, default=1, choices=(1, 2))
    c.add_argument("--json", action="store_true")
    a = ap.parse_args(argv)
    if a.cmd == "seal":
        try:
            res = seal(a.report, a.to_stdout)
        except (Unreadable, FileExistsError, OSError) as e:
            print(json.dumps({"sealed": False, "error": f"{e.__class__.__name__}: {e}"}, indent=1))
            return 2
        print(json.dumps(dict(sealed=True, **res), indent=1))
        return 0
    if a.postmortem:
        if not a.session or not a.transcript:
            ap.error("--postmortem needs --session and --transcript")
        verdict, reasons = check_postmortem(a.report, a.session, a.transcript, a.window_end, a.attempt)
        code = {"VALID": 0, "RERUN": 1, "PROCEED_PARTIAL": 3}[verdict]
    else:
        try:
            v, reasons = check_checkpoint(a.report, a.transcript, a.checkpoint_output)
            verdict = v[0]
        except Exception as e:  # anything unreadable means RERUN
            verdict, reasons = "RERUN", [f"check failed: {e.__class__.__name__}: {e}"]
        code = 0 if verdict == "REUSE" else 1
    if a.json:
        print(json.dumps({"verdict": verdict, "reasons": reasons, "version": VERSION}, indent=1))
    else:
        print(verdict)
        for r in reasons:
            print("- " + r)
    return code


if __name__ == "__main__":
    sys.exit(main())
