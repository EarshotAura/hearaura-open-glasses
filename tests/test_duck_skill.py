"""P2 (W4): approve one duck skill on the glasses. No walking, practice duck only.

The flow runs on duck.py's DuckPlugin against the in-repo fake duck, which
keeps an ordered log of every call. Most tests use test_agent_host's
fake-clock Rig; one runs end to end through the fake Even Realities G2
gateway from test_g2_bridge.py (double tap after 1 s, swipe down denies).
No real duck, lane, token or robot-gate is involved.

Run: python3 -m unittest discover -s tests -p 'test_*.py'
"""
import hashlib
import http.client
import io
import json
import logging
import os
import subprocess
import sys
import threading
import time
import unittest
from contextlib import redirect_stderr, redirect_stdout

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(HERE)
AGENT_HOST_DIR = os.path.join(ROOT, "hosts", "agent-host")
sys.path.insert(0, HERE)
sys.path.insert(0, AGENT_HOST_DIR)
sys.path.insert(0, os.path.join(ROOT, "hosts", "python"))
import agent_host  # noqa: E402
import duck  # noqa: E402
import fake_duck  # noqa: E402
import propose_motion  # noqa: E402
from test_agent_host import KINDS_05  # noqa: E402
from test_duck import DuckRig, slot_texts  # noqa: E402

SEND_PY = os.path.join(ROOT, "hosts", "python", "send.py")


class Capture(logging.Handler):
    def __init__(self):
        super().__init__()
        self.lines = []

    def emit(self, record):
        self.lines.append(json.loads(record.getMessage()))


class Base(unittest.TestCase):
    kinds = KINDS_05

    def setUp(self):
        self.dr = DuckRig(kinds=self.kinds)
        self.r, self.duck, self.plugin = self.dr.r, self.dr.duck, self.dr.plugin
        self.seq = 200
        self.worker = None
        self.outcome = None
        self.log = Capture()
        agent_host.decisions.addHandler(self.log)
        old = agent_host.decisions.level
        agent_host.decisions.setLevel(logging.INFO)
        self.addCleanup(agent_host.decisions.setLevel, old)
        self.addCleanup(agent_host.decisions.removeHandler, self.log)

    def tearDown(self):
        if self.worker is not None:
            v = self.r.host.visible
            if v is not None:
                self.r.host.cancel(v)
            self.worker.join(10)

    def start(self, skill="nod"):
        def run():
            self.outcome = self.plugin.propose({"skill": skill})
        self.worker = threading.Thread(target=run, daemon=True)
        self.worker.start()

    def until(self, pred, timeout=5.0):
        end = time.monotonic() + timeout
        while time.monotonic() < end:
            if pred():
                return
            time.sleep(0.01)
        raise AssertionError("condition not reached")

    def card(self):
        self.until(lambda: self.r.host.visible is not None
                   and self.r.host.visible.req["source"] == "duck")
        return self.r.host.visible

    def ev(self, label, kind=2):
        self.seq += 1
        self.r.event(label.replace("{seq}", str(self.seq)), kind=kind)

    def approve(self, v, wait=1.2):
        self.r.idle(wait)
        self.ev(f"APPROVE {v.prompt_id} {{seq}} nod", kind=3)
        self.ev(f"APPROVE {v.prompt_id} {{seq}} tap")

    def finish(self):
        self.worker.join(10)
        self.assertFalse(self.worker.is_alive())
        return self.outcome

    def dos(self):
        return [e for e in self.duck.log if e["method"] == "robot.do"]


