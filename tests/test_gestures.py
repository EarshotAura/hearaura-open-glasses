"""Draft 0.6 head-gesture detector in hosts/python/gestures.py (stdlib only).

Every trace here is synthetic. Recorded traces from the first hardware run
replace them; until then the thresholds are tuned on these alone.

Run: python3 -m unittest discover -s tests -p 'test_*.py'
"""
import math
import os
import random
import struct
import sys
import unittest

sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "hosts", "python"))
import gestures  # noqa: E402


# ---------------------------------------------------------------- helpers

def _min_jerk(u):
    return u * u * u * (10 - 15 * u + 6 * u * u)


def render(keys, rate_hz=10.0, rng=None, noise_deg=0.3, t0=0.0):
    """Samples (t, yaw, pitch) along keyframes [(t, yaw, pitch)] with
    minimum-jerk moves between them and optional Gaussian noise."""
    out = []
    dt = 1.0 / rate_hz
    t = keys[0][0] if t0 is None else max(t0, keys[0][0])
    k = 0
    end = keys[-1][0]
    while t <= end + 1e-9:
        while k + 1 < len(keys) - 1 and t > keys[k + 1][0]:
            k += 1
        (ta, ya, pa), (tb, yb, pb) = keys[k], keys[min(k + 1, len(keys) - 1)]
        u = 0.0 if tb <= ta else min(1.0, max(0.0, (t - ta) / (tb - ta)))
        s = _min_jerk(u)
        yaw = ya + (yb - ya) * s
        pitch = pa + (pb - pa) * s
        if rng is not None:
            yaw += rng.gauss(0, noise_deg)
            pitch += rng.gauss(0, noise_deg)
        out.append((round(t, 6), yaw, pitch))
        t += dt
    return out


def shake_keys(t, yaw0=0.0, amp=16.0, half_s=0.16, reversals=3, pitch=0.0):
    """Keyframes for one fast left-right shake with `reversals` turning points."""
    keys = [(t, yaw0, pitch)]
    sign = -1
    for _ in range(reversals):
        t += half_s
        keys.append((t, yaw0 + sign * amp, pitch))
        sign = -sign
    t += half_s
    keys.append((t, yaw0, pitch))
    return keys, t


def nod_keys(t, depth=13.0, down_s=0.18, up_s=0.2, yaw=0.0, yaw_drift=0.0, pitch0=0.0):
    keys = [(t, yaw, pitch0), (t + down_s, yaw + yaw_drift / 2, pitch0 - depth),
            (t + down_s + up_s, yaw + yaw_drift, pitch0)]
    return keys, t + down_s + up_s


def still(t0, t1, yaw=0.0, pitch=0.0):
    return [(t0, yaw, pitch), (t1, yaw, pitch)]


def join(*parts):
    keys = []
    for p in parts:
        for k in p:
            if keys and k[0] <= keys[-1][0]:
                if k[0] == keys[-1][0]:
                    continue
                raise AssertionError("keyframes out of order")
            keys.append(k)
    return keys


# ---------------------------------------------------------------- port of GraftAssistTests.swift:51-76

class GraftAssistPort(unittest.TestCase):
    """GraftAssistTests.testHeadGestureDetectsNodAndEmergencyShake, ported.

    GraftAssist latched HOLD on 2 yaw reversals over 18 deg. Draft 0.6 needs
    3 reversals over 25 deg per shake, twice within 2 s, in a robot session.
    The same nod sequence still reads as one nod.
    """
    SWIFT_SHAKE = [(0.0, 0, 0), (0.15, -14, 0), (0.30, 15, 0), (0.45, -12, 0)]
    SWIFT_NOD = [(2.0, 0, 0), (2.15, 1, -12), (2.30, 0, -14), (2.45, 0, -1)]

    def test_swift_shake_is_not_a_shake_under_draft_06(self):
        self.assertEqual(gestures.find_shakes(self.SWIFT_SHAKE), [])
        r = gestures.detect(self.SWIFT_SHAKE, robot_session=True, prompt_shown_at=-5)
        self.assertIsNone(r.action)

    def test_swift_shake_plus_one_reversal_is_one_shake_not_hold(self):
        seq = self.SWIFT_SHAKE + [(0.60, 14, 0)]
        self.assertEqual(gestures.find_shakes(seq), [0.60])
        r = gestures.detect(seq, robot_session=True)
        self.assertIsNone(r.action)
        self.assertEqual(r.holds, ())

    def test_swift_nod_is_one_nod(self):
        self.assertEqual(gestures.find_nods(self.SWIFT_NOD), [(2.0, 2.45)])

    def test_swift_nod_alone_never_approves(self):
        r = gestures.detect(self.SWIFT_NOD, prompt_shown_at=0.0)
        self.assertEqual(len(r.nods), 1)
        self.assertIsNone(r.action)

    def test_swift_nod_plus_tap_approves(self):
        r = gestures.detect(self.SWIFT_NOD, prompt_shown_at=0.0,
                            inputs=[(2.6, "APPROVE", "tap")])
        self.assertEqual((r.action, r.gesture, r.at), ("approve", "nod+tap", 2.6))

    def test_swift_shake_then_nod_after_cooldown(self):
        seq = self.SWIFT_SHAKE + self.SWIFT_NOD
        self.assertEqual(gestures.find_nods(seq), [(2.0, 2.45)])
        self.assertEqual(gestures.find_shakes(seq), [])


