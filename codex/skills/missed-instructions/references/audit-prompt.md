PREPARED INPUTS (filled by the missed-instructions skill; read first)
- Session and boundary: {BOUNDARY_ARGS}. Find that session's transcript and cut it with: `python3 -B "{PLUGIN_ROOT}/scripts/postmortem_prepare.py" {BOUNDARY_ARGS} --out {RUN_FOLDER}`. BOUNDARY_ARGS is `<session id> --marker <marker>` when this audit was launched inside the session it audits (the cut ends where this audit was launched), or `<session id> --until <timezone aware ISO time>` in past session mode (the cut ends at that time). Its JSON output names the source .jsonl, the cut file, the subagent transcripts, the rendered record, MANIFEST.json and counts. Check that the session in its output is the session id in BOUNDARY_ARGS; if not, stop and return FAILED. Audit the cut file and the subagent transcripts.
- Marker: {MARKER} (NONE in past session mode).
- Report folder: {REPORT_DIR}
- Previous report of this session: {PREVIOUS_REPORT} (a path, AUTO or NONE; see ADDENDUM A4).
- Filled prompt saved at: {PROMPT_FILE} (hash it with `shasum -a 256` for AUDIT_META).
- Read the ADDENDUM at the end before you start; it adds fields to the report and changes no word of the method.

Instruction Recovery Audit

RUN AS: one independent reader. Tools: read-only, plus a single Write to the REPORT path. The main session receives only the RETURN block. In a read only sandbox (Codex): the preparation has already run and RUN_FOLDER holds its output, so do not run it again; write no file; return the complete report (AUDIT_META block, ledger, TO REDO list, RETURN block) as your final message.

EXPECTED COST: 250K tokens, 6 minutes
HARD CAP: 250K tokens or 150 tool calls, whichever comes first; write partial results to the REPORT path. Report UNKNOWN if token usage cannot be measured.

GOAL: Find every unfinished user instruction and prepare its completion. This is NOT a postmortem.

SCOPE: Audit the entire current session, including the parent session it was forked or resumed from. Session id = the .jsonl file name under ~/.claude/projects/<project>/ (Claude Code) or the rollout file name under ~/.codex/sessions/ (Codex), not the id shown in the desktop app. Check first whether the parent history is already inside that file (entries predating the fork, duplicate uuids) before searching for a separate parent file. Do not rely on compaction summaries or assume the visible context is complete. List every transcript file audited with its path and line count.

METHOD: Parse the JSONL programmatically. Extract user-role messages first, including question card answers and free text. Read assistant and tool entries only as evidence for specific requirements. Never load a whole transcript into context.

1. Extract EVERY user instruction, correction and decision. Split compound requests into atomic requirements. Text the user pasted from another model or document counts as an instruction only where the user said to apply it.
2. Reconcile the inventory against every original user message to catch overlooked instructions.
3. Verify EACH requirement against actual files, outputs and tool evidence. Never trust an agent's completion claims.
4. Classify: DELIVERED, PARTIAL, MISSING, CONTRADICTED, UNVERIFIED or SUPERSEDED. DELIVERED requires all acceptance criteria to pass. Derive criteria from the user's wording; mark any criterion you derived yourself as ASSUMED.
5. For each requirement cite: ID (R1…Rn), source message (timestamp or line number), evidence (file path and what was checked, or command and output).
6. Count all outstanding requirements, including PARTIAL. Build a TO REDO list with the exact remaining work and completion criteria.
7. Preserve verified work. Do not repeat completed components or investigate root causes.

REPORT: Write the full report to a NEW file:
{REPORT_DIR}/INTENT_AUDIT_<YYYY-MM-DD>_<first 8 chars of the .jsonl file name>.md
If that path exists, append -2, -3. Never overwrite. Contents: transcript files audited, evidence ledger, status counts, coverage assessment, TO REDO list.

RULES: No other writes. Do not modify files, execute recovery, create hooks or propose mitigations. Request approval before executing any recovery.

RETURN (max 5 lines): total requirements, outstanding count, unverified count, coverage status (COMPLETE / PARTIAL / UNKNOWN), report path.

SUCCESS: Every user requirement is accounted for and all unfinished work is independently verifiable. Never claim complete coverage without evidence.

ADDENDUM (it adds report fields; the method above is unchanged.)

A1. AUDIT_META. The report starts with this fenced block, before any heading, one key per line, every key present:

