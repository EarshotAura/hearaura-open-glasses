"""hosts/GESTURES.md is the one gesture table; every other page must agree with it.

Also a grep over hosts/ and docs/ for absolute home paths, ~/projects paths,
email addresses and (when the operator supplies a list) personal names.
"""
import os
import re
import unittest

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))


def read(rel):
    with open(os.path.join(ROOT, rel), encoding="utf-8") as f:
        return f.read()


def table_rows(text):
    """Every markdown table row as a list of stripped cells."""
    rows = []
    for line in text.splitlines():
        line = line.strip()
        if line.startswith("|") and line.endswith("|") and not re.match(r"^\|[-| ]+\|$", line):
            rows.append([c.strip() for c in line.strip("|").split("|")])
    return rows


def row(rows, first):
    for r in rows:
        if r[0].startswith(first):
            return r
    raise AssertionError(f"no table row starting with {first!r}")


def plain(cell):
    return re.sub(r"[*`]", "", cell).strip().lower()


class Canon:
    """The canonical words, read from hosts/GESTURES.md."""

    def __init__(self):
        self.text = read("hosts/GESTURES.md")
        rows = table_rows(self.text)
        g2 = row(rows, "Even Realities G2")
        self.g2 = {"approve": g2[1], "deny": g2[2], "hold": g2[3], "ignored": g2[4]}
        og = row(rows, "Open glasses")
        self.open_hold = og[3]
        self.open_approve = og[1]
        sim = row(rows, "Browser simulator")
        self.sim = {"approve": sim[1], "deny": sim[2], "hold": sim[3]}
        arm = row(rows, "Arm through robot-gate")
        self.arm_hints = re.findall(r"`([^`]+)`", arm[1])
        duck = row(rows, "Duck")
        self.duck_hints = re.findall(r"`([^`]+)`", duck[1])


