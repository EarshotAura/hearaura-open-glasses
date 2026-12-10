"""Draft 0.6 encoders and decoders in hosts/python/send.py (stdlib only).

Run: python3 -m unittest discover -s tests -p 'test_*.py'
"""
import contextlib
import io
import json
import os
import sys
import unittest

sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "hosts", "python"))
import send  # noqa: E402

KINDS_06 = {1, 2, 3, 4, 5, 6, 7, 8}
KINDS_05 = {1, 2, 3, 4, 5, 6, 7}
LINES = ["ls -la", "cwd:project", "TERMINAL ALSO LIVE"]


def ev(kind, label):
    return bytes([kind]) + label.encode("utf-8")


class PromptRoundTrip(unittest.TestCase):
    def test_round_trip_every_ttl_and_answer(self):
        for ttl in (15, 30, 60, 120):
            for answers in ("approve_deny", "deny_only"):
                frame = send.encode_prompt(42, "RUN? claude", LINES, ttl_s=ttl, answers=answers)
                self.assertEqual(frame[:3], bytes([8, 42, 0x80]))
                self.assertEqual(frame[3] & 0x01, 0, "more bit must be clear")
                d = send.decode_prompt(frame)
                self.assertFalse(d["clear"])
                self.assertEqual(d["prompt_id"], 42)
                self.assertIsNone(d["bearing"])
                self.assertEqual(d["ttl_s"], ttl)
                self.assertEqual(d["answers"], answers)
                self.assertEqual(d["title"], "RUN? claude")
                self.assertEqual(d["lines"], LINES)

    def test_flag_bits_match_spec(self):
        # deny only = bits 2-3 value 2; 120 s = bits 4-5 value 3
        frame = send.encode_prompt(1, "T", ["", "", ""], ttl_s=120, answers="deny_only")
        self.assertEqual(frame[3], (2 << 2) | (3 << 4))
        self.assertEqual(send.encode_prompt(1, "T", ["", "", ""], ttl_s=15)[3], 0)

    def test_reserved_answer_values_read_as_deny_only(self):
        base = bytearray(send.encode_prompt(5, "T", ["a", "b", "c"]))
        for value in (1, 3):
            base[3] = (base[3] & ~0x0C) | (value << 2)
            self.assertEqual(send.decode_prompt(bytes(base))["answers"], "deny_only")

    def test_clear_frame_bytes(self):
        self.assertEqual(send.encode_prompt_clear(0), bytes([8, 0, 0x80, 0x02]))
        self.assertEqual(send.decode_prompt(bytes([8, 9, 0x80, 0x02])), {"clear": True, "prompt_id": 9})

    def test_bad_show_frames_rejected(self):
        with self.assertRaises(send.PromptError):
            send.encode_prompt(0, "T", LINES)  # id 0 only with clear
        with self.assertRaises(send.PromptError):
            send.encode_prompt(1, "T", ["x" * 22, "", ""])  # line over 21
        with self.assertRaises(send.PromptError):
            send.encode_prompt(1, "T", ["a", "b"])  # not 4 lines
        with self.assertRaises(send.PromptError):
            send.encode_prompt(1, "T", LINES, ttl_s=45)
        with self.assertRaises(send.PromptError):
            send.decode_prompt(bytes([8, 0, 0x80, 0x00]) + b"T\na\nb\nc")
        with self.assertRaises(send.PromptError):
            send.decode_prompt(bytes([8, 1, 0x80, 0x00]) + b"only\ntwo")

    def test_frame_size_limit_124(self):
        wide = "€" * 21  # 63 bytes per line
        with self.assertRaises(send.PromptError):
            send.encode_prompt(1, wide, [wide, "", ""])
        frame = send.encode_prompt(1, "x" * 21, ["x" * 21, "x" * 21, "x" * 21])
        self.assertLessEqual(len(frame), 124)


class PromptNeverFragmented(unittest.TestCase):
    def test_decoder_drops_frame_with_more_bit(self):
        frame = bytearray(send.encode_prompt(3, "RUN? claude", LINES))
        frame[3] |= 0x01
        with self.assertRaises(send.PromptError):
            send.decode_prompt(bytes(frame))

    def test_frames_refuses_to_split_kind8(self):
        payload = "RUN? claude\n" + "\n".join(LINES)
        with self.assertRaises(send.PromptError):
            send.frames(send.PROMPT, payload, room=20)

    def test_small_mtu_falls_back_to_card_not_fragments(self):
        mode, frames = send.prompt_frames(3, "RUN? claude", LINES, KINDS_06, mtu=23)
        self.assertEqual(mode, "card4")
        self.assertTrue(all(f[0] == send.CARD for f in frames))
        self.assertGreater(len(frames), 1)


