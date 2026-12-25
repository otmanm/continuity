---
name: missed-instructions
description: Find every unfinished user instruction in the current session and prepare its completion, using an independent read only reader that rebuilds the instruction list from the full transcript and checks each one against files. Use when the local rules start it at the end of a handoff or closeout of a long session, or when the human asks to recheck missed instructions. Writes one Markdown report and returns at most five lines. Not a postmortem; never fixes anything itself.
---

# Missed instructions

Rebuild what the human asked for from the full verbatim record, check each requirement against the real files, and list what is still open. The human reads five lines; the report waits in a file.

## Local rules (step 0)

Before step 1, look in the folder named by the environment variable `CONTINUITY_LOCAL_DIR` (default `~/.config/continuity`). If `common.md` or `missed-instructions.md` exists there, read it. Its rules add to this skill; where a block says it replaces a section of this skill, follow the block instead of that section. If neither file exists, run this skill as written.

## When it runs

1. When the local rules start it (for example at the end of a handoff or closeout), or on an explicit request.
2. In one independent reader (a separate agent session), never in the main session's context: the main session receives only the RETURN block. How to start it: Claude Code, a task agent with its own model setting; Hermes, one read only delegated task; Codex, in three steps: (a) the main session runs the preparation of step 3 itself, giving the rollout file path (`~/.codex/sessions/.../rollout-*.jsonl`) as the session together with `--until <timezone aware ISO time>`, instead of `--marker` (the marker search reads Claude Code folders only); (b) it starts the reader with `codex exec -m <model> --sandbox read-only -o <report path> "<filled prompt>"`; (c) the reader returns the whole report as its final message, which `-o` saves at the report path. A read only reader cannot create the run folder or write the report, which is why steps (a) and (c) differ from Claude Code.
3. It audits; it never executes recovery. Recovery is a separate decision by the human.
4. Past session mode: `/continuity:missed-instructions <session id> --until <timezone aware ISO time>` audits a finished session from another session (useful for a postmortem). No marker is written; the cut ends at that time.

## Workflow

1. **Marker.** In the same message as the launch, write a marker of the form `pm-req-<8 hex>` in your own text. Invent the 8 lowercase hex characters yourself; never produce them with a command, or the marker lands in a tool result and is not found. Past session mode has no marker.
2. **Brief.** Fill every placeholder of `references/audit-prompt.md`: BOUNDARY_ARGS (`<this session's id> --marker <marker>`, or in past session mode `<session id> --until <time>`), MARKER (or NONE), RUN_FOLDER (a new folder under `$TMPDIR/continuity-missed-instructions/`, named `<marker or session id>_<UTC time>`; do not create it, the script does), REPORT_DIR (the folder the local rules name; if none, `intent-audits/` in the project folder, created if needed; tell the human before the first report whether git would track it, because the report quotes their messages), PLUGIN_ROOT (`<PLUGIN_ROOT>`), PREVIOUS_REPORT (the last report of this session when you know it, else AUTO), PROMPT_FILE (`<RUN_FOLDER>.prompt.md`, beside the run folder). Check that no `{[A-Z_]+}` token remains, save the filled prompt as PROMPT_FILE, and show it to the human before the launch.
3. **Launch.** One independent reader (local rules may name the model; otherwise use the current one), with the filled prompt as its whole brief. The reader runs `python3 -B "<PLUGIN_ROOT>/scripts/postmortem_prepare.py" <BOUNDARY_ARGS> --out <run folder>` to find the transcript (parent history included; Claude Code helper transcripts included; agents spawned by Codex write separate rollouts, which are not read), cut it at the boundary, render the record and count it, then follows the method verbatim.
4. **Seal.** When the report exists: save a copy of the filled prompt beside it as `<report stem>_PROMPT.md`, then run `python3 -B "<PLUGIN_ROOT>/scripts/mi_change_check.py" seal <report>`. It writes `<report stem>_EVIDENCE.json` (hash and size of every file the ledger cites and every file in the run's MANIFEST.json, plus the boundary position) and never overwrites. If the seal fails, say so in one line; the next check then answers RERUN.
5. **Return.** Relay the reader's RETURN block (at most five lines) and the report link. No table, never the report itself.

## Reuse or rerun

A caller that already has a report for this session (a checkpoint or a postmortem) asks the helper instead of guessing:

- `python3 -B "<PLUGIN_ROOT>/scripts/mi_change_check.py" check <report> --transcript <this session's .jsonl>` prints `REUSE` or `RERUN` with its reasons. REUSE only when nothing material changed since the seal: no human message or card answer, no sealed file changed, no new file written outside the exclusion list, no compaction, fork, resume or handoff, and a FINISHED report with COMPLETE coverage. Anything unreadable means RERUN.
- `... check <report or NONE> --postmortem --session <id> --transcript <source .jsonl> --window-end <time> [--attempt 2]` prints `VALID`, `RERUN` or `PROCEED_PARTIAL` for a postmortem (one rerun at most).

## After the audit

The report is evidence to classify, never permission to replan. The approved plan stays authoritative.

- Four operations stay apart: detection and verification belong to the auditor; classification is the ledger fields (completion, confidence, dependency, provenance); recovery belongs to the session doing the work, and only inside the approved plan.
- Record the findings by linking the report. Continue the authorized work that no BLOCKING row touches; pause only the step a BLOCKING row names.
- A NONBLOCKING missed item is done after the approved steps already under way, in their order, without a question, unless it touches the escalation list (section A6 of `references/audit-prompt.md`, or the local rules).
- Never start a fix from an ASSUMED or UNVERIFIED row. Never undo DELIVERED work without asking. Commitments (ASSISTANT_PROMISE) and auditor notes are never acted on as the human's requirements.
- Ask one plain words question when a fix would change the plan or touches the escalation list; the step it touches waits, the rest continues.
- Fork rule. When a later human instruction contradicts an approved step and the work is reversible, do not stop and wait: build both variants of that step, each in its own place (a `variants/A_latest_words/` and `variants/B_original_plan/` folder beside the step's output, or two branches), each capped at the step's own size and never more than 50K tokens; A follows the newest instruction, B the approved plan. Continue every step the fork does not touch. Then ask one plain words card, at the next checkpoint or at the end of the plan, showing both finished results; apply only the chosen one to the real output, keep the other in `variants/` (never deleted without the human's yes), and record the choice where the local rules say, or in the project's decision file. External or irreversible actions (sends, payments, publications, deletions) are never built ahead: they wait for the human's answer.
- After a fix, the next check is a RERUN by design (the fix writes files). That audit must show every earlier ID still present, no REGRESSED row, and the plan's remaining steps unchanged.
- If an audit fails or hits its cap: one line with its coverage and status; keep the last valid report; no retry and no audit of the audit.

## Never

- Never fix, rerun or edit anything the audit finds. List it; the human decides.
- Never rely on compaction summaries or the visible context; the transcript is the source.
- Never claim complete coverage without evidence.
- Never overwrite an earlier report or seal.
- Never run more than one audit per checkpoint.
