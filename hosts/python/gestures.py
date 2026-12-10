"""Head-gesture detector for the draft 0.6 pager (stdlib only, pure functions).

`detect()` takes a window of head pose samples plus pager inputs and says
whether they add up to an approval or a HOLD request. It keeps no state
between calls and does no I/O: the host owns the clock, the prompt, the
nonce, sensor freshness and whether a robot move is in flight. Call it again
with the newest window whenever a sample or an Events input arrives, and act
only on results newer than the last one you used.

Rules (PLAN W2 and docs/PROTOCOL.md, draft 0.6):

- Approval needs a nod plus a deliberate second input: an `APPROVE ... tap`
  at or after the nod, or a second nod, within 2 s. The two nods of a
  nod+nod come from the same source (both from Sensors, or both
  `APPROVE ... nod` events), because one physical nod can arrive both ways. Only nods that start
  after the prompt has been on screen for 1 s count. One input alone never
  approves.
- Glasses with no head motion (About `motion: false`, for example the Even
  Realities G2 through hosts/even-g2) approve with one deliberate double
  tap, `APPROVE ... double`, with the prompt on screen for at least 1 s.
  Their HOLD is `HOLD 0 <seq> swipe`. Neither modifier comes from glasses
  that report head motion.
- HOLD is a double shake: two shakes, each with at least 3 fast yaw
  reversals and at least 25 degrees of yaw span, the second finishing within
  2 s of the first. It is reported only when `robot_session` is true (a robot
  card is on screen or a move is in flight). `HOLD 0 <seq> long|triple` maps
  to the same HOLD. A HOLD never answers a prompt; when both appear, HOLD
  wins and no approval is reported.

HOLD here is a software request with no PL or SIL credit. It is not an
emergency stop and does not replace one.

The thresholds start from GraftAssist's HeadGestureDetector (nod depth 9
deg, return 6 deg) and are tightened for the pager. They have been tested
only on synthetic traces (tests/test_gestures.py). Recorded traces from the
first hardware run replace the synthetic ones.

Pose units: degrees. Yaw grows turning right; pitch is negative looking
down (a nod dips pitch, then brings it back). Yaw wraps are unwrapped here.
"""
from dataclasses import dataclass
import struct

__all__ = ["Thresholds", "DEFAULT", "Result", "detect", "find_nods", "find_shakes",
           "sample_from_report"]


@dataclass(frozen=True)
class Thresholds:
    # Samples further apart than this split the trace; nothing spans a gap.
    max_gap_s: float = 0.35
    # Nod: pitch dips at least nod_depth_deg below the level just before it
    # and comes back at least nod_return_deg within nod_half_s each side of
    # the bottom, start to end in nod_max_s. A glance down at the HUD dwells
    # at the bottom, so it fails the half-window or the total-time limit.
    nod_depth_deg: float = 9.0
    nod_return_deg: float = 6.0
    nod_half_s: float = 0.4
    nod_max_s: float = 0.7
    # Yaw must stay quiet during a nod (GraftAssist allowed 14).
    nod_max_yaw_span_deg: float = 8.0
    # Approval pairing.
    prompt_min_visible_s: float = 1.0
    pair_window_s: float = 2.0
    # Shake: yaw turning points found with this hysteresis.
    shake_hysteresis_deg: float = 5.0
    shake_min_swing_deg: float = 10.0
    shake_max_half_swing_s: float = 0.5
    shake_reversals: int = 3
    shake_min_span_deg: float = 25.0
    hold_window_s: float = 2.0


DEFAULT = Thresholds()

APPROVE_MODIFIERS = ("tap", "nod", "double")
HOLD_MODIFIERS = ("long", "triple", "swipe")


@dataclass(frozen=True)
class Result:
    action: object = None          # "approve", "hold" or None
    gesture: object = None         # "nod+tap", "nod+nod", "double_tap", "shake+shake", "long", "triple", "swipe"
    at: object = None              # time of the deciding input, seconds
    nods: tuple = ()               # (start_s, end_s) of every nod found
    shakes: tuple = ()             # completion time of every shake found
    approvals: tuple = ()          # (at_s, gesture), earliest first
    holds: tuple = ()              # (at_s, gesture), earliest first
    hold_suppressed: bool = False  # a HOLD gesture was seen outside a robot session