# ---------------------------------------------------------------- nods and approval

class Approval(unittest.TestCase):
    def nod_nod(self, gap_s, start=2.0, rate=10.0):
        a, t = nod_keys(start)
        b, t2 = nod_keys(t + gap_s)
        return render(join(still(0, start), a, b, still(t2, t2 + 1.0)), rate_hz=rate)

    def test_nod_then_second_nod_within_2s_approves(self):
        for rate in (10.0, 25.0):
            r = gestures.detect(self.nod_nod(0.5, rate=rate), prompt_shown_at=0.0)
            self.assertEqual((r.action, r.gesture), ("approve", "nod+nod"), rate)
            self.assertEqual(len(r.nods), 2)

    def test_second_nod_too_late_does_not_approve(self):
        r = gestures.detect(self.nod_nod(2.6), prompt_shown_at=0.0)
        self.assertEqual(len(r.nods), 2)
        self.assertIsNone(r.action)

    def test_nod_before_prompt_visible_1s_is_ignored(self):
        # Both nods start 0.2 s and 0.8 s after the prompt appears.
        samples = self.nod_nod(0.2, start=2.2)
        r = gestures.detect(samples, prompt_shown_at=2.0)
        self.assertEqual(len(r.nods), 2)
        self.assertIsNone(r.action)
        # The same nods with the prompt up for longer approve.
        self.assertEqual(gestures.detect(samples, prompt_shown_at=1.0).action, "approve")

    def test_no_prompt_no_approval(self):
        r = gestures.detect(self.nod_nod(0.5), prompt_shown_at=None)
        self.assertIsNone(r.action)

    def test_one_nod_seen_on_sensors_and_as_an_event_does_not_approve(self):
        # Glasses that stream Sensors and also send `APPROVE ... nod` report
        # one physical nod twice. That is still one nod.
        a, t = nod_keys(3.0)
        samples = render(join(still(0, 3.0), a, still(t, t + 1.0)))
        self.assertEqual(len(gestures.find_nods(samples)), 1)
        for at in (t, t + 0.1, t + 0.5):
            with self.subTest(event_at=at):
                r = gestures.detect(samples, inputs=[(at, "APPROVE", "nod")], prompt_shown_at=0.0)
                self.assertIsNone(r.action, r.approvals)
        # Two nods from one source still pair: two events, or two sensor nods.
        r = gestures.detect([], inputs=[(3.0, "APPROVE", "nod"), (3.5, "APPROVE", "nod")],
                            prompt_shown_at=0.0)
        self.assertEqual(r.gesture, "nod+nod")
        # One nod plus a tap still approves, whichever way the nod arrived.
        r = gestures.detect(samples, inputs=[(t, "APPROVE", "nod"), (t + 0.3, "APPROVE", "tap")],
                            prompt_shown_at=0.0)
        self.assertEqual(r.gesture, "nod+tap")

    def test_tap_alone_or_before_nod_does_not_approve(self):
        a, t = nod_keys(3.0)
        samples = render(join(still(0, 3.0), a, still(t, t + 1.0)))
        self.assertIsNone(gestures.detect([], inputs=[(3.0, "APPROVE", "tap")],
                                          prompt_shown_at=0.0).action)
        self.assertIsNone(gestures.detect(samples, inputs=[(2.5, "APPROVE", "tap")],
                                          prompt_shown_at=0.0).action)
        self.assertIsNone(gestures.detect(samples, inputs=[(t + 2.5, "APPROVE", "tap")],
                                          prompt_shown_at=0.0).action)
        r = gestures.detect(samples, inputs=[(t + 0.3, "APPROVE", "tap")], prompt_shown_at=0.0)
        self.assertEqual(r.gesture, "nod+tap")

    def test_deny_and_unknown_inputs_never_approve(self):
        a, t = nod_keys(3.0)
        samples = render(join(still(0, 3.0), a, still(t, t + 1.0)))
        for inp in [(t + 0.2, "DENY", "tap"), (t + 0.2, "APPROVE", None),
                    (t + 0.2, "APPROVE", "long"), (t + 0.2, "HOLD", "tap")]:
            self.assertIsNone(gestures.detect(samples, inputs=[inp], prompt_shown_at=0.0).action, inp)

    def test_event_nods_count_like_sensor_nods(self):
        r = gestures.detect([], inputs=[(2.0, "APPROVE", "nod"), (2.8, "APPROVE", "nod")],
                            prompt_shown_at=0.0)
        self.assertEqual(r.gesture, "nod+nod")
        r = gestures.detect([], inputs=[{"t": 2.0, "verb": "APPROVE", "modifier": "nod"},
                                        {"t": 2.4, "verb": "APPROVE", "modifier": "tap"}],
                            prompt_shown_at=0.0)
        self.assertEqual(r.gesture, "nod+tap")

    def test_nod_while_turning_head_returns_none(self):
        # The same pitch dip, with the head turning 25 deg (looking at a speaker).
        a, t = nod_keys(2.0, yaw_drift=25.0)
        b, t2 = nod_keys(t + 0.4, yaw=25.0, yaw_drift=-25.0)
        samples = render(join(still(0, 2.0), a, b, still(t2, t2 + 1)))
        self.assertEqual(gestures.find_nods(samples), [])
        r = gestures.detect(samples, prompt_shown_at=0.0, inputs=[(t2 + 0.2, "APPROVE", "tap")])
        self.assertIsNone(r.action)

    def test_slow_look_down_is_not_a_nod(self):
        # Down to the HUD, dwell 0.6 s, back up: a glance, not a nod.
        keys = [(0, 0, 0), (2.0, 0, 0), (2.2, 0, -14), (2.8, 0, -14), (3.0, 0, 0), (4, 0, 0)]
        self.assertEqual(gestures.find_nods(render(keys)), [])

    def test_shallow_nod_is_not_a_nod(self):
        a, t = nod_keys(2.0, depth=6.0)
        self.assertEqual(gestures.find_nods(render(join(still(0, 2), a, still(t, t + 1)))), [])

    def test_gap_in_samples_splits_a_nod(self):
        samples = [s for s in self.nod_nod(0.5) if not (2.1 < s[0] < 2.5)]
        self.assertEqual(len(gestures.find_nods(samples)), 1)
        self.assertIsNone(gestures.detect(samples, prompt_shown_at=0.0).action)