class Approve(Base):
    def test_approve_sends_exactly_one_robot_do_with_the_frozen_bytes(self):
        self.start()
        v = self.card()
        self.assertEqual(v.slot, agent_host.SLOT_DUCK)
        self.assertEqual(v.req["plan_hash"], hashlib.sha256(b'{"skill":"nod"}').hexdigest())
        self.approve(v)
        out = self.finish()
        self.assertEqual((out["status"], out["target"], out["tier"]), ("done", "practice", "PRACTICE"))
        self.assertEqual(self.duck.methods(), ["robot.skills", "robot.do"])
        self.assertEqual([e["params"] for e in self.dos()], [{"skill": "nod"}])
        cards = slot_texts(self.r.out, 6)
        self.assertEqual(cards[0], "DUCK: nod\nPRACTICE  no gate\ndbl tap=go\nswipe dn=no")
        sent, done = cards.index("DUCK: nod\nPRACTICE\nSENT"), cards.index("DUCK: nod\nPRACTICE\nDONE")
        self.assertLess(sent, done)

    def test_decision_log_has_target_and_reason(self):
        self.start()
        self.approve(self.card())
        self.finish()
        prompt = [x for x in self.log.lines if x.get("source") == "duck"]
        outcome = [x for x in self.log.lines if "duck_outcome" in x]
        self.assertEqual(len(prompt), 1)
        self.assertEqual((prompt[0]["target"], prompt[0]["reason"]), ("practice", "approved"))
        self.assertEqual(len(outcome), 1)
        self.assertEqual((outcome[0]["duck_outcome"], outcome[0]["target"], outcome[0]["reason"]),
                         ("done", "practice", "sent"))

    def test_duck_refusing_the_skill_is_shown(self):
        orig = self.duck.call

        def refuse(method, params=None):
            if method == "robot.do":
                self.duck._record("call", method, dict(params or {}), self.r.clock(), False)
                return {"accepted": False, "reason": "policy not driving"}
            return orig(method, params)
        self.duck.call = refuse
        self.start()
        self.approve(self.card())
        out = self.finish()
        self.assertEqual(out["status"], "not_accepted")
        self.assertEqual(len(self.dos()), 1)
        self.assertEqual(slot_texts(self.r.out, 6)[-1], "DUCK: nod\nPRACTICE\nNOT DONE\npolicy not driving")


class SkillStillPlaying(Base):
    """robot.do answers when the duck accepts; the skill plays on after that."""

    def at_play(self, after_s, fn):
        """Runs fn once, `after_s` (fake time) after robot.do went out."""
        orig = self.plugin.sleep
        fired = []

        def sleep(dt):
            orig(dt)
            dos = self.dos()
            if dos and not fired and self.r.clock() - dos[0]["t"] >= after_s - 1e-9:
                fired.append(True)
                fn()
        self.plugin.sleep = sleep

    def test_done_only_after_the_skill_length(self):
        self.start()
        self.approve(self.card())
        out = self.finish()
        self.assertEqual(out["status"], "done")
        cards = slot_texts(self.r.out, 6)
        playing = cards.index("DUCK: nod\nPRACTICE\nPLAYING\nswipe up=STOP")
        self.assertLess(cards.index("DUCK: nod\nPRACTICE\nSENT"), playing)
        self.assertLess(playing, cards.index("DUCK: nod\nPRACTICE\nDONE"))
        # nod: duration 1 s + unwind 0 + margin, all of it in flight.
        self.assertGreaterEqual(self.r.clock() - self.dos()[0]["t"], 1.0 + duck.SKILL_MARGIN_S - 1e-6)

    def test_hold_while_the_skill_plays_sends_robot_stop_and_draws_a_card(self):
        self.at_play(0.2, lambda: self.ev("HOLD 0 {seq} swipe"))
        self.start()
        self.approve(self.card())
        out = self.finish()
        self.assertEqual(self.duck.methods(), ["robot.skills", "robot.do", "robot.stop"])
        self.assertEqual((out["status"], out["stop_confirmed"]), ("stopped", False))
        self.assertIn("DUCK STOP SENT", self.r.out.texts(5))
        cards = slot_texts(self.r.out, 6)
        self.assertIn("STOP SENT\nPRACTICE\nnot confirmed yet\npick the duck up", cards)
        self.assertEqual(cards[-1], "STOP SENT\nPRACTICE\nskill may finish\npick the duck up")
        self.assertNotIn("DUCK: nod\nPRACTICE\nDONE", cards)
        self.assertFalse(any(c.startswith("STOPPED") for c in cards))
        self.assertNotIn("relax", json.dumps(self.duck.log))

    def test_sound_while_the_skill_plays_sends_robot_stop(self):
        self.at_play(0.3, lambda: self.r.event("doorbell", kind=1))
        self.start()
        self.approve(self.card())
        out = self.finish()
        self.assertEqual(self.duck.methods(), ["robot.skills", "robot.do", "robot.stop"])
        self.assertEqual((out["status"], out["ended_by"]), ("stopped", "sound:doorbell"))
        cards = slot_texts(self.r.out, 6)
        self.assertFalse(any(c.startswith("HEARD:") for c in cards))
        self.assertEqual(cards[-1], "STOP SENT\nPRACTICE\nskill may finish\npick the duck up")

    def test_play_length_comes_from_the_duck(self):
        self.assertEqual(duck.skill_play_s(fake_duck.SKILLS, "kick_left"), 0.5 + duck.SKILL_MARGIN_S)
        with_unwind = {"skills": [{"name": "roll", "duration": 1, "unwind_s": 0.5}]}
        self.assertEqual(duck.skill_play_s(with_unwind, "roll"), 1.5 + duck.SKILL_MARGIN_S)
        for answer, name in ((fake_duck.SKILLS, "ground_pick"), (fake_duck.SKILLS, "sit_toggle"),
                             ({"skills": [{"name": "x", "duration": "?"}]}, "x"),
                             ({"skills": [{"name": "x", "duration": -1}]}, "x"), (None, "x")):
            self.assertEqual(duck.skill_play_s(answer, name), duck.SKILL_DEFAULT_S)
        huge = {"skills": [{"name": "x", "duration": 1e9}]}
        self.assertEqual(duck.skill_play_s(huge, "x"), duck.SKILL_MAX_S)

    def test_unknown_skill_answer_lists_the_ducks_own_skills(self):
        out = self.plugin.propose({"skill": "moonwalk"})
        self.assertEqual(out["status"], "refused")
        self.assertEqual(out["skills"], ["nod", "kick_left", "kick_right", "ground_pick", "sit_toggle"])
        self.assertIn("This duck's skills: nod, kick_left", "\n".join(propose_motion.duck_report(out)))


