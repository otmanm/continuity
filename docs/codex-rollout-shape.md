# Codex rollout shape (observed 23 Nov 2026, codex-cli 0.166 to 0.171.0)

One JSON object per line: `{"timestamp", "ordinal", "type", "payload", ...}`. The first line is `type: session_meta` (about 28 KB: instructions, tools, `cwd`). Other top level types: `response_item`, `event_msg`, `turn_context` (carries `cwd`), `world_state`, `token_usage_record`, `compacted`, `inter_agent_communication_metadata`, `retained_context`.

Human and model text: `response_item` with `payload.type: message`, `payload.role` = `user`, `developer` or `assistant`, `payload.content` = list of `{type: input_text | output_text, text}`. Codex also writes AGENTS.md text, skills and environment context as `role: user`; `make_record.codex_user_kind` tells those apart from typed text. Approval reviewer ("guardian") sessions carry host written briefs as `role: user` that this rule counts as typed.

Tool calls: `payload.type: custom_tool_call` (`name`, `input`; today almost always `exec`, whose input is JavaScript calling `tools.*`) or `function_call` (`name`, `arguments`; seen names include send_message, wait_agent, spawn_agent, request_user_input). Each is answered by a `*_output` record with the same `call_id`. A card answer can arrive as the `function_call_output` of `request_user_input`: `{"answers": {<id>: {"answers": [text]}}}`.

Edits: `apply_patch` text (`*** Add File:`, `*** Update File:`, `*** Delete File:`, `*** Move to:`) often sits inside a JavaScript string with escaped newlines, and its paths are often relative to the session's `cwd`.

Compaction: top level `compacted`, or (newer builds) `response_item` with `payload.type: compaction`. Other payload types (`reasoning`, `agent_message`, `additional_tools`, `configuration_update`) carry no human input.

`scripts/codex_transcript.py` maps these records to the Claude record shape the audit helpers read. Not seen: a file written by a script's own code without a redirect, cp, tee or patch target; the rollouts of agents that Codex spawns. JavaScript text can add a junk written path, which errs toward RERUN.