# ---------------------------------------------------------------- shakes and HOLD

class Hold(unittest.TestCase):
    def double_shake(self, gap_s=0.3, yaw0=0.0):
        a, t = shake_keys(1.0, yaw0=yaw0)
        b, t2 = shake_keys(t + gap_s, yaw0=yaw0)
        return render(join(still(0, 1.0, yaw0), a, b, still(t2, t2 + 1, yaw0)))

    def test_single_shake_is_not_hold(self):
        a, t = shake_keys(1.0)
        samples = render(join(still(0, 1.0), a, still(t, t + 2.0)))
        self.assertEqual(len(gestures.find_shakes(samples)), 1)
        r = gestures.detect(samples, robot_session=True)
        self.assertIsNone(r.action)
        self.assertFalse(r.hold_suppressed)

    def test_double_shake_in_robot_session_is_hold(self):
        r = gestures.detect(self.double_shake(), robot_session=True)
        self.assertEqual((r.action, r.gesture), ("hold", "shake+shake"))
        self.assertEqual(len(r.shakes), 2)

    def test_double_shake_outside_robot_session_is_suppressed(self):
        r = gestures.detect(self.double_shake(), robot_session=False)
        self.assertIsNone(r.action)
        self.assertTrue(r.hold_suppressed)
        self.assertEqual(r.holds, ())

    def test_shakes_too_far_apart_are_not_hold(self):
        r = gestures.detect(self.double_shake(gap_s=2.5), robot_session=True)
        self.assertEqual(len(r.shakes), 2)
        self.assertIsNone(r.action)

    def test_small_or_slow_shakes_are_not_shakes(self):
        a, t = shake_keys(1.0, amp=10.0)  # 20 deg span: under 25
        b, t2 = shake_keys(t + 0.3, amp=10.0)
        self.assertEqual(gestures.find_shakes(render(join(still(0, 1), a, b))), [])
        a, t = shake_keys(1.0, half_s=0.6)  # turning points 0.6 s apart
        b, t2 = shake_keys(t + 0.3, half_s=0.6)
        self.assertEqual(gestures.find_shakes(render(join(still(0, 1), a, b))), [])

    def test_shake_across_yaw_wrap(self):
        # Centred on 180 deg, so raw yaw jumps between +179 and -179.
        raw = self.double_shake(yaw0=180.0)
        wrapped = [(t, ((y + 180.0) % 360.0) - 180.0, p) for t, y, p in raw]
        self.assertTrue(any(y > 170 for _, y, _ in wrapped) and any(y < -170 for _, y, _ in wrapped))
        self.assertEqual(gestures.detect(wrapped, robot_session=True).action, "hold")

    def test_one_long_continuous_shake(self):
        # Groups of 3 reversals never share one: 5 in a row is one shake,
        # 6 in a row is two (and so a HOLD).
        for reversals, shakes, action in ((5, 1, None), (6, 2, "hold")):
            a, t = shake_keys(1.0, reversals=reversals)
            samples = render(join(still(0, 1), a, still(t, t + 1)))
            r = gestures.detect(samples, robot_session=True)
            self.assertEqual((len(r.shakes), r.action), (shakes, action), reversals)

    def test_nod_facing_yaw_wrap(self):
        # Facing 180 deg with sensor noise, raw yaw flips between +180 and -180.
        rng = random.Random("wrap-nod")
        a, t = nod_keys(2.0, yaw=180.0)
        b, t2 = nod_keys(t + 0.5, yaw=180.0)
        raw = render(join(still(0, 2, 180.0), a, b, still(t2, t2 + 1, 180.0)), rng=rng)
        wrapped = [(t, ((y + 180.0) % 360.0) - 180.0, p) for t, y, p in raw]
        self.assertTrue(any(y > 178 for _, y, _ in wrapped) and any(y < -178 for _, y, _ in wrapped))
        self.assertEqual(gestures.detect(wrapped, prompt_shown_at=0.0).gesture, "nod+nod")

    def test_long_or_triple_maps_to_hold_only_in_robot_session(self):
        for mod in ("long", "triple"):
            r = gestures.detect([], inputs=[(1.0, "HOLD", mod)], robot_session=True)
            self.assertEqual((r.action, r.gesture), ("hold", mod))
            r = gestures.detect([], inputs=[(1.0, "HOLD", mod)], robot_session=False)
            self.assertIsNone(r.action)
            self.assertTrue(r.hold_suppressed)

    def test_event_shakes_count_like_sensor_shakes(self):
        one = gestures.detect([], inputs=[(1.0, "HOLD", "shake")], robot_session=True)
        self.assertIsNone(one.action)
        two = gestures.detect([], inputs=[(1.0, "HOLD", "shake"), (2.5, "HOLD", "shake")],
                              robot_session=True)
        self.assertEqual(two.action, "hold")

    def test_hold_wins_over_approval_and_never_answers_the_prompt(self):
        r = gestures.detect([], prompt_shown_at=0.0, robot_session=True,
                            inputs=[(2.0, "APPROVE", "nod"), (2.3, "APPROVE", "tap"),
                                    (3.0, "HOLD", "long")])
        self.assertEqual(r.action, "hold")
        self.assertEqual(r.approvals, ())


