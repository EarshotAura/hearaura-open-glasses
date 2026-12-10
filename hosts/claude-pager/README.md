# claude-pager (draft 0.6, simulator only)

Claude Code hooks that put short permission requests on the glasses and
show notices there. They talk only to [agent-host](../agent-host/README.md)
on `127.0.0.1:8773`. Python 3 standard library only. To try them in a test
project, see [INSTALL.md](INSTALL.md).

| Script | Hook event | What it does |
|---|---|---|
| `guard-hook.py` | PreToolUse, every tool | Denies gate-admin actions. Never allows, asks or defers. |
| `pager-hook.py` | PermissionRequest, Bash | Shows a short Bash command on the glasses; a nod plus a tap allows it. |
| `notify-hook.py` | Notification, Stop, PostToolUseFailure (Bash) | Display only: status cards and a TEST FAIL alert. |

The logic is in `claude_pager.py`; the three scripts are thin wrappers.

## pager-hook.py

1. **Not live means no decision.** It first asks agent-host `GET /state`
   (1 s timeout). If agent-host is not running, the link is not live or the
   sensors are stale, it prints nothing and the terminal dialog handles the
   request as usual. You are never locked out at the keyboard.
2. **Only short Bash commands are approvable.** The whole command must be
   printable ASCII with no newline, at most 42 characters, and fit rows 2
   and 3 of the card exactly as typed, together with a `cwd:<dir>` marker
   (row 3 when the command fits row 2, else the title). The command is
   never cut. A folder name too long for its row is cut and ends in `~`
   (`cwd:hearaura-open-gl~`); if fewer than 8 of its characters would
   show, or the name has its own `~`, the request goes to `SEE SCREEN`.
   A trailing space, or a space on either side of the row 2 / row 3 break,
   is not approvable either, because padding makes it invisible. Anything else shows a display-only `SEE SCREEN` card and falls through to
   the terminal. Most requests end at the terminal.
3. **Refused before it was queued means no decision.** agent-host answers
   400, 411, 413, 415, 422 or 503 `queue_full` before anything is drawn, so
   the hook prints nothing and the terminal handles the request.
4. **Once a prompt is sent, only an approval allows.** An explicit deny, the
   30 s TTL, stale sensors, link loss, a different prompt answered, a host
   error, a bad reply or the hook's own 140 s timeout all print deny with a
   message. The allow output is exactly
   `{"hookSpecificOutput":{"hookEventName":"PermissionRequest","decision":{"behavior":"allow"}}}`,
   never with `updatedInput` or `updatedPermissions`.
5. **Gate-admin requests are denied** before anything is shown (the same
   check as the guard).

Row 4 of every card reads `TERMINAL ALSO LIVE`: whether the interactive
terminal dialog races a running hook is not yet verified, so treat an
answer from either side as final.

## guard-hook.py

Denies any tool call whose input (every key and string, and its JSON form,
case-insensitive, also with quotes and backslashes removed) contains
`:8785`, `/v1/arm`, `promote`, `/v1/release`, `estop/clear`, `estop.clear`,
`estop_clear`, `live_hardware`, `confirm_hardware_estop`,
`x-graft-clear-token`, `graft-clear.token`, `GRAFT_CLEAR_TOKEN` or
`hardware_estop_present`, or that sets a `live` flag (`live: true`,
`live=true`, `--live`) while naming `bob`. It also denies every
graft-robotics or robot-gate MCP tool except `get_cell_status`,
`get_scene_marks`, `explain_deny_code` and `run_compliance_check`.
`software_hold` is denied too: it latches a HOLD on the real gate, and only
the gate operator can release one. If it cannot read its input it denies.

`:8785` blocks every agent call to robot-gate from these sessions, GETs
included: agents reach the gate only through agent-host. A session with
this hook also cannot edit files that contain these strings (this repo's
own docs, for one), so use it in a separate test project.

The guard is a tripwire for agent mistakes, not a security boundary. A
command can always hide a port or a route from a text match. robot-gate
does its own checks. This is software with no PL or SIL credit; it is not
an emergency stop and never replaces the hardwired one.

## notify-hook.py

Always exits 0, prints nothing and finishes within 2 s (one `POST /notify`
with a 1 s timeout, errors ignored).

- Notification: card in slot 3, `CLAUDE <label>`, the first 21 characters
  of the message, 60 s.
- Stop: card in slot 3, `DONE <label>`, 15 s.
- PostToolUseFailure: an alert `TEST FAIL <label>` with the `Exit code N`
  line, only for Bash commands that look like a test run, and not for
  interrupts.

`<label>` is the last 6 letters or digits of the Claude session id.

## Tests

- `tests/test_claude_pager.py` (run by `sh tests/run_all.sh`) uses a stub
  agent-host and the real agent-host core on a free loopback port. It
  covers the exact JSON shapes, every hard-deny pattern denied even when
  the wearer nods, not live giving no decision, every error after the
  prompt is sent giving deny, the card layouts and SEE SCREEN fall-through,
  and the notices.
- `tests/live_claude_pager.py <empty dir>` is one real `claude -p` run, by
  hand. It writes project-scoped settings into that dir only and uses the
  real agent-host core with a scripted wearer: one command approved on the
  glasses, one denied, and `echo estop/clear` denied by the guard.
  `CLAUDE_PAGER_AGENT_HOST` points the hooks at the test port; it must be
  an `http://` loopback URL.