class NothingSent(Base):
    def test_deny_sends_nothing(self):
        self.start()
        v = self.card()
        self.ev(f"DENY {v.prompt_id} {{seq}} swipe")
        out = self.finish()
        self.assertEqual((out["status"], out["reason"]), ("denied", "denied"))
        self.assertEqual(self.dos(), [])
        self.assertEqual(slot_texts(self.r.out, 6)[-1], "DUCK: nod\nPRACTICE\nDENIED, nothing sent")
        self.assertEqual([x["reason"] for x in self.log.lines if "duck_outcome" in x], ["denied"])

    def test_ttl_sends_nothing(self):
        self.start()
        self.card()
        self.r.idle(31.0)
        out = self.finish()
        self.assertEqual((out["status"], out["reason"]), ("denied", "ttl"))
        self.assertEqual(self.dos(), [])
        self.assertIn("DUCK: nod\nPRACTICE\nDENIED, nothing sent", slot_texts(self.r.out, 6))

    def test_a_single_tap_sends_nothing(self):
        self.start()
        v = self.card()
        self.r.idle(1.5)
        self.ev(f"APPROVE {v.prompt_id} {{seq}} tap")
        self.r.idle(1.0)
        self.assertIs(self.r.host.visible, v)
        self.r.idle(30.0)
        out = self.finish()
        self.assertEqual(out["status"], "denied")
        self.assertEqual(self.dos(), [])

    def test_approval_inside_the_first_second_does_not_count(self):
        self.start()
        v = self.card()
        self.approve(v, wait=0.3)
        self.r.idle(0.3)
        self.assertIs(self.r.host.visible, v)
        self.assertEqual(self.dos(), [])
        self.ev(f"DENY {v.prompt_id} {{seq}} swipe")
        self.assertEqual(self.finish()["status"], "denied")
        self.assertEqual(self.dos(), [])

    def test_unknown_skill_is_refused_before_any_card(self):
        self.start("moonwalk")
        out = self.finish()
        self.assertEqual((out["status"], out["reason"]), ("refused", "not a skill this duck knows"))
        self.assertEqual(self.duck.methods(), ["robot.skills"])
        self.assertEqual(list(self.r.host.history), [])  # no prompt was ever queued
        self.assertEqual(slot_texts(self.r.out, 6)[-1],
                         "DUCK: moonwalk\nPRACTICE\nnot a skill this\nduck knows")

    def test_changed_byte_fails_the_hash_check(self):
        self.start()
        v = self.card()
        self.plugin.pending["bytes"] = b'{"skill":"kick_left"}'
        self.approve(v)
        out = self.finish()
        self.assertEqual((out["status"], out["reason"]), ("failed", "hash_mismatch"))
        self.assertEqual(self.dos(), [])
        self.assertEqual(slot_texts(self.r.out, 6)[-1], "DUCK: nod\nPRACTICE\nhash mismatch\nnothing sent")

    def test_not_live_makes_no_duck_call(self):
        self.r.host.on_link("down")
        out = self.plugin.propose({"skill": "nod"})
        self.assertEqual((out["status"], out["reason"]), ("aborted", "not_live"))
        self.assertEqual(self.duck.log, [])

    def test_bad_plans_are_refused_before_any_duck_call(self):
        for body in ({"skill": "nod", "vx": 0.1}, {"skill": "nod", "target": [1, 0]}, {},
                     {"skill": "Nod"}, {"skill": "a" * 16}, {"skill": "nod\nDONE"}, ["nod"]):
            with self.subTest(body=body), self.assertRaises(duck.PlanError):
                self.plugin.propose(body)
        self.assertEqual(self.duck.log, [])

    def test_one_proposal_at_a_time(self):
        self.start()
        self.card()
        self.assertEqual(self.plugin.propose({"skill": "nod"})["status"], "busy")
        self.ev(f"DENY {self.r.host.visible.prompt_id} {{seq}} swipe")
        self.finish()