class TestGestureVocabulary(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.c = Canon()

    def test_canonical_table_is_what_the_rest_assumes(self):
        self.assertEqual(self.c.g2, {"approve": "double tap", "deny": "swipe down",
                                     "hold": "swipe up", "ignored": "single tap"})
        self.assertEqual(self.c.open_hold, "double shake, long press or triple tap")
        self.assertEqual(self.c.duck_hints, ["dbl tap=go", "swipe dn=no", "swipe up=STOP"])
        self.assertEqual(len(self.c.arm_hints), 2)

    def test_one_line_on_stop_hold_and_estop(self):
        line = " ".join(self.c.text.split())
        self.assertIn("The duck's Stop sends `robot.stop` and the duck stays standing; the arm's "
                      "HOLD is a latch only the operator releases; neither is an E-stop (0 PL/SIL).", line)

    def test_g2_bridge_docstring_matches(self):
        src = read("hosts/even-g2/g2_bridge.py")
        doc = src.split('"""', 2)[1]
        found = {}
        for r in table_rows(doc):
            if len(r) < 2:
                continue
            m = re.match(r"`(APPROVE|DENY|HOLD)\b", r[1])
            if m:
                found[{"APPROVE": "approve", "DENY": "deny", "HOLD": "hold"}[m.group(1)]] = r[0]
            elif r[1] == "nothing":
                found["ignored"] = r[0]
        self.assertEqual(found, self.c.g2)

    def test_g2_bridge_card_hints_match(self):
        src = read("hosts/even-g2/g2_bridge.py")
        hints = [re.search(r'^APPROVE_HINT = "([^"]+)"', src, re.M).group(1),
                 re.search(r'^HOLD_HINT = "([^"]+)"', src, re.M).group(1)]
        self.assertEqual(hints, self.c.arm_hints)
        self.assertTrue(hints[0].startswith("2x tap") and "swipe down" in hints[0])
        self.assertTrue(hints[1].startswith(self.c.g2["hold"]))

    def test_even_g2_readme_matches(self):
        rows = table_rows(read("hosts/even-g2/README.md"))
        got = {
            "approve": re.search(r"\*\*([^*]+)\*\*", row(rows, "Approve")[1]).group(1),
            "deny": re.search(r"\*\*([^*]+)\*\*", row(rows, "Deny")[1]).group(1),
            "hold": re.search(r"\*\*([^*]+)\*\*", row(rows, "HOLD")[1]).group(1),
            "ignored": row(rows, "Single tap")[0],
        }
        self.assertEqual({k: plain(v) for k, v in got.items()}, self.c.g2)
        self.assertTrue(row(rows, "Single tap")[1].startswith("Ignored"))

    def test_g2_one_liners_match(self):
        g = self.c.g2
        line = f"{g['approve']} approves, {g['deny']} denies, {g['hold']} is a software HOLD"
        for rel in ("hosts/README.md", "hosts/up.py"):
            with self.subTest(rel):
                self.assertIn(line.lower(), " ".join(read(rel).split()).lower())

    def test_open_glasses_hold_words_match(self):
        text = " ".join(read("hosts/agent-host/README.md").split())
        self.assertIn(f"swipe up on the G2, {self.c.open_hold}", text)
        g = read("hosts/python/gestures.py")
        self.assertIn("HOLD is a double shake", g)
        self.assertIn("HOLD 0 <seq> long|triple", g)
        self.assertIn("nod twice", self.c.open_approve)

    def test_simulator_words_match(self):
        install = " ".join(read("hosts/claude-pager/INSTALL.md").split())
        self.assertIn(f"{self.c.sim['approve']} approves", install)
        self.assertIn("let the 30 s TTL run out", self.c.sim["deny"])
        self.assertIn("let the 30 s TTL run out", install)
        self.assertIn(f"Nod, Shake, Tap and {self.c.sim['hold']} buttons", " ".join(read("hosts/README.md").split()))

    def test_duck_hints_are_drawn_by_duck_py(self):
        src = read("hosts/agent-host/duck.py") + read("hosts/agent-host/agent_host.py")
        for hint in self.c.duck_hints:
            with self.subTest(hint):
                self.assertRegex(src, r'"' + re.escape(hint) + r'"')

    def test_gestures_page_is_linked(self):
        for rel in ("hosts/README.md", "hosts/GETTING-STARTED.md"):
            with self.subTest(rel):
                self.assertIn("GESTURES.md", read(rel))


TEXT_EXT = (".md", ".py", ".js", ".mjs", ".html", ".sh", ".json", ".toml", ".txt", ".css", ".c", ".h")
BAD_PATH = re.compile(r"/home/|~/projects")
EMAIL = re.compile(r"\b[A-Za-z0-9._%+-]+@[A-Za-z0-9-]+(\.[A-Za-z0-9-]+)*\.[A-Za-z]{2,}\b")
EMAIL_OK = re.compile(r"@(example\.(com|org|net)|users\.noreply\.github\.com)$", re.IGNORECASE)


def personal_names():
    """Names to refuse, from the operator, never stored in this public repo.

    OG_PERSONAL_NAMES="name one,name two" or OG_PERSONAL_NAMES_FILE=path (one per line)."""
    names = [n for n in os.environ.get("OG_PERSONAL_NAMES", "").split(",")]
    path = os.environ.get("OG_PERSONAL_NAMES_FILE")
    if path and os.path.isfile(path):
        with open(path, encoding="utf-8") as f:
            names += f.read().splitlines()
    return [n.strip() for n in names if n.strip()]


def name_pattern(names):
    if not names:
        return None
    return re.compile(r"(^|[^A-Za-z])(" + "|".join(re.escape(n) for n in names) + r")($|[^A-Za-z])",
                      re.IGNORECASE)


def public_files():
    for top in ("hosts", "docs"):
        for dirpath, dirnames, filenames in os.walk(os.path.join(ROOT, top)):
            dirnames[:] = [d for d in dirnames if d not in ("__pycache__", "node_modules", ".git")]
            for fn in filenames:
                if fn.endswith(TEXT_EXT):
                    yield os.path.join(dirpath, fn)


def scan(text, names_re=None):
    hits = [m.group(0) for m in BAD_PATH.finditer(text)]
    hits += [m.group(0) for m in EMAIL.finditer(text) if not EMAIL_OK.search(m.group(0))]
    if names_re is not None:
        hits += [m.group(2) for m in names_re.finditer(text)]
    return hits


class TestPublicText(unittest.TestCase):
    def test_no_home_paths_emails_or_names(self):
        names_re = name_pattern(personal_names())
        bad = {}
        for path in public_files():
            with open(path, encoding="utf-8", errors="replace") as f:
                hits = scan(f.read(), names_re)
            if hits:
                bad[os.path.relpath(path, ROOT)] = hits[:5]
        self.assertEqual(bad, {})

    def test_the_grep_can_fail(self):
        for sample in ("see /home/someone/x", "cd ~/projects/pager-test", "mail a.person@mail.test.org"):
            self.assertTrue(scan(sample), sample)
        self.assertEqual(scan("git@example.com, $PROJECT_DIR, ~/.config/g2-gateway.key"), [])
        names_re = name_pattern(["Alex Sample"])
        self.assertEqual(scan("ask alex sample.", names_re), ["alex sample"])
        self.assertEqual(scan("alexsamplex", names_re), [])
        self.assertIsNone(name_pattern([]))


if __name__ == "__main__":
    unittest.main()