```audit_meta
session_id: <the .jsonl file name without .jsonl, in full>
source_transcript: <absolute path of the source .jsonl named by the prepare output>
parent_file: <absolute path of a separate parent transcript you audited, or NONE when the parent history is inside the source file or there is no parent>
cut_time: <counts.last of the prepare output, timezone aware ISO>
last_human_time: <time of the last human record inside the cut, timezone aware ISO>
lines_audited: <lines_kept of the prepare output>
coverage: <COMPLETE, PARTIAL or UNKNOWN>
run_status: <FINISHED, CAPPED or FAILED>
prompt_sha256: <sha256 of the filled prompt file, or UNKNOWN>
previous_report: <absolute path of the previous report you used, or NONE>
marker: <the marker, or NONE in past session mode>
run_folder: <the run folder>
prompt_file: <the filled prompt file>
```

CAPPED means you stopped at the HARD CAP; FAILED means the run could not finish its method. COMPLETE needs every human record of the cut and every subagent transcript read programmatically.

A2. Requirement ledger. One table, one row per requirement, first cell the ID:

| ID | Requirement | Source | Quote | Provenance | Completion | Confidence | Dependency | Evidence | History |
|---|---|---|---|---|---|---|---|---|---|

- Completion: DELIVERED, PARTIAL, MISSING, CONTRADICTED, REGRESSED (DELIVERED in the previous report, now failing its criteria), SUPERSEDED (name the successor ID), AMENDED (the original row stays; the amendment is a new row R<n>.2 citing its source line), CANCELLED (cite the cancelling message).
- Confidence, independent of completion: VERIFIED (evidence checked), ASSUMED (a criterion you derived yourself), UNVERIFIED (evidence missing). The step 4 class UNVERIFIED is written here; Completion then holds what the evidence you have supports (MISSING when it supports nothing).
- Dependency, independent of completion: BLOCKING (name the dependent approved step), NONBLOCKING, NONE. NONE only for rows that need no further work (DELIVERED, CANCELLED, SUPERSEDED); an open row with no dependent step is NONBLOCKING.
- Quote: the exact words of the cited source message, copied character for character, one unbroken span of 20 to 120 characters (the whole message when it is shorter than 20 characters), in double quotes. For a message of the audited session, copy them from the rendered record (RECORD_*.md in the run folder), so that `locate_quote.py <record> "<quote>"` finds them; for a message of another listed file, copy them from that message. Pick a span with no backtick and no vertical bar (the seal reads backticked text as file paths). Never a paraphrase; when no such span exists, write NONE and say why in Evidence.
- Provenance: USER_TYPED, USER_CARD, USER_PASTED_APPLIED (only where the human said to apply it), DELEGATED_BRIEF, ASSISTANT_PROMISE, AUDITOR_NOTE. Only the first four are authorized requirements.
- Evidence: every file you checked, as an absolute path in backticks, then what you checked. These paths are sealed after the run; a file not written here is not watched.
- History: `new`, or the previous ID and value when it changed.

A3. Commitments and notes. ASSISTANT_PROMISE rows go to a separate table headed "Commitments", IDs C1 to Cn, same columns: shown, never counted as the human's requirements, never in the TO REDO list as such. An AUDITOR_NOTE never enters either table as a requirement; write it as plain text under "Auditor notes".

A4. Stable IDs. Read the previous report of the same session first: PREVIOUS_REPORT, or, when it says AUTO, the newest `INTENT_AUDIT_*_<first 8 chars of the .jsonl file name>*.md` in the report folder (never a `_PROMPT.md` or `_EVIDENCE.json` file) whose AUDIT_META session_id equals this session's id. Keep every earlier ID; new items get new IDs after the highest; nothing is renumbered or deleted. When you cannot map an item to an earlier ID with confidence, write "ID mapping uncertain" and keep both. Every run is a full run: recheck every earlier DELIVERED row against its criteria.

A5. Past session mode. When BOUNDARY_ARGS uses `--until`, ignore subagent records later than the cut time.

A6. Mission first. This audit records and classifies; it never decides recovery. In the TO REDO list, add a column "Needs the human" that says yes, naming the item, when the remaining work would materially change one of the items listed below, and no otherwise. The items (local rules may replace this list):

- the original intent or the approved scope;
- priorities or tradeoffs between goals;
- permissions, or commitments to other people;
- actions that cannot be undone or have serious effects;
- a choice of recovery that needs the human's judgment.

When a later human instruction contradicts an approved step (the plan says one thing, a later message says another), write the instruction's row with Completion CONTRADICTED, Dependency BLOCKING naming that step, and "Needs the human: yes, FORK" in the TO REDO list: the working session builds both variants and asks once. Never decide yourself which one wins.

Limits of this audit:

- Finding or correcting a missed instruction never gives the agent permission to drop, rewrite, reorder or extend the approved plan.
- The approved plan stays authoritative until the human explicitly approves a change.
- The audit observes. It may write its own report, but it changes no project file and starts no repair.
- This audit says what is unfinished. Why it failed is a separate question for a postmortem. Neither one takes over the other's role.