class CardLines(Base):
    def test_every_line_fits_21_characters(self):
        rows = []
        for skill in ("nod", "a" * 15):
            frozen = duck.plan_bytes(skill)
            req = agent_host.validate_prompt({
                "source": "duck", "session_id": "d", "agent_label": "DUCK",
                "title": f"DUCK: {skill}", "lines": ["PRACTICE  no gate", "dbl tap=go"],
                "answers": "approve_deny", "ttl_s": 30, "robot": False,
                "plan_hash": duck.plan_hash(frozen)})
            rows += [req["title"]] + req["lines"] + [agent_host.footer("duck", 0),
                                                     agent_host.footer("duck", 15)]
        rows += ["REAL  no gate", duck.DENIED_LINE, *duck.NOT_A_SKILL, *duck.STOP_SENT_ROWS,
                 *duck.SKILL_STOP_ROWS, "PLAYING", "swipe up=STOP"]
        for row in rows:
            self.assertLessEqual(len(row), 21, row)

    def test_send_py_dry_run_accepts_the_card(self):
        text = "DUCK: nod\nPRACTICE  no gate\ndbl tap=go\nswipe dn=no\n"
        p = subprocess.run([sys.executable, SEND_PY, "--card", "--slot", "6", "--dry-run"],
                           input=text, capture_output=True, text=True, timeout=20)
        self.assertEqual(p.returncode, 0, p.stderr)
        self.assertIn("DUCK: nod", p.stdout)


class Kind8(Base):
    kinds = KINDS_05 + [8]

    def test_kind8_prompt_layout(self):
        self.start()
        v = self.card()
        self.assertEqual(v.mode, "kind8")
        self.assertIn("DUCK: nod\nPRACTICE  no gate\ndbl tap=go\nswipe dn=no", self.r.out.texts(8))
        self.ev(f"DENY {v.prompt_id} {{seq}} swipe")
        self.finish()


class G2EndToEnd(unittest.TestCase):
    """fake G2 gateway -> g2_bridge -> agent-host -> duck.py -> fake duck."""

    def setUp(self):
        from test_g2_bridge import Stack, wait_for
        self.wait_for = wait_for
        self.st = Stack()
        self.addCleanup(self.st.close)
        self.assertTrue(self.st.live())
        self.duck = fake_duck.FakeDuck()
        self.plugin = duck.DuckPlugin(self.st.core, duck.PracticeTarget(self.duck), max_wait_s=20).attach()
        self.box = {}
        threading.Thread(target=lambda: self.box.update(out=self.plugin.propose({"skill": "nod"})),
                         daemon=True).start()
        self.assertTrue(wait_for(lambda: "DUCK: nod" in (self.st.gw.last_text() or "")))

    def test_double_tap_after_one_second_sends_one_robot_do(self):
        text = self.st.gw.last_text()
        self.assertIn("PRACTICE  no gate", text)
        time.sleep(1.1)
        self.st.gw.touch("double_tap", source=3)
        self.assertTrue(self.wait_for(lambda: "out" in self.box))
        self.assertEqual(self.box["out"]["status"], "done")
        self.assertEqual(self.duck.methods(), ["robot.skills", "robot.do"])

    def test_swipe_down_sends_nothing(self):
        self.st.gw.touch("swipe_down")
        self.assertTrue(self.wait_for(lambda: "out" in self.box))
        self.assertEqual(self.box["out"]["status"], "denied")
        self.assertEqual(self.duck.methods(), ["robot.skills"])


