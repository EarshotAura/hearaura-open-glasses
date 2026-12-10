#!/usr/bin/env node
// Decodes the frames demo_e2e.py recorded with the simulator's own protocol.js
// and checks that every card and alert the demo depends on decodes as the
// glasses simulator would draw it. Node stdlib only; no browser.
//   node hosts/agent-host/demo_frames.mjs <frames.json>
import fs from "node:fs";
import path from "node:path";
import { createRequire } from "node:module";
import { fileURLToPath } from "node:url";

const require = createRequire(import.meta.url);
const here = path.dirname(fileURLToPath(import.meta.url));
const proto = require(path.join(here, "..", "sim", "protocol.js"));

const file = process.argv[2];
if (!file) {
  console.error("usage: node demo_frames.mjs <frames.json>");
  process.exit(2);
}
const hexes = JSON.parse(fs.readFileSync(file, "utf8"));

// Join continuation chunks (flags bit 0) into logical messages.
const messages = [];
let pending = [];
for (const hex of hexes) {
  const f = proto.decodeCaptionFrame(hex);
  pending.push(hex);
  if (!f.more) {
    messages.push(proto.reassembleFrames(pending));
    pending = [];
  }
}

const cards = messages.filter((m) => m.kindName === "CARD" && !m.decoded.clearSlot);
const alerts = messages.filter((m) => m.kindName === "ALERT");
console.log(`demo_frames: ${hexes.length} frames, ${messages.length} messages, ` +
  `${cards.length} cards, ${alerts.length} alerts`);

let failures = 0;
function check(ok, what) {
  console.log(`  ${ok ? "PASS" : "FAIL"}  ${what}`);
  if (!ok) failures += 1;
}
const card = (pred) => cards.find((m) => pred(m.decoded.title, m.decoded.lines, m.decoded.slot));
const alert = (needle) => alerts.find((m) => m.text.includes(needle));

check(cards.every((m) => m.decoded.title.length <= 21 && m.decoded.lines.every((l) => l.length <= 21)),
  "every card row is at most 21 characters");
check(card((t, l, s) => s === 4 && t.startsWith("BASH ") && l[2] === "TERMINAL ALSO LIVE"),
  "pager prompt in card slot 4 with TERMINAL ALSO LIVE");
check(card((t, l, s) => s === 3 && t.startsWith("SEE SCREEN")), "SEE SCREEN card in slot 3");
check(alerts.some((m) => m.text.startsWith("TEST FAIL") && m.decoded.severity === 2),
  "TEST FAIL alert, severity urgent");
check(card((t, l, s) => s === 5 && t.startsWith("SIM MOVE? ") && l[2] === "SIM no hardware"),
  "robot prompt in slot 5 with SIM no hardware");
check(card((t, l, s) => s === 5 && t.startsWith("SIM DONE ")), "SIM DONE result card in slot 5");
check(Boolean(alert("HOLD SENT")) && alert("HOLD SENT").decoded.severity === 3, "HOLD SENT alert, critical");
check(Boolean(alert("HOLD CONFIRMED")), "HOLD CONFIRMED alert");
check(messages.indexOf(alert("HOLD SENT")) < messages.indexOf(alert("HOLD CONFIRMED")),
  "HOLD SENT drawn before HOLD CONFIRMED");
check(card((t, l) => t === "SIM HOLD" && l.includes("CONFIRMED BY GATE") && l.includes("not an E-stop")),
  "HOLD card: CONFIRMED BY GATE, not an E-stop");
check(cards.filter((m) => m.decoded.slot === 5).every((m) => /SIM/.test(m.text)),
  "every slot 5 robot card says SIM");

console.log(`demo_frames: ${failures} failures`);
process.exit(failures === 0 ? 0 : 1);