def sample_from_report(t_s, raw):
    """(t, yaw_deg, pitch_deg) from a Sensors notify (PROTOCOL.md bytes 0..3)."""
    raw = bytes(raw)
    if len(raw) < 8:
        raise ValueError("a Sensors report is at least 8 bytes")
    yaw_cd, pitch_cd = struct.unpack_from("<hh", raw, 0)
    return (float(t_s), yaw_cd / 100.0, pitch_cd / 100.0)


def _runs(samples, th):
    """Splits time-sorted samples into gap-free runs, unwrapping yaw."""
    runs, cur = [], []
    last_t = None
    yaw_offset = 0.0
    last_raw_yaw = None
    for s in samples:
        t, yaw, pitch = float(s[0]), float(s[1]), float(s[2])
        if last_t is not None and t <= last_t:
            raise ValueError("samples must be sorted by strictly increasing time")
        if last_t is not None and t - last_t > th.max_gap_s:
            if cur:
                runs.append(cur)
            cur = []
            yaw_offset = 0.0
            last_raw_yaw = None
        if last_raw_yaw is not None:
            d = yaw - last_raw_yaw
            if d > 180.0:
                yaw_offset -= 360.0
            elif d < -180.0:
                yaw_offset += 360.0
        last_raw_yaw = yaw
        cur.append((t, yaw + yaw_offset, pitch))
        last_t = t
    if cur:
        runs.append(cur)
    return runs


def _nods_in_run(run, th):
    nods = []
    n = len(run)
    i = 1
    while i < n - 1:
        t_k, _, p_k = run[i]
        if not (p_k <= run[i - 1][2] and p_k <= run[i + 1][2]):
            i += 1
            continue
        # Level just before the dip: the highest pitch in the half window.
        a = None
        for j in range(i - 1, -1, -1):
            if t_k - run[j][0] > th.nod_half_s:
                break
            if a is None or run[j][2] > run[a][2]:
                a = j
        # First sample after the bottom that is back up far enough.
        b = None
        for j in range(i + 1, n):
            if run[j][0] - t_k > th.nod_half_s:
                break
            if run[j][2] - p_k >= th.nod_return_deg:
                b = j
                break
        ok = (a is not None and b is not None
              and run[a][2] - p_k >= th.nod_depth_deg
              and run[b][0] - run[a][0] <= th.nod_max_s)
        if ok:
            seg = run[a:b + 1]
            yaws = [s[1] for s in seg]
            ok = max(yaws) - min(yaws) < th.nod_max_yaw_span_deg
        if ok:
            nods.append((run[a][0], run[b][0]))
            i = b + 1  # one dip is one nod
        else:
            i += 1
    return nods


def find_nods(samples, thresholds=DEFAULT):
    """Every nod in the samples as (start_s, end_s)."""
    out = []
    for run in _runs(samples, thresholds):
        out.extend(_nods_in_run(run, thresholds))
    return out


def _turning_points(run, th):
    """Yaw reversals with hysteresis: [(t_extreme, yaw_extreme, t_confirmed)]."""
    points = []
    direction = 0
    ext_t, ext_y = run[0][0], run[0][1]
    for t, yaw, _ in run[1:]:
        if direction == 0:
            if abs(yaw - ext_y) >= th.shake_hysteresis_deg:
                direction = 1 if yaw > ext_y else -1
                ext_t, ext_y = t, yaw
            continue
        if (yaw - ext_y) * direction > 0:
            ext_t, ext_y = t, yaw
        elif (ext_y - yaw) * direction >= th.shake_hysteresis_deg:
            points.append((ext_t, ext_y, t))
            direction = -direction
            ext_t, ext_y = t, yaw
    return points


def _shakes_in_run(run, th):
    """Completion times of shakes. A long continuous shake counts once per
    `shake_reversals` new reversals; groups never share a reversal."""
    shakes = []
    chain = []   # reversals in the current group
    prev = None  # the reversal before this one, for the fast and big checks
    for p in _turning_points(run, th):
        if prev is not None:
            fast = p[0] - prev[0] <= th.shake_max_half_swing_s
            big = abs(p[1] - prev[1]) >= th.shake_min_swing_deg
            if not (fast and big):
                chain = []
        chain.append(p)
        prev = p
        if len(chain) >= th.shake_reversals:
            group = chain[-th.shake_reversals:]
            ys = [g[1] for g in group]
            if max(ys) - min(ys) >= th.shake_min_span_deg:
                shakes.append(group[-1][2])
                chain = []
    return shakes