class Misc(unittest.TestCase):
    def test_sample_from_report(self):
        raw = struct.pack("<hhhh", -1234, 567, 0, 0x7FFF)
        self.assertEqual(gestures.sample_from_report(1.5, raw), (1.5, -12.34, 5.67))
        with self.assertRaises(ValueError):
            gestures.sample_from_report(0, b"\x00" * 7)

    def test_unsorted_samples_rejected(self):
        with self.assertRaises(ValueError):
            gestures.detect([(1.0, 0, 0), (0.5, 0, 0)])

    def test_pure(self):
        a, t = nod_keys(2.0)
        samples = render(join(still(0, 2), a, still(t, t + 1)))
        args = dict(inputs=[(t + 0.2, "APPROVE", "tap")], prompt_shown_at=0.0)
        self.assertEqual(gestures.detect(samples, **args), gestures.detect(samples, **args))


# ---------------------------------------------------------------- false-positive suite

def conversation(rng, duration_s=120.0, kinds=("two", "group", "quick", "radar", "backchannel")):
    """Keyframes for synthetic conversational scanning: lip-reading turns
    between speakers, radar glances down at the HUD, small listener nods and
    small 'no' head shakes while talking."""
    t, yaw, pitch = 0.0, 0.0, 0.0
    keys = [(t, yaw, pitch)]
    speakers = {
        "two": [rng.uniform(-30, -20), rng.uniform(20, 30)],
        "group": [rng.uniform(-55, -35), rng.uniform(-10, 10), rng.uniform(30, 50),
                  rng.uniform(60, 75)],
        "quick": [rng.uniform(-18, -12), rng.uniform(12, 18)],
    }

    def move(dt, y, p):
        nonlocal t, yaw, pitch
        t += dt
        yaw, pitch = y, p
        keys.append((t, yaw, pitch))

    while t < duration_s:
        kind = rng.choice(kinds)
        if kind in speakers:
            for _ in range(rng.randint(2, 6)):
                target = rng.choice([s for s in speakers[kind] if abs(s - yaw) > 3] or speakers[kind])
                trans = rng.uniform(0.2, 0.35) if kind == "quick" else rng.uniform(0.25, 0.6)
                move(trans, target + rng.uniform(-3, 3), rng.uniform(-4, 4))
                dwell = rng.uniform(0.5, 1.2) if kind == "quick" else rng.uniform(0.7, 3.0)
                move(dwell, yaw + rng.uniform(-2, 2), pitch + rng.uniform(-1.5, 1.5))
        elif kind == "radar":
            for _ in range(rng.randint(1, 3)):
                base = pitch
                turn = rng.choice([0.0, 0.0, rng.uniform(-20, 20)])
                move(rng.uniform(0.15, 0.3), yaw + turn / 2, base - rng.uniform(10, 18))
                move(rng.uniform(0.5, 1.5), yaw + turn / 2, pitch + rng.uniform(-1, 1))
                move(rng.uniform(0.15, 0.3), yaw + turn / 2, base)
                move(rng.uniform(0.6, 2.5), yaw, pitch)
        elif kind == "backchannel":
            for _ in range(rng.randint(1, 4)):
                if rng.random() < 0.6:
                    # listener "mm-hm" nods: small and quick
                    base = pitch
                    move(rng.uniform(0.12, 0.22), yaw + rng.uniform(-1, 1), base - rng.uniform(2, 6))
                    move(rng.uniform(0.12, 0.22), yaw, base)
                else:
                    # a small "no" shake while talking: under 20 deg span
                    centre = yaw
                    amp = rng.uniform(4, 9)
                    sign = rng.choice([-1, 1])
                    for _ in range(rng.randint(2, 5)):
                        move(rng.uniform(0.12, 0.2), centre + sign * amp, pitch)
                        sign = -sign
                    move(rng.uniform(0.12, 0.2), centre, pitch)
                move(rng.uniform(0.3, 1.5), yaw, pitch)
    return keys


