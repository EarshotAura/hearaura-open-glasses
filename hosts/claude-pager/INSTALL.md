# Trying the pager in a test project

These steps add the hooks to **one test project only**. Do not put them in
`~/.claude/settings.json` until the test week is over.

## 1. Make a test project

Two placeholders are used below. Set them once in your shell:

```bash
export OG_ROOT=/path/to/hearaura-open-glasses   # your checkout of this repo
export PROJECT_DIR=/path/to/pager-test          # a new, empty test project
```

```bash
mkdir -p "$PROJECT_DIR/.claude"
cd "$PROJECT_DIR"
git init -q
```

## 2. Add the hooks (project scope)

Copy [`settings.example.json`](settings.example.json) to
`$PROJECT_DIR/.claude/settings.json` and replace
`/ABSOLUTE/PATH/TO/hearaura-open-glasses` with the real path of your
checkout, for example:

```bash
sed "s#/ABSOLUTE/PATH/TO/hearaura-open-glasses#$OG_ROOT#" \
  "$OG_ROOT/hosts/claude-pager/settings.example.json" \
  > "$PROJECT_DIR/.claude/settings.json"
```

If the project already has a `.claude/settings.json`, merge the `hooks`
block by hand instead of overwriting it.

What the settings do:

- `PreToolUse` (every tool, `onFailure: block`): `guard-hook.py`.
- `PermissionRequest` (Bash, `timeout: 150`): `pager-hook.py`. 150 s is
  above the hook's own 140 s limit, so the hook always answers before
  Claude Code kills it.
- `Notification`, `Stop`, `PostToolUseFailure` (Bash): `notify-hook.py`.

## 3. Start the simulator and agent-host

```bash
python3 "$OG_ROOT"/hosts/sim/bridge.py --sim
# open the printed http://127.0.0.1:8765/#t=<token> URL in your desktop browser
python3 "$OG_ROOT"/hosts/agent-host/agent_host.py \
  --decision-log "$PROJECT_DIR/decisions.jsonl"
```

The decision log records who answered each prompt and how, so you can tell
a glasses approval from a terminal one afterwards. Keep the simulator tab in
front: a background tab may stop sending sensors, and then every request
goes to the terminal.

On the Pi, open the bridge page from your desktop over
`ssh -L 8765:127.0.0.1:8765`. In the Agent Input panel, Nod then Tap
approves. The panel has no deny button yet: to deny, let the 30 s TTL run
out (that denies) or answer at the terminal.

## 4. Start Claude Code in the test project

```bash
cd "$PROJECT_DIR"
claude --setting-sources project --permission-mode manual
```

The pager only sees requests that reach a permission prompt.

- `--permission-mode manual` matters most. In auto mode Claude Code
  approves commands it judges safe (a `touch`, for example) without asking,
  so nothing reaches the glasses. Shift+Tab in a running session also
  changes the mode.
- `--setting-sources project` keeps your user settings (allow rules, other
  plugins' hooks) out of this one session. graft-robotics plugin 0.6.4 and
  older answered `allow` for every Bash, Write and Edit call it did not
  flag, which also kept the prompt away; 0.6.5 passes those calls through.

The first interactive start in a new folder asks you to trust it.

## 5. What to expect

- A short Bash command (at most 42 characters, plus a `cwd:` marker; a long
  folder name is cut and ends in `~`) shows on the glasses with `TERMINAL ALSO LIVE`. Nod, then tap
  within 2 s, at least 1 s after it appears, to allow. The terminal dialog
  may also be live; answer on either side.
- Long commands and other tools show a `SEE SCREEN` card and are answered
  at the terminal only.
- With the glasses not live (simulator tab closed, agent-host stopped), the
  terminal handles everything as usual.
- Any tool call that mentions the gate port `:8785`, arm, promote, release,
  estop clear, the clear token, `live_hardware` or Bob's live flags is
  denied by the guard. Agents reach the gate only through agent-host.

## Removing it

Delete the `hooks` block (or the whole file) from
`$PROJECT_DIR/.claude/settings.json`.

HOLD and the pager are software with no PL or SIL credit. They are not an
emergency stop and never replace the hardwired one.
