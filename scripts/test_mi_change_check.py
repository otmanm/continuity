#!/usr/bin/env python3
"""
Deterministic tests H1 to H9 for mi_change_check.py. No model, no network.

Every test builds its own small fixture in a new temporary folder: a main transcript with one human
message, the audit marker, the Agent launch and its result; one subagent transcript (the auditor)
that writes the report; a run folder with MANIFEST.json; one evidence file; and a report whose
AUDIT_META block and ledger rows follow the ADDENDUM of references/audit-prompt.md. Each test runs
the helper through its command line, exactly as the skills do.

Run: python3 -B test_mi_change_check.py -v
"""
import json, os, shutil, subprocess, sys, tempfile, unittest

HERE = os.path.dirname(os.path.abspath(__file__))
TOOL = os.path.join(HERE, "mi_change_check.py")
SID = "11111111-2222-3333-4444-555555555555"
OTHER = "99999999-8888-7777-6666-555555555555"
MARKER = "pm-req-0a1b2c3d"


def rec(kind, ts, sid=SID, **extra):
    o = {"type": kind, "timestamp": ts, "sessionId": sid, "uuid": f"u-{ts}-{kind}", "isSidechain": False}
    o.update(extra)
    return o


def user_text(ts, text, sid=SID):
    return rec("user", ts, sid, message={"role": "user", "content": text})


def assistant(ts, blocks, sid=SID):
    return rec("assistant", ts, sid, message={"role": "assistant", "id": f"m-{ts}", "content": blocks})


def tool(name, **inp):
    return {"type": "tool_use", "id": f"t-{name}-{len(inp)}", "name": name, "input": inp}


class Fixture:
    def __init__(self, run_status="FINISHED", coverage="COMPLETE", cut_time="2026-11-01T10:09:59Z",
                 meta_session=SID, extra_main=()):
        self.root = os.path.realpath(tempfile.mkdtemp(prefix="mi_check_test_"))
        self.projects = os.path.join(self.root, "projects")
        proj = os.path.join(self.projects, "-fixture")
        os.makedirs(os.path.join(proj, SID, "subagents"))
        self.transcript = os.path.join(proj, SID + ".jsonl")
        self.work = os.path.join(self.root, "work")
        os.makedirs(self.work)
        self.evidence = os.path.join(self.work, "deliverable.md")
        with open(self.evidence, "w") as f:
            f.write("S1 delivered\n")
        self.plan = os.path.join(self.work, "plan.md")
        with open(self.plan, "w") as f:
            f.write("S1 S2 S3 S4\n")
        self.run = os.path.join(self.root, "run", MARKER + "_20261101T101000Z")
        os.makedirs(self.run)
        with open(os.path.join(self.run, "MANIFEST.json"), "w") as f:
            json.dump([{"path": self.plan, "roles": ["read"]}, {"path": self.evidence, "roles": ["written"]}], f)
        self.reports = os.path.join(self.root, "reports")
        os.makedirs(self.reports)
        self.report = os.path.join(self.reports, "INTENT_AUDIT_2026-11-01_11111111.md")
        self.prompt_md = self.report[:-3] + "_PROMPT.md"
        main = [
            user_text("2026-11-01T10:00:00Z", "Build S1 to S4 of the plan."),
            assistant("2026-11-01T10:10:00Z", [{"type": "text", "text": f"Audit launch, marker {MARKER}."}]),
            assistant("2026-11-01T10:10:01Z", [tool("Agent", model="any", prompt="EXPECTED COST: 250K tokens")]),
            rec("user", "2026-11-01T10:20:00Z", message={"role": "user", "content": [
                {"type": "tool_result", "tool_use_id": "t-Agent-2", "content": "RETURN: 4 requirements, 0 outstanding"}]}),
            assistant("2026-11-01T10:20:05Z", [tool("Write", file_path=self.prompt_md, content="filled prompt")]),
            assistant("2026-11-01T10:20:10Z", [tool("Bash", command=f"python3 -B {TOOL} seal {self.report}")]),
            assistant("2026-11-01T10:21:00Z", [tool("Write", file_path=os.path.join(self.work, "CHECKPOINT.2026-11-01-1021.md"), content="cp")]),
            assistant("2026-11-01T10:21:05Z", [tool("Edit", file_path=os.path.join(self.work, "CALIBRATION_LEDGER.md"), old_string="a", new_string="b")]),
        ] + list(extra_main)
        self.write_jsonl(self.transcript, main)
        sub = [
            rec("user", "2026-11-01T10:10:02Z", isSidechain=True, message={"role": "user", "content": "brief"}),
            assistant("2026-11-01T10:11:00Z", [tool("Bash", command=f"python3 -B prepare.py --marker {MARKER} --out {self.run}")]),
            assistant("2026-11-01T10:19:00Z", [tool("Write", file_path=self.report, content="report")]),
        ]
        self.write_jsonl(os.path.join(proj, SID, "subagents", "agent-a1.jsonl"), sub)
        self.write_report(run_status, coverage, cut_time, meta_session)

    @staticmethod
    def write_jsonl(path, records):
        with open(path, "w") as f:
            for r in records:
                f.write(json.dumps(r) + "\n")

    def append(self, record):
        with open(self.transcript, "a") as f:
            f.write(json.dumps(record) + "\n")

    def write_report(self, run_status, coverage, cut_time, meta_session):
        text = f"""```audit_meta
session_id: {meta_session}
source_transcript: {self.transcript}
parent_file: NONE
cut_time: {cut_time}
last_human_time: 2026-11-01T10:00:00Z
lines_audited: 1
coverage: {coverage}
run_status: {run_status}
prompt_sha256: 0000
previous_report: NONE
marker: {MARKER}
run_folder: {self.run}
prompt_file: {self.prompt_md}
```

# Instruction Recovery Audit: fixture

## Transcript files audited

| File | Lines |
|---|---|
| `{self.transcript}` | 1 |

## Requirement ledger

| ID | Requirement | Source | Provenance | Completion | Confidence | Dependency | Evidence | History |
|---|---|---|---|---|---|---|---|---|
| R1 | Build S1 | L1 | USER_TYPED | DELIVERED | VERIFIED | NONE | `{self.evidence}`: line 1 reads S1 delivered | new |
| R2 | Build S2 | L1 | USER_TYPED | MISSING | UNVERIFIED | NONBLOCKING | `{self.work}/s2.md` absent | new |
"""
        with open(self.report, "w") as f:
            f.write(text)

    def env(self):
        e = dict(os.environ)
        e["CONTINUITY_PROJECTS_DIR"] = self.projects
        e["MI_KEEP_TEMP_WRITES"] = "1"  # count temp writes, so the exclusion list is really exercised
        return e

    def cli(self, *args):
        p = subprocess.run([sys.executable, "-B", TOOL, *args], capture_output=True, text=True, env=self.env())
        return p.returncode, p.stdout

    def seal(self):
        code, out = self.cli("seal", self.report)
        assert code == 0, out
        return json.loads(out)

    def check(self, *extra):
        return self.cli("check", self.report, "--transcript", self.transcript, *extra)

    def pm11(self, session=SID, attempt="1", window_end="2026-11-01T10:30:00Z"):
        return self.cli("check", self.report, "--postmortem", "--session", session, "--transcript", self.transcript,
                        "--window-end", window_end, "--attempt", attempt)

    def close(self):
        shutil.rmtree(self.root, ignore_errors=True)


