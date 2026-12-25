#!/usr/bin/env python3
"""
Tests for how postmortem_prepare.py finds the session to audit. Invented sessions, no model, no network.

    python3 scripts/test_postmortem_prepare.py
"""
import json, os, subprocess, sys, tempfile, unittest

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
import make_record  # noqa: E402
import mi_change_check as mi  # noqa: E402

MARKER = "pm-req-0123abcd"
FAKE_KEY = "sk-" + "invented" * 4  # built here so no scanner reads it as a real key
OLD, NEW = "11111111-0000-4000-8000-000000000001", "22222222-0000-4000-8000-000000000002"


def session(day, wrapped, by="assistant"):
    """A typed request, then the audit launch. `wrapped` adds the call-started record of newer Claude Code."""
    def rec(kind, sec, **extra):
        return {"type": kind, "timestamp": f"2026-12-{day}T10:00:{sec:02d}Z", "uuid": f"{day}-{sec}", **extra}
    text = [{"type": "text", "text": f"Audit launch, marker {MARKER}."}]
    lines = [rec("user", 1, message={"role": "user", "content": f"request of day {day}"})]
    if wrapped:
        lines.append({"type": "call-started", "timestamp": f"2026-12-{day}T10:00:02Z", "call": MARKER})
    lines.append(rec(by, 3, message={"role": by, "id": f"m{day}", "content": text}))
    return lines


class FindSession(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.proj = os.path.join(self.tmp.name, "projects", "-fixture")
        os.makedirs(self.proj)

    def write(self, sid, lines):
        path = os.path.join(self.proj, sid + ".jsonl")
        with open(path, "w") as f:
            f.writelines(json.dumps(x) + "\n" for x in lines)
        return path

    def prepare(self, *args):
        env = dict(os.environ, CONTINUITY_PROJECTS_DIR=os.path.dirname(self.proj))
        r = subprocess.run([sys.executable, "-B", os.path.join(HERE, "postmortem_prepare.py"), *args,
                            "--out", os.path.join(self.tmp.name, "run")], capture_output=True, text=True, env=env)
        return r.returncode, (json.loads(r.stdout) if r.returncode == 0 else r.stderr)

    def test_call_started_record_does_not_hide_the_session(self):
        self.write(NEW, session(25, wrapped=True))
        code, out = self.prepare("--marker", MARKER)
        self.assertEqual((code, out["session"] if code == 0 else out), (0, NEW))
        self.assertEqual(out["lines_kept"], 1)  # the launch itself stays outside the cut

    def test_session_id_wins_when_an_old_session_holds_the_same_marker(self):
        self.write(OLD, session(10, wrapped=False))
        self.write(NEW, session(25, wrapped=True))
        code, out = self.prepare(NEW, "--marker", MARKER)
        self.assertEqual((code, out["session"] if code == 0 else out), (0, NEW))

    def test_same_marker_in_two_sessions_is_refused_without_an_id(self):
        self.write(OLD, session(10, wrapped=False))
        self.write(NEW, session(25, wrapped=True))
        code, err = self.prepare("--marker", MARKER)
        self.assertNotEqual(code, 0)
        self.assertIn("2 transcripts", err)

    def test_marker_missing_from_the_named_session_is_refused(self):
        self.write(OLD, session(10, wrapped=False))
        self.write(NEW, session(25, wrapped=True)[:1])
        code, err = self.prepare(NEW, "--marker", MARKER)
        self.assertNotEqual(code, 0)
        self.assertIn("does not start an assistant record", err)

    def test_reader_session_is_not_mistaken_for_the_audited_one(self):
        self.write(NEW, session(25, wrapped=True))
        self.write(OLD, session(25, wrapped=False, by="user"))
        code, out = self.prepare("--marker", MARKER)
        self.assertEqual((code, out["session"] if code == 0 else out), (0, NEW))

    def check_private_and_redacted(self, path):
        code, out = self.prepare(path, "--until", "2026-12-25T11:00:00Z")
        self.assertEqual(code, 0, out)
        run = os.path.join(self.tmp.name, "run")
        self.assertEqual(os.stat(run).st_mode & 0o777, 0o700)
        for name in os.listdir(run):
            self.assertEqual(os.stat(os.path.join(run, name)).st_mode & 0o777, 0o600, name)
        with open(out["record"]) as f:
            text = f.read()
        self.assertNotIn(FAKE_KEY, text)
        self.assertIn("[REDACTED:", text)
        return text

    def test_claude_run_is_private_and_hides_keys_in_tool_calls(self):
        call = [{"type": "tool_use", "id": "t", "name": "Bash", "input": {"command": f"cat <<X\n{FAKE_KEY}\nX"}}]
        self.check_private_and_redacted(self.write(NEW, [{"type": "assistant", "timestamp": "2026-12-25T10:00:00Z",
                                        "uuid": "a", "message": {"role": "assistant", "id": "m", "content": call}}]))

    def test_codex_run_is_private_hides_keys_and_stays_codex(self):
        def item(sec, **payload):
            return {"timestamp": f"2026-12-25T10:00:0{sec}.000Z", "type": "response_item", "payload": payload}
        text = self.check_private_and_redacted(self.write("rollout-x", [
            {"timestamp": "2026-12-25T10:00:00.000Z", "type": "session_meta", "payload": {"id": "x", "cwd": "/w"}},
            item(1, type="message", role="user", content=[{"type": "input_text", "text": f"a\n{FAKE_KEY}"}]),
            item(2, type="function_call", name="shell", call_id="c", arguments=json.dumps({"cmd": f"a\n{FAKE_KEY}"})),
            item(3, type="function_call_output", call_id="c", output=f"a\n{FAKE_KEY}")]))
        self.assertIn("Layer 1 record: codex session", text)

    def test_keys_after_any_json_escape_are_hidden(self):
        for before in ("\n", "\r", "\t", "\b", "\f", "\x1b", "\x00", "\\u003c", "\\u0026", '"', "\\"):
            for key in (FAKE_KEY, "ghp_" + "a1" * 12, "xoxb-" + "1a" * 8, "AKIA" + "Q7" * 8,
                        "bearer " + "b2" * 12, "sig=" + "0f" * 12):
                for text in (before + key, json.dumps(before + key), json.dumps(json.dumps(before + key))):
                    self.assertNotIn(key, make_record.redact(text), (before, key[:5]))

    def test_seal_boundary_skips_the_call_started_record(self):
        path = self.write(NEW, session(25, wrapped=True))
        line, uuid, _ = mi.boundary({"marker": MARKER}, mi.read_records(path))
        self.assertEqual(uuid, "25-3")


if __name__ == "__main__":
    unittest.main()