class ConversationalScanningFalsePositives(unittest.TestCase):
    """Zero approvals and zero HOLDs, with a prompt on screen the whole time
    and a robot session active (the worst case for both)."""
    SEEDS = range(12)
    SCENES = {
        "lip_reading_two": ("two",),
        "lip_reading_group": ("group",),
        "quick_back_and_forth": ("quick",),
        "radar_glances": ("radar", "two"),
        "listener_nods_and_no_shakes": ("backchannel", "two"),
        "mixed": ("two", "group", "quick", "radar", "backchannel"),
    }

    def check_trace(self, samples, label):
        whole = gestures.detect(samples, prompt_shown_at=-10.0, robot_session=True)
        self.assertEqual(whole.approvals, (), f"{label}: approvals {whole.approvals}")
        self.assertEqual(whole.holds, (), f"{label}: holds {whole.holds}")
        self.assertIsNone(whole.action, label)
        # Streaming: the host calls detect on its recent window as samples arrive.
        end = samples[-1][0]
        w = 0.0
        while w < end:
            window = [s for s in samples if w - 4.0 <= s[0] <= w]
            if window:
                r = gestures.detect(window, prompt_shown_at=-10.0, robot_session=True)
                self.assertIsNone(r.action, f"{label}: {r.action} at {w:.1f}s")
            w += 0.5
        return whole

    def test_scenes(self):
        totals = {"shakes": 0}
        for name, kinds in self.SCENES.items():
            for seed in self.SEEDS:
                for rate in (10.0, 25.0):
                    rng = random.Random(f"{name}/{seed}/{rate}")
                    keys = conversation(rng, duration_s=90.0, kinds=kinds)
                    samples = render(keys, rate_hz=rate, rng=rng, noise_deg=0.4)
                    with self.subTest(scene=name, seed=seed, rate=rate):
                        whole = self.check_trace(samples, f"{name}/{seed}/{rate}Hz")
                        totals["shakes"] += len(whole.shakes)
        # Not required, but a single shake in plain conversation would mean
        # one more coincidence away from a HOLD. Keep it at zero.
        self.assertEqual(totals["shakes"], 0)

    def test_suite_can_fail_deliberate_gestures_are_found(self):
        # Positive control: the same conversation with a deliberate double
        # nod and, later, a double shake spliced in. Proves the suite above
        # is not passing only because the detector never fires.
        rng = random.Random("control")
        conv = conversation(rng, duration_s=20.0, kinds=("two",))
        t = conv[-1][0]
        y, p = conv[-1][1], conv[-1][2]
        a, t1 = nod_keys(t + 1.0, yaw=y, pitch0=p)
        b, t2 = nod_keys(t1 + 0.5, yaw=y, pitch0=p)
        keys = join(conv, a, b, still(t2, t2 + 1.0, y, p))
        samples = render(keys, rng=rng, noise_deg=0.4)
        r = gestures.detect(samples, prompt_shown_at=-10.0)
        self.assertEqual(r.gesture, "nod+nod")
        self.assertGreater(r.at, t)

        s1, t3 = shake_keys(t2 + 2.0, yaw0=y, pitch=p)
        s2, t4 = shake_keys(t3 + 0.3, yaw0=y, pitch=p)
        keys = join(conv, a, b, still(t2, t2 + 2.0, y, p), s1, s2, still(t4, t4 + 1.0, y, p))
        samples = render(keys, rng=rng, noise_deg=0.4)
        r = gestures.detect(samples, prompt_shown_at=-10.0, robot_session=True)
        self.assertEqual(r.action, "hold")
        self.assertGreater(r.at, t2)