class HttpRoute(unittest.TestCase):
    def serve(self, core, plugin):
        srv = agent_host.make_server(core, port=0, duck=plugin)
        threading.Thread(target=srv.serve_forever, daemon=True).start()
        self.addCleanup(srv.server_close)
        self.addCleanup(srv.shutdown)
        return srv.server_address[1]

    def post(self, port, body):
        conn = http.client.HTTPConnection("127.0.0.1", port, timeout=10)
        try:
            conn.request("POST", agent_host.DUCK_PATH, body=json.dumps(body).encode(),
                         headers={"Content-Type": "application/json"})
            r = conn.getresponse()
            return r.status, json.loads(r.read() or b"null")
        finally:
            conn.close()

    def test_route_runs_the_plugin_and_refuses_bad_plans(self):
        core = agent_host.AgentHost()  # link down: not live
        d = fake_duck.FakeDuck()
        plugin = duck.DuckPlugin(core, duck.PracticeTarget(d)).attach()
        port = self.serve(core, plugin)
        status, body = self.post(port, {"skill": "nod"})
        self.assertEqual((status, body["status"], body["reason"], body["tier"]),
                         (200, "aborted", "not_live", "PRACTICE"))
        status, body = self.post(port, {"skill": "nod", "vx": 0.2})
        self.assertEqual((status, body["code"]), (422, "bad_plan"))
        self.assertEqual(d.log, [])

    def test_propose_motion_duck_against_the_route(self):
        core = agent_host.AgentHost()
        plugin = duck.DuckPlugin(core, duck.PracticeTarget(fake_duck.FakeDuck())).attach()
        port = self.serve(core, plugin)
        out, err = io.StringIO(), io.StringIO()
        with redirect_stdout(out), redirect_stderr(err):
            rc = propose_motion.main(["--duck", "--skill", "nod",
                                      "--agent-host", f"http://127.0.0.1:{port}"])
        self.assertEqual(rc, 1)
        self.assertIn("stopped before the card: not_live.", out.getvalue())
        self.assertIn("Duck PRACTICE (practice), no gate: skill nod", out.getvalue())
        with redirect_stdout(out), redirect_stderr(err):
            rc = propose_motion.main(["--duck", "--cell-status",
                                      "--agent-host", f"http://127.0.0.1:{port}"])
        self.assertEqual(rc, 0)
        self.assertIn("duck PRACTICE · target practice · no gate", out.getvalue())


class ProposeMotion(unittest.TestCase):
    def quiet(self, argv):
        with redirect_stdout(io.StringIO()), redirect_stderr(io.StringIO()):
            return propose_motion.main(argv)

    def test_duck_tools_are_separate_and_plan_tools_unchanged(self):
        self.assertEqual(propose_motion.DUCK_TOOLS, ("duck.do_skill", "duck.state", "status.report"))
        self.assertEqual(propose_motion.PLAN_TOOLS, frozenset({
            "arm.reach", "arm.move_to", "arm.home", "arm.pick", "arm.place", "arm.state",
            "status.report"}))

    def test_duck_takes_skill_or_state_only(self):
        for argv in (["--duck", "--pose", "ready"], ["--duck", "--target-m", "0,0,0.1"],
                     ["--duck", "--skill", "nod", "--preflight"], ["--skill", "nod"],
                     ["--duck", "--skill", "Rm -rf"]):
            with self.subTest(argv=argv):
                self.assertEqual(self.quiet(argv), 2)

    def test_check_prints_the_plan_and_sends_nothing(self):
        buf = io.StringIO()
        with redirect_stdout(buf):
            rc = propose_motion.main(["--duck", "--skill", "nod", "--check",
                                      "--agent-host", "http://127.0.0.1:9"])
        self.assertEqual(rc, 0)
        self.assertEqual(json.loads(buf.getvalue()), {"tool": "duck.do_skill", "plan": {"skill": "nod"}})


if __name__ == "__main__":
    unittest.main()