class PromptFallback(unittest.TestCase):
    def test_kind8_when_about_lists_8(self):
        mode, frames = send.prompt_frames(7, "RUN? claude", LINES, KINDS_06)
        self.assertEqual(mode, "kind8")
        self.assertEqual(len(frames), 1)
        self.assertEqual(frames[0][0], 8)

    def test_card_slot4_on_050(self):
        about = {"link": 1, "firmware": "0.5.0", "kinds": [1, 2, 3, 4, 5, 6, 7]}
        kinds = send.parse_about_kinds(about)
        # The card must outlast the host's answer window: a 30 s prompt gets
        # the 60 s card (a 15 s card would vanish while it can still be approved).
        for ttl, code in ((15, 2), (30, 3), (60, 3), (120, 3)):
            mode, frames = send.prompt_frames(7, "RUN? claude", LINES, kinds, ttl_s=ttl)
            self.assertEqual(mode, "card4")
            self.assertEqual(len(frames), 1)
            f = frames[0]
            self.assertEqual((f[0], f[1]), (6, 4))
            self.assertEqual(f[3] & 0x02, 0, "glance_only must be 0")
            self.assertEqual((f[3] >> 3) & 0x03, code)
            self.assertEqual(f[4:].decode(), "RUN? claude\n" + "\n".join(LINES))
        self.assertEqual(send.prompt_clear_frames("card4"), [bytes([6, 4, 0x80, 0x04])])
        card_s = {2: 15, 3: 60}
        for ttl in (15, 30, 60, 120):
            code, answer_s = send.card_prompt_ttl(ttl)
            self.assertGreaterEqual(card_s[code], answer_s)
            self.assertEqual(send.prompt_answer_s("card4", ttl), answer_s)
            self.assertLessEqual(send.prompt_answer_s("note", ttl), send.NOTE_VISIBLE_S)
            self.assertEqual(send.prompt_answer_s("kind8", ttl), ttl)

    def test_note_on_040_and_without_about(self):
        for about in ({"firmware": "0.4.0", "kinds": [1, 2, 3, 4]}, None):
            mode, frames = send.prompt_frames(7, "RUN? claude", LINES, send.parse_about_kinds(about))
            self.assertEqual(mode, "note")
            self.assertEqual(len(frames), 1)
            self.assertEqual(frames[0][0], 4)
            self.assertEqual(frames[0][4:].decode(), "RUN? claude: ls -la")
            self.assertEqual(send.prompt_clear_frames("note"), [])

    def test_reconnect_reset(self):
        self.assertEqual(
            send.reconnect_reset_frames(KINDS_06),
            [bytes([8, 0, 0x80, 0x02]), bytes([6, 4, 0x80, 0x04])],
        )
        self.assertEqual(send.reconnect_reset_frames(KINDS_05), [bytes([6, 4, 0x80, 0x04])])
        self.assertEqual(send.reconnect_reset_frames({1, 2, 3, 4}), [])

    def test_bad_input_rejected_in_every_mode(self):
        for kinds in (KINDS_06, KINDS_05, {1, 2, 3, 4}):
            with self.assertRaises(send.PromptError):
                send.prompt_frames(0, "T", LINES, kinds)
            with self.assertRaises(send.PromptError):
                send.prompt_frames(1, "T", ["x" * 22, "", ""], kinds)
            with self.assertRaises(send.PromptError):
                send.prompt_frames(1, "T", LINES, kinds, ttl_s=45)

    def test_downgrade_never_sends_kind8_to_old_glasses(self):
        self.assertIsNone(send.downgrade_for_kinds(8, 1, 0x80, 0, "x", KINDS_05))