if __name__ == "__main__":
    unittest.main()


class TapOnlyGlasses(unittest.TestCase):
    """Glasses with no head motion (About motion: false), e.g. the G2."""

    def test_double_tap_approves_only_after_one_second(self):
        early = gestures.detect([], inputs=[(10.5, "APPROVE", "double")], prompt_shown_at=10.0)
        self.assertEqual(early.approvals, ())
        late = gestures.detect([], inputs=[(11.2, "APPROVE", "double")], prompt_shown_at=10.0)
        self.assertEqual(late.action, "approve")
        self.assertEqual(late.gesture, "double_tap")

    def test_double_tap_needs_a_visible_prompt(self):
        res = gestures.detect([], inputs=[(11.2, "APPROVE", "double")], prompt_shown_at=None)
        self.assertIsNone(res.action)

    def test_single_tap_alone_never_approves(self):
        res = gestures.detect([], inputs=[(11.2, "APPROVE", "tap"), (11.4, "APPROVE", "tap")],
                              prompt_shown_at=10.0)
        self.assertIsNone(res.action)

    def test_swipe_hold_only_in_a_robot_session_and_beats_approval(self):
        inputs = [(11.2, "APPROVE", "double"), (11.3, "HOLD", "swipe")]
        off = gestures.detect([], inputs=inputs, prompt_shown_at=10.0, robot_session=False)
        self.assertTrue(off.hold_suppressed)
        self.assertEqual(off.action, "approve")
        on = gestures.detect([], inputs=inputs, prompt_shown_at=10.0, robot_session=True)
        self.assertEqual((on.action, on.gesture), ("hold", "swipe"))
        self.assertEqual(on.approvals, ())
