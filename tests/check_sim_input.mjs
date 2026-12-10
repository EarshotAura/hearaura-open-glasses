// Draft 0.6 input back-channel in hosts/sim/protocol.js and index.html.
// Node + stdlib only, fake clock, no network and no browser.
//   node tests/check_sim_input.mjs              run the checks
//   node tests/check_sim_input.mjs --traces     print the Nod/Shake/Tap/Hold
//                                               posts as JSON (used by
//                                               tests/test_bridge_input.py)
import { createRequire } from 'node:module';
import { readFileSync } from 'node:fs';
import { fileURLToPath } from 'node:url';
import path from 'node:path';
import vm from 'node:vm';

const require = createRequire(import.meta.url);
const here = path.dirname(fileURLToPath(import.meta.url));
const simDir = path.join(here, '..', 'hosts', 'sim');
const P = require(path.join(simDir, 'protocol.js'));

let failures = 0;
function check(name, ok, detail) {
  if (ok) {
    console.log('ok   ' + name);
  } else {
    failures++;
    console.log('FAIL ' + name + (detail !== undefined ? ': ' + detail : ''));
  }
}

const flush = () => new Promise((r) => setImmediate(r));

// A pump on a fake clock. post() records what reached the bridge and when.
function makeRig(opts) {
  const o = opts || {};
  const rig = { t: 0, posts: [], timerFn: null, statuses: [], respond: o.respond || (() => 200) };
  rig.pump = new P.SimInputPump({
    now: () => rig.t,
    setTimer: (fn) => { rig.timerFn = fn; return 1; },
    clearTimer: () => { rig.timerFn = null; },
    getPose: () => ({ yaw: 3, pitch: 1, roll: 0 }),
    post: async (body) => {
      const status = rig.respond(body, rig.t);
      if (status === 200) rig.posts.push({ t: rig.t, body });
      return status;
    },
    onStatus: (s) => rig.statuses.push(s),
  });
  rig.run = async (untilMs, at) => {
    while (rig.t < untilMs) {
      rig.t += P.SIM_INPUT_TICK_MS;
      if (at && at[rig.t]) at[rig.t](rig.pump);
      if (rig.timerFn) rig.timerFn();
      await flush();
    }
  };
  return rig;
}

function sensorsTimes(posts) {
  return posts.filter((p) => p.body.type === 'sensors').map((p) => p.t);
}

// agent-host's freshness rule (INTERFACE.md 1.3): stale when
// age > max(1000, 3 * 1000 / rate), rate measured over the last 2 s.
function worstStaleness(times, endMs) {
  let worst = -Infinity;
  let j = 0;
  for (let now = times[0]; now <= endMs; now += 5) {
    while (j + 1 < times.length && times[j + 1] <= now) j++;
    const recent = times.filter((x) => x <= now && x > now - 2000).length;
    const rate = recent / 2;
    const limit = Math.max(1000, rate > 0 ? 3000 / rate : Infinity);
    worst = Math.max(worst, (now - times[j]) - limit);
  }
  return worst; // > 0 means stale at some instant
}

async function emitTraces() {
  // Nod, Nod 0.3 s later; then two Shakes 0.9 s apart; then Tap and Hold.
  const rig = makeRig();
  rig.pump.start();
  await rig.run(12000, {
    2000: (p) => p.playNod(),
    2800: (p) => p.playNod(),
    6000: (p) => p.playShake(),
    6900: (p) => p.playShake(),
    10000: (p) => p.tap(7),
    10500: (p) => p.hold(),
  });
  process.stdout.write(JSON.stringify(rig.posts.map((p) => ({ t_ms: p.t, ...p.body }))));
}