class EventsParse(unittest.TestCase):
    def test_valid_pager_events(self):
        d = send.decode_event(ev(2, "APPROVE 7 12 tap"))
        self.assertEqual(
            (d["type"], d["verb"], d["prompt_id"], d["seq"], d["modifier"]),
            ("input", "APPROVE", 7, 12, "tap"),
        )
        d = send.decode_event(ev(3, "APPROVE 255 65535 nod"))
        self.assertEqual((d["type"], d["prompt_id"], d["seq"], d["modifier"]), ("gesture", 255, 65535, "nod"))
        d = send.decode_event(ev(2, "DENY 7 0"))
        self.assertEqual((d["verb"], d["modifier"]), ("DENY", None))
        for label, kind in (("HOLD 0 4 long", 2), ("HOLD 0 5 triple", 2), ("HOLD 0 6 shake", 3)):
            d = send.decode_event(ev(kind, label))
            self.assertEqual((d["verb"], d["prompt_id"]), ("HOLD", 0))

    def test_sound_is_free_text_not_pager_input(self):
        d = send.decode_event(ev(1, "APPROVE 7 1 tap"))
        self.assertEqual(d["type"], "sound")
        self.assertNotIn("verb", d)

    def test_unknown_or_bad_tokens_ignored(self):
        ignored = [
            ev(2, "OK 7 1 tap"),  # unknown verb
            ev(2, "approve 7 1 tap"),  # case-sensitive
            ev(2, "APPROVE 7 1 wink"),  # unknown modifier
            ev(2, "APPROVE 7 1 nod"),  # gesture modifier on an input event
            ev(3, "APPROVE 7 1 tap"),  # input modifier on a gesture event
            ev(2, "APPROVE 7 1 tap extra"),  # extra token
            ev(2, "APPROVE  7 1 tap"),  # double space
            ev(2, "APPROVE 7"),  # missing seq
            ev(2, "APPROVE 256 1 tap"),  # id out of range
            ev(2, "APPROVE 0 1 tap"),  # APPROVE needs 1..255
            ev(2, "DENY 0 1 tap"),  # DENY needs 1..255
            ev(2, "HOLD 3 1 long"),  # HOLD must use 0
            ev(2, "APPROVE 7 65536 tap"),  # seq out of range
            ev(2, "APPROVE 07 1 tap"),  # leading zero
            ev(2, "APPROVE -7 1 tap"),
            ev(2, "APPROVE 7 1 tap\n"),
            ev(2, "APPROVE ٧ 1 tap"),  # non-ASCII digit
            ev(0, "APPROVE 7 1 tap"),  # kind 0
            ev(4, "APPROVE 7 1 tap"),  # kind 4..255
            ev(255, "APPROVE 7 1 tap"),
            ev(1, "x" * 49),  # label over 48 bytes
            bytes([2, 0xFF, 0xFE]),  # not UTF-8
            b"",
        ]
        for data in ignored:
            self.assertIsNone(send.decode_event(data), data)

    def test_encode_event_round_trip_and_limit(self):
        self.assertEqual(send.decode_event(send.encode_event(3, "DENY 9 2 shake"))["verb"], "DENY")
        with self.assertRaises(ValueError):
            send.encode_event(1, "x" * 49)

    def test_cli_decode_event(self):
        out = io.StringIO()
        with contextlib.redirect_stdout(out):
            send.main(["--decode-event", ev(2, "DENY 4 2 tap").hex()])
        self.assertEqual(json.loads(out.getvalue())["verb"], "DENY")


class AboutFields(unittest.TestCase):
    def test_events_and_inputs_unknown_ignored(self):
        about = json.dumps({
            "link": 1, "kinds": [1, 2, 3, 4, 5, 6, 7, 8],
            "events": [2, 3, 9, "x", True], "inputs": ["tap", "nod", "blink", 4],
            "future": {"anything": 1},
        })
        self.assertEqual(send.parse_about_inputs(about), ({2, 3}, {"tap", "nod"}))
        self.assertEqual(send.parse_about_kinds(about), KINDS_06)

    def test_missing_or_old_about(self):
        self.assertEqual(send.parse_about_inputs(None), (set(), set()))
        self.assertEqual(send.parse_about_inputs({"kinds": [1, 2, 3, 4]}), (set(), set()))
        self.assertEqual(send.parse_about_inputs("not json"), (set(), set()))
        self.assertEqual(send.parse_about_inputs({"events": "2,3", "inputs": "tap"}), (set(), set()))


if __name__ == "__main__":
    unittest.main()