def find_shakes(samples, thresholds=DEFAULT):
    """Completion time of every shake in the samples."""
    out = []
    for run in _runs(samples, thresholds):
        out.extend(_shakes_in_run(run, thresholds))
    return out


def _input_fields(inp):
    if isinstance(inp, dict):
        return float(inp["t"]), inp.get("verb"), inp.get("modifier")
    t, verb, modifier = inp
    return float(t), verb, modifier


def detect(samples, *, inputs=(), prompt_shown_at=None, robot_session=False,
           thresholds=DEFAULT):
    """Approval and HOLD decision for one window. Pure: same input, same output.

    samples: (t_s, yaw_deg, pitch_deg) sorted by time. Pass only fresh
      samples; a gap over `max_gap_s` splits the trace.
    inputs: pager Events already parsed and matched to the visible prompt by
      the host, as (t_s, verb, modifier) or {"t","verb","modifier"}. Used:
      APPROVE tap/nod and HOLD long/triple/shake. DENY and anything else are
      ignored here (the host denies directly).
    prompt_shown_at: when the visible prompt appeared, or None (no approval).
    robot_session: True only while a robot card is on screen or a move is in
      flight. HOLD gestures are reported only then.
    """
    th = thresholds
    nods = find_nods(samples, th)
    shakes = list(find_shakes(samples, th))

    nod_times = []   # (start, end) for nods that may count
    taps = []
    doubles = []     # double taps from glasses with no head motion
    hold_events = []
    for inp in inputs:
        t, verb, modifier = _input_fields(inp)
        if verb == "APPROVE" and modifier == "nod":
            nod_times.append((t, t))
        elif verb == "APPROVE" and modifier == "tap":
            taps.append(t)
        elif verb == "APPROVE" and modifier == "double":
            doubles.append(t)
        elif verb == "HOLD" and modifier == "shake":
            shakes.append(t)
        elif verb == "HOLD" and modifier in HOLD_MODIFIERS:
            hold_events.append((t, modifier))
    shakes.sort()

    approvals = []
    if prompt_shown_at is not None:
        floor = float(prompt_shown_at) + th.prompt_min_visible_s
        # Sensors nods and `APPROVE ... nod` events may be the same physical
        # nod seen twice (glasses can stream Sensors and send nod events), so
        # a nod+nod pair only ever uses two nods from the same source.
        imu = sorted(nt for nt in nods if nt[0] >= floor)
        evt = sorted(nt for nt in nod_times if nt[0] >= floor)
        counted = sorted(imu + evt)
        for source in (imu, evt):
            for idx, (start, end) in enumerate(source):
                for later_start, later_end in source[idx + 1:]:
                    if later_start >= end and later_end - end <= th.pair_window_s:
                        approvals.append((later_end, "nod+nod"))
                        break
        for start, end in counted:
            for tap in taps:
                if tap >= max(end, floor) and tap - end <= th.pair_window_s:
                    approvals.append((tap, "nod+tap"))
                    break
        # A double tap is two taps the glasses already paired: one deliberate
        # gesture, counted only once the prompt has been up for 1 s.
        approvals.extend((t, "double_tap") for t in doubles if t >= floor)
    approvals.sort()

    holds = []
    for x, y in zip(shakes, shakes[1:]):
        if y - x <= th.hold_window_s:
            holds.append((y, "shake+shake"))
    holds.extend(hold_events)
    holds.sort()

    suppressed = False
    if not robot_session and holds:
        suppressed = True
        holds = []

    if holds:
        action, gesture, at = "hold", holds[0][1], holds[0][0]
        approvals_out = ()
    elif approvals:
        action, gesture, at = "approve", approvals[0][1], approvals[0][0]
        approvals_out = tuple(approvals)
    else:
        action = gesture = at = None
        approvals_out = tuple(approvals)

    return Result(action=action, gesture=gesture, at=at, nods=tuple(nods),
                  shakes=tuple(shakes), approvals=approvals_out, holds=tuple(holds),
                  hold_suppressed=suppressed)
