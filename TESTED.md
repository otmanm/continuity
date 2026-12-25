# Tested

## Missed instructions, 2026-12-25 (version 0.2.2)

Installed from a local copy of this repository into an empty Claude Code configuration folder. The installed files were compared with the source and were equal. The two sessions below then loaded that installed copy with the author's own settings and plugins switched off. macOS, Claude Code 2.1.358, model Sonnet 5.6.

| Test | What was planted | Result |
|---|---|---|
| Unfinished request | The session made three files and reported all three done. One file was then moved away | Found: 3 requests, 1 outstanding, the right one |
| Control | Nothing missing | 3 requests, 0 outstanding, no false alarm |
| Automated tests | 35 tests in three files, plus the 12 checks of the example | All pass |

A first run failed: it audited a different session of the same user. Newer Claude Code versions write an extra record that hid the right session, and an older session held the same marker. Both causes are fixed, and six tests cover them. After these runs, file permissions and key redaction were fixed too; the automated tests were repeated, the two sessions were not.

Not tested: a long real session with this version, the Codex copy, Linux and Windows. Each case above ran once.

## Clean install from GitHub, 2026-10-25

The two install commands from the README were run on the author's Mac against the public repository, in an empty Claude Code configuration folder (`CLAUDE_CONFIG_DIR` set to a new scratch folder). The author's own Claude setup was not used and its plugin files kept the same hash before and after.

| Step | Command | Result |
|---|---|---|
| 1 | `claude plugin marketplace add otmanm/continuity` | Cloned https://github.com/otmanm/continuity.git, "Successfully added marketplace: agent-continuity" |
| 2 | `claude plugin install continuity@agent-continuity` | "Successfully installed plugin: continuity@agent-continuity (scope: user)" |
| 3 | `claude plugin list` | `continuity@agent-continuity`, version 0.2.0, enabled |
| 4 | `python3 examples/check_example.py`, run inside the installed copy | `ALL 12 CHECKS PASS` |

Environment: macOS 27.0.1, Claude Code 2.1.310, Python 3.14.2. The installed copy holds the four skills: checkpoint, context-closeout, conversation-record, handoff.

The test ran on version 0.2.0, the version on GitHub at the time. Version 0.2.1 changes only the README, the CHANGELOG, the version number and one comment.

## Not tested yet

- Linux and Windows.
- The skills running inside a real Claude Code session after this clean install.
- The Codex copies installed on a machine other than the author's.
