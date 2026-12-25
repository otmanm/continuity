#!/usr/bin/env python3
"""
Tests for codex_transcript.py: Codex rollout records read by the audit helpers.

The fixture tests/fixtures/codex-rollout-mini.jsonl follows the shape in docs/codex-rollout-shape.md:
one session_meta, one developer message, one AGENTS.md text injected as role user, two typed human
messages, one exec tool call that writes two files, one assistant message holding the audit marker,
and one compaction record. No model, no network.

Run: python3 -I scripts/test_codex_transcript.py -v
"""
import json, os, shutil, subprocess, sys, tempfile, unittest

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
FIXTURE = os.path.join(os.path.dirname(HERE), "tests", "fixtures", "codex-rollout-mini.jsonl")
CLAUDE_FIXTURE_LINE = {"type": "user", "timestamp": "2026-11-20T10:00:00Z", "uuid": "u1",
                       "message": {"role": "user", "content": "hello"}}

import codex_transcript as ct  # noqa: E402
import mi_change_check as mi  # noqa: E402


class CodexReader(unittest.TestCase):
    def setUp(self):
        self.recs = mi.read_records(FIXTURE)

    def test_detects_codex_and_not_claude(self):
        self.assertTrue(ct.is_codex_rollout(FIXTURE))
        d = tempfile.mkdtemp()
        try:
            p = os.path.join(d, "claude.jsonl")
            with open(p, "w") as f:
                f.write(json.dumps(CLAUDE_FIXTURE_LINE) + "\n")
            self.assertFalse(ct.is_codex_rollout(p))
            self.assertEqual(mi.read_records(p)[0][1]["uuid"], "u1")
        finally:
            shutil.rmtree(d)

    def test_one_triple_per_line_raw_kept(self):
        with open(FIXTURE, "rb") as f:
            raws = f.readlines()
        self.assertEqual([i for i, o, raw in self.recs], list(range(1, len(raws) + 1)))
        self.assertEqual([raw for i, o, raw in self.recs], raws)

    def test_only_typed_messages_count_as_human(self):
        kinds = [(i, mi.human_kind(o)) for i, o, raw in self.recs if mi.human_kind(o)]
        self.assertEqual(kinds, [(4, "typed message"), (9, "typed message"), (13, "card answer or refusal")])

    def test_card_answer_from_request_user_input_output(self):
        o = self.recs[12][1]
        self.assertIn("Keep v7", str(o["message"]["content"]))

    def test_exec_writes_are_seen(self):
        writes = set()
        for i, o, raw in self.recs:
            if o and o.get("type") == "assistant":
                writes |= mi.written_paths(o)
        # Shell redirect, a patch target at a line start, and a patch target inside a JavaScript string
        # (escaped \\n) given relative to the session's cwd. A JavaScript arrow may add a junk path:
        # that errs toward RERUN, never toward a false REUSE.
        need = {"/Users/someone/work/report.md", "/Users/someone/work/notes.md", "/Users/someone/work/docs/plan.md"}
        self.assertTrue(need <= writes, writes)

    def test_compaction_seen(self):
        # top level "compacted" (line 8) and response_item payload "compaction" (line 11)
        self.assertEqual([i for i, o, raw in self.recs if mi.is_compaction(o)], [8, 11])

    def test_marker_boundary_is_the_assistant_line(self):
        line, uuid, ts = mi.boundary({"marker": "pm-req-1a2b3c4d"}, self.recs)
        self.assertEqual((line, uuid, ts), (7, "m4", "2026-11-20T10:00:20.000Z"))


class PostmortemPrepareOnCodex(unittest.TestCase):
    def test_counts_and_manifest_through_the_command_line(self):
        d = tempfile.mkdtemp()
        try:
            out = os.path.join(d, "run")
            r = subprocess.run([sys.executable, "-I", os.path.join(HERE, "postmortem_prepare.py"), FIXTURE,
                                "--until", "2026-11-20T10:00:35Z", "--out", out], capture_output=True, text=True)
            self.assertEqual(r.returncode, 0, r.stderr)
            res = json.loads(r.stdout)
            self.assertEqual(res["counts"]["typed_messages"], 1)
            self.assertEqual(res["counts"]["compaction_summaries_excluded"], 1)
            self.assertEqual(res["counts"]["assistant_responses"], 2)
            # Same rule as for Claude: the manifest lists structured file writes (Write, Edit, patch targets),
            # not shell redirects; mi_change_check's written_paths covers redirects separately (test above).
            with open(res["manifest"]) as fh:
                self.assertEqual([x["path"] for x in json.load(fh)], ["/Users/someone/work/notes.md"])
        finally:
            shutil.rmtree(d)


if __name__ == "__main__":
    unittest.main()