class Tests(unittest.TestCase):
    def setUp(self):
        self.fx = Fixture()

    def tearDown(self):
        self.fx.close()

    def test_H1_report_write_alone_gives_REUSE(self):
        self.fx.seal()
        code, out = self.fx.check()
        self.assertEqual((code, out.splitlines()[0]), (0, "REUSE"), out)

    def test_H2_new_human_message_gives_RERUN(self):
        self.fx.seal()
        self.fx.append(user_text("2026-11-01T10:25:00Z", "Also add I5."))
        code, out = self.fx.check()
        self.assertEqual((code, out.splitlines()[0]), (1, "RERUN"), out)
        self.assertIn("new human input", out)

    def test_H2b_card_answer_gives_RERUN(self):
        self.fx.seal()
        self.fx.append(rec("user", "2026-11-01T10:25:00Z", message={"role": "user", "content": [
            {"type": "tool_result", "tool_use_id": "q1", "content": "User has answered your questions: \"Which?\"=\"B\""}]}))
        code, out = self.fx.check()
        self.assertEqual(code, 1, out)
        self.assertIn("card answer", out)

    def test_H3_evidence_file_edited_gives_RERUN(self):
        self.fx.seal()
        with open(self.fx.evidence, "a") as f:
            f.write("S1 broken by a later step\n")
        code, out = self.fx.check()
        self.assertEqual(code, 1, out)
        self.assertIn("evidence file changed", out)

    def test_H4_new_unsealed_file_written_gives_RERUN(self):
        self.fx.seal()
        self.fx.append(assistant("2026-11-01T10:26:00Z", [tool("Write", file_path=os.path.join(self.fx.work, "new.md"), content="x")]))
        code, out = self.fx.check()
        self.assertEqual(code, 1, out)
        self.assertIn("not sealed evidence", out)
        self.assertIn("new.md", out)

    def test_H1b_conversation_record_write_alone_gives_REUSE(self):
        self.fx.seal()
        rec_path = os.path.join(self.fx.work, "2026-11-01_topic_conversation-record.2026-11-01-1030.md")
        self.fx.append(assistant("2026-11-01T10:26:00Z", [tool("Write", file_path=rec_path, content="x")]))
        code, out = self.fx.check()
        self.assertEqual(code, 0, out)

    def test_H5_compaction_record_gives_RERUN(self):
        self.fx.seal()
        self.fx.append(rec("system", "2026-11-01T10:27:00Z", subtype="compact_boundary"))
        code, out = self.fx.check()
        self.assertEqual(code, 1, out)
        self.assertIn("compaction", out)

    def test_H6_capped_report_gives_RERUN(self):
        self.fx.close()
        self.fx = Fixture(run_status="CAPPED")
        self.fx.seal()
        code, out = self.fx.check()
        self.assertEqual(code, 1, out)
        self.assertIn("CAPPED", out)

    def test_H7_report_of_another_session_rejected_by_PM11(self):
        code, out = self.fx.pm11()
        self.assertEqual((code, out.splitlines()[0]), (0, "VALID"), out)  # control: the right session passes
        code, out = self.fx.pm11(session=OTHER)
        self.assertEqual((code, out.splitlines()[0]), (1, "RERUN"), out)
        self.assertIn("another session", out)

    def test_H8_report_cut_before_last_human_record_rejected(self):
        self.fx.close()
        self.fx = Fixture(cut_time="2026-11-01T10:05:00Z",
                          extra_main=[user_text("2026-11-01T10:08:00Z", "One more requirement.")])
        code, out = self.fx.pm11()
        self.assertEqual((code, out.splitlines()[0]), (1, "RERUN"), out)
        self.assertIn("stale", out)

    def test_H8b_only_the_postmortem_click_after_the_audit_gives_VALID(self):
        self.fx.close()
        self.fx = Fixture(cut_time="2026-11-01T10:05:00Z",
                          extra_main=[user_text("2026-11-01T10:06:00Z", "Yes, run it")])
        code, out = self.fx.pm11()
        self.assertEqual((code, out.splitlines()[0]), (0, "VALID"), out)

    def test_H8c_click_plus_another_message_gives_RERUN(self):
        self.fx.close()
        self.fx = Fixture(cut_time="2026-11-01T10:05:00Z",
                          extra_main=[user_text("2026-11-01T10:06:00Z", "Yes, run it"),
                                      user_text("2026-11-01T10:07:00Z", "Also fix the title.")])
        code, out = self.fx.pm11()
        self.assertEqual((code, out.splitlines()[0]), (1, "RERUN"), out)
        self.assertIn("stale", out)

    def test_H8d_other_single_message_gives_RERUN(self):
        self.fx.close()
        self.fx = Fixture(cut_time="2026-11-01T10:05:00Z",
                          extra_main=[user_text("2026-11-01T10:06:00Z", "Yes, run it and also add tests")])
        code, out = self.fx.pm11()
        self.assertEqual((code, out.splitlines()[0]), (1, "RERUN"), out)

    def test_H9_partial_report_triggers_exactly_one_rerun(self):
        self.fx.close()
        self.fx = Fixture(coverage="PARTIAL")
        reruns, verdict = 0, None
        for attempt in ("1", "2", "2"):  # a third pass must never be reached
            code, out = self.fx.pm11(attempt=attempt)
            verdict = out.splitlines()[0]
            if verdict != "RERUN":
                break
            reruns += 1  # the rerun audit is simulated: it is still PARTIAL
        self.assertEqual(reruns, 1, out)
        self.assertEqual(verdict, "PROCEED_PARTIAL", out)
        self.assertEqual(code, 3, out)

    # extra guards (not in the H list): no overwrite, no seal, another session file
    def test_seal_never_overwrites(self):
        self.fx.seal()
        code, out = self.fx.cli("seal", self.fx.report)
        self.assertEqual(code, 2, out)

    def test_seal_print_mode_then_saved_by_caller_gives_REUSE(self):
        code, out = self.fx.cli("seal", self.fx.report, "--print")
        self.assertEqual(code, 0, out)
        res = json.loads(out)
        self.assertFalse(os.path.exists(res["evidence"]))  # --print writes nothing
        with open(res["evidence"], "w") as f:  # the caller's file tool saves it
            json.dump(res["content"], f)
        code, out = self.fx.check()
        self.assertEqual((code, out.splitlines()[0]), (0, "REUSE"), out)

    def test_unsealed_report_gives_RERUN(self):
        code, out = self.fx.check()
        self.assertEqual(code, 1, out)
        self.assertIn("seal missing", out)

    def test_other_session_file_gives_RERUN(self):
        self.fx.seal()
        other = os.path.join(os.path.dirname(self.fx.transcript), OTHER + ".jsonl")
        shutil.copy(self.fx.transcript, other)
        code, out = self.fx.cli("check", self.fx.report, "--transcript", other)
        self.assertEqual(code, 1, out)
        self.assertIn("different session file", out)


if __name__ == "__main__":
    unittest.main()