async function main() {
  // --- token from the URL fragment
  const tok = 'AbCdEfGhIjKlMnOpQrStUvWx_-12';
  check('token from #t=', P.parseSimToken('#t=' + tok) === tok);
  check('token among other fragment fields', P.parseSimToken('#x=1&t=' + tok + '&y=2') === tok);
  check('no token', P.parseSimToken('') === null && P.parseSimToken('#t=') === null);
  check('short or odd token refused', P.parseSimToken('#t=abc') === null && P.parseSimToken('#t=' + tok + '<script>') === null);

  // --- pager labels
  check('APPROVE tap label', P.formatPagerLabel('APPROVE', 7, 3, 'tap') === 'APPROVE 7 3 tap');
  check('HOLD long label', P.formatPagerLabel('HOLD', 0, 65535, 'long') === 'HOLD 0 65535 long');
  const bad = [
    ['HOLD', 1, 0, 'long'], ['APPROVE', 0, 0, 'tap'], ['STOP', 1, 0], ['DENY', 256, 0],
    ['DENY', 1, 65536], ['DENY', 1, -1], ['APPROVE', 1, 0, 'wink'], ['APPROVE', 1.5, 0, 'tap'],
  ];
  for (const args of bad) {
    let threw = false;
    try { P.formatPagerLabel(...args); } catch (_) { threw = true; }
    check('label refused ' + JSON.stringify(args), threw);
  }

  // --- idle but connected: heartbeat keeps the sim fresh for 60 s
  {
    const rig = makeRig();
    rig.pump.start();
    await rig.run(60000);
    const times = sensorsTimes(rig.posts);
    const gaps = times.slice(1).map((x, i) => x - times[i]);
    const maxGap = Math.max(...gaps);
    check('idle heartbeat starts at once', times[0] === 0, times[0]);
    check('idle heartbeat is 10 Hz (max gap <= 120 ms)', maxGap <= 120, maxGap);
    check('idle heartbeat about 600 posts in 60 s', times.length >= 590 && times.length <= 610, times.length);
    check('idle-but-connected sim is never stale', worstStaleness(times, 60000) <= -800, worstStaleness(times, 60000));
    check('status live', rig.pump.status === 'live', rig.pump.status);
  }

  // --- gestures and events: posts keep flowing and carry the trace
  {
    const rig = makeRig();
    rig.pump.start();
    await rig.run(10000, {
      1000: (p) => p.playNod(), 1300: (p) => p.playShake(), 4000: (p) => p.tap(9),
      4100: (p) => p.hold(), 5000: (p) => p.playShake(),
    });
    const times = sensorsTimes(rig.posts);
    const gaps = times.slice(1).map((x, i) => x - times[i]);
    check('never stale through gestures', Math.max(...gaps) <= 120 && worstStaleness(times, 10000) <= -800, Math.max(...gaps));
    const pitches = rig.posts
      .filter((p) => p.body.type === 'sensors' && p.t >= 1000 && p.t < 1300)
      .map((p) => Buffer.from(p.body.raw_b64, 'base64').readInt16LE(2) / 100);
    check('nod dips pitch about 14 deg below the pose', Math.min(...pitches) <= 1 - 13 && Math.min(...pitches) >= 1 - 14.5, Math.min(...pitches));
    const lens = new Set(rig.posts.filter((p) => p.body.type === 'sensors').map((p) => Buffer.from(p.body.raw_b64, 'base64').length));
    check('sensor reports are 12 bytes', lens.size === 1 && lens.has(12), [...lens]);
    const events = rig.posts.filter((p) => p.body.type === 'event').map((p) => p.body);
    check('tap and hold events, seq counts up',
      JSON.stringify(events) === JSON.stringify([
        { type: 'event', event_kind: 2, label: 'APPROVE 9 0 tap' },
        { type: 'event', event_kind: 2, label: 'HOLD 0 1 long' },
      ]), JSON.stringify(events));
    rig.pump.stop();
    check('nothing posts after stop', !rig.pump.tap(9) && !rig.pump.playNod());
    rig.pump.start();
    rig.pump.tap(9);
    await flush();
    const last = rig.posts[rig.posts.length - 1].body;
    check('seq resets on a new connection', last.label === 'APPROVE 9 0 tap', last.label);
    let threw = false;
    try { rig.pump.tap(0); } catch (_) { threw = true; }
    check('tap without a prompt id is refused', threw);
  }

  // --- a refused post (409: real BLE glasses connected) pauses the heartbeat
  {
    let refuse = true;
    const rig = makeRig({ respond: () => (refuse ? 409 : 200) });
    rig.pump.start();
    await rig.run(1000);
    check('409 reported as ble-connected', rig.statuses.includes('ble-connected'), rig.statuses);
    check('409 posts nothing', rig.posts.length === 0);
    refuse = false;
    await rig.run(4000);
    check('resumes after the retry pause', rig.posts.length > 0 && rig.pump.status === 'live', rig.statuses);
  }
  {
    const rig = makeRig({ respond: () => 403 });
    let calls = 0;
    const inner = rig.pump.post;
    rig.pump.post = async (b) => { calls++; return inner(b); };
    rig.pump.start();
    await rig.run(4000);
    check('403 reported as bad-token', rig.pump.status === 'bad-token', rig.pump.status);
    check('403 retries only every 2 s', calls <= 3, calls);
  }

  // --- makeSimInputPost sends the token header and JSON content type
  {
    let seen = null;
    const post = P.makeSimInputPost('http://127.0.0.1:8765/', 'tok123', async (url, init) => {
      seen = { url, init };
      return { status: 200 };
    });
    const status = await post({ type: 'event', event_kind: 2, label: 'HOLD 0 0 long' });
    check('post status', status === 200);
    check('post url', seen.url === 'http://127.0.0.1:8765/input', seen.url);
    check('post headers', seen.init.headers['Content-Type'] === 'application/json' && seen.init.headers['X-Sim-Token'] === 'tok123');
    const failing = P.makeSimInputPost('http://x', 't', async () => { throw new Error('down'); });
    check('network error resolves 0', (await failing({})) === 0);
  }

  // --- index.html: inline script parses and the panel is wired
  {
    const html = readFileSync(path.join(simDir, 'index.html'), 'utf8');
    const scripts = [...html.matchAll(/<script(?![^>]*\bsrc=)[^>]*>([\s\S]*?)<\/script>/g)].map((m) => m[1]);
    let parsed = scripts.length > 0;
    for (const src of scripts) {
      try { new vm.Script(src); } catch (e) { parsed = false; console.log(e.message); }
    }
    check('index.html inline scripts parse', parsed);
    for (const id of ['simNodBtn', 'simShakeBtn', 'simTapBtn', 'simHoldBtn', 'simPromptId', 'simInputPill']) {
      check('index.html has #' + id, html.includes('id="' + id + '"') && html.includes("'" + id + "'"));
    }
    check('index.html reads the token from the fragment', html.includes('P.parseSimToken(location.hash)'));
    check('index.html runs the pump', html.includes('new P.SimInputPump('));
  }

  console.log('check_sim_input: ' + failures + ' failures');
  process.exit(failures === 0 ? 0 : 1);
}

if (process.argv.includes('--traces')) {
  emitTraces();
} else {
  main();
}
