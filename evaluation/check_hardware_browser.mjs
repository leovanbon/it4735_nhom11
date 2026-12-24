import { spawn } from 'node:child_process';
import { mkdtemp, readFile, rm, writeFile } from 'node:fs/promises';
import { tmpdir } from 'node:os';
import { join } from 'node:path';
import { setTimeout as sleep } from 'node:timers/promises';

const origin = 'https://iot.handsomeinformaticsclub.xyz';
const room = 'room01';
const device = 'esp32-room01-01';

async function until(get, message, seconds = 12) {
  const end = performance.now() + seconds * 1000;
  do {
    const result = await get();
    if (result) return result;
    await sleep(250);
  } while (performance.now() < end);
  throw new Error(message);
}

async function webdriver(firefox) {
  const address = await new Promise((resolve, reject) => {
    const timeout = setTimeout(() => reject(new Error('Firefox did not open WebDriver BiDi')), 12000);
    let stderr = '';
    firefox.stderr.on('data', chunk => {
      stderr = (stderr + chunk).slice(-2000);
      const open = stderr.match(/WebDriver BiDi listening on (ws:\/\/127\.0\.0\.1:\d+)/);
      if (open) {
        clearTimeout(timeout);
        resolve(open[1]);
      }
    });
    firefox.on('error', error => {
      clearTimeout(timeout);
      reject(error);
    });
    firefox.on('exit', code => {
      clearTimeout(timeout);
      reject(new Error('Firefox stopped with exit code ' + code));
    });
  });
  const socket = new WebSocket(address + '/session');
  await new Promise((resolve, reject) => {
    socket.addEventListener('open', resolve, {once: true});
    socket.addEventListener('error', reject, {once: true});
  });
  let id = 0;
  const pending = new Map();
  socket.addEventListener('message', event => {
    const response = JSON.parse(event.data);
    const complete = pending.get(response.id);
    if (complete) complete(response);
  });
  function send(method, params) {
    return new Promise((resolve, reject) => {
      const requestId = ++id;
      const timer = setTimeout(() => {
        pending.delete(requestId);
        reject(new Error('BiDi request timed out for ' + method));
      }, 24000);
      pending.set(requestId, response => {
        clearTimeout(timer);
        pending.delete(requestId);
        if (response.type === 'error') reject(new Error(method + ': ' + response.message));
        else resolve(response.result);
      });
      socket.send(JSON.stringify({id: requestId, method, params}));
    });
  }
  await send('session.new', {capabilities: {alwaysMatch: {}}});
  return {socket, send};
}

async function pageLogin(evaluate, credentials) {
  await evaluate('(() => { const form = document.getElementById("login"); ' +
    'form.elements.username.value = ' + JSON.stringify(credentials.username) + ';' +
    'form.elements.password.value = ' + JSON.stringify(credentials.password) + ';' +
    'form.requestSubmit(); return true; })()');
  await until(
    () => evaluate('Boolean(typeof rooms !== "undefined" && rooms.some(r => r.id === "' + room + '" && r.source === "hardware"))'),
    'Hardware room is not available after login',
  );
  await evaluate('(showRoom("' + room + '"), true)');
  await until(
    () => evaluate('Boolean(online && reading?.device_id === "' + device + '" && reading?.mode)'),
    'Hardware room remained offline',
    25,
  );
}

async function estimateClock(evaluate) {
  return evaluate('(' + (async function () {
    const estimates = [];
    for (let i = 0; i < 5; i++) {
      const a = Date.now() / 1000;
      const reply = await fetch('/api/state?room=room01');
      const state = await reply.json();
      const b = Date.now() / 1000;
      if (!reply.ok || !Number.isFinite(state.server_time)) throw new Error('Cannot estimate server clock');
      estimates.push({offset_s: state.server_time - (a + b) / 2, rtt_s: b - a});
    }
    return estimates.sort((a, b) => a.rtt_s - b.rtt_s)[0];
  }) + ')()');
}

async function measureDisplays(evaluate) {
  const clock = await estimateClock(evaluate);
  await evaluate('(' + (function () {
    let previous = reading?.sample_id;
    const observations = [];
    const observer = new MutationObserver(() => {
      const id = reading?.sample_id;
      if (!online || !id || id === previous) return;
      previous = id;
      observations.push({
        id, at: Date.now() / 1000, measured: reading.measured_at,
        received: lastReceived, sensor_age_ms: reading.sample_age_ms,
        visible: Number.isFinite(reading.temperature) &&
          document.getElementById('temperature').textContent.trim() === String(reading.temperature),
      });
    });
    observer.observe(document.getElementById('updated'), {childList: true, subtree: true, characterData: true});
    window.__benchDisplay = {observations, observer};
    return true;
  }) + ')()');
  let best = [], latest = [];
  const end = performance.now() + 185000;
  while (performance.now() < end) {
    const all = await evaluate('window.__benchDisplay.observations');
    if (all.length !== latest.length) {
      latest = all;
      const series = [];
      for (const value of all) {
        const [boot, suffix] = value.id.split('-');
        const sequence = Number.parseInt(suffix, 16);
        const prior = series.at(-1);
        const valid = value.visible && Number.isFinite(value.measured) &&
          Number.isFinite(value.received) && Number.isInteger(sequence) &&
          Number.isFinite(value.sensor_age_ms) && value.sensor_age_ms <= 1500;
        if (!valid || (prior && (boot !== prior.boot || sequence !== prior.sequence + 1))) series.length = 0;
        if (valid) {
          series.push({boot, sequence,
            capture_to_vps_s: value.received - value.measured,
            capture_to_dom_s: value.at + clock.offset_s - value.measured,
            vps_to_dom_s: value.at + clock.offset_s - value.received,
          });
        }
        if (series.length > best.length) best = [...series];
        if (best.length >= 20) break;
      }
      console.log('Liên tiếp đã xác minh:', Math.min(best.length, 20), '/ 20');
      if (best.length >= 20) break;
    }
    await sleep(750);
  }
  await evaluate('(window.__benchDisplay.observer.disconnect(), true)');
  const round = x => Math.round(x * 1000) / 1000;
  return {target_samples: 20, total_observed: latest.length, estimated_browser_to_server_offset_s: clock.offset_s,
    clock_probe_rtt_s: clock.rtt_s,
    trials: best.slice(0, 20).map(({boot, sequence, ...metrics}, index) => ({
      trial: index + 1, sequence, ...Object.fromEntries(Object.entries(metrics).map(([k, v]) => [k, round(v)])),
    })),
  };
}

async function measureOffline(evaluate) {
  const clock = await estimateClock(evaluate);
  await evaluate('(' + (function () {
    const node = document.getElementById('status');
    let previous = online;
    const transitions = [];
    const observer = new MutationObserver(() => {
      if (online === previous) return;
      previous = online;
      transitions.push({online, displayed_at: Date.now()/1000,
        last_received: lastReceived, label: node.textContent});
    });
    observer.observe(node, {childList: true, subtree: true, characterData: true});
    window.__benchOffline = {transitions, observer};
    return true;
  }) + ')()');
  console.log('Đang theo dõi trạng thái online/offline thật trên dashboard');
  const transitions = await until(async () => {
    const rows = await evaluate('window.__benchOffline.transitions');
    const at = rows.findIndex(row => !row.online && row.label.includes('ngoại tuyến'));
    return at >= 0 && rows.slice(at + 1).some(row => row.online) ? rows : null;
  }, 'Chưa ghi được cả offline và phục hồi trong khoảng đo', 125);
  await evaluate('(window.__benchOffline.observer.disconnect(), true)');
  const offline = transitions.find(row => !row.online && row.label.includes('ngoại tuyến'));
  const back = transitions.slice(transitions.indexOf(offline) + 1).find(row => row.online);
  return {estimated_browser_to_server_offset_s: clock.offset_s, clock_probe_rtt_s: clock.rtt_s,
    last_sample_to_offline_dom_s: offline.displayed_at + clock.offset_s - offline.last_received,
    offline_to_online_dom_s: back.displayed_at - offline.displayed_at, transitions};
}

async function clickCommand(evaluate, attribute, value) {
  const selector = '[data-' + attribute + '="' + value + '"]';
  return evaluate('(' + (async function (sel) {
    const button = document.querySelector(sel);
    if (!button || button.disabled) throw new Error('Control is unavailable');
    const message = document.getElementById('message');
    return new Promise(resolve => {
      const observer = new MutationObserver(() => {
        const label = message.textContent;
        if (!activeCommand && /^(Đã áp dụng|Bị từ chối|Hết thời gian chờ|Gửi thất bại)/.test(label)) finish(label);
      });
      function finish(label) {
        window.clearTimeout(timer);
        observer.disconnect();
        resolve({label, seconds: (performance.now() - started) / 1000,
          applied: label.startsWith('Đã áp dụng')});
      }
      observer.observe(message, {childList: true, subtree: true, characterData: true});
      const started = performance.now();
      const timer = window.setTimeout(() => finish('Chưa thấy kết quả trên dashboard'), 7000);
      button.click();
    });
  }) + ')(' + JSON.stringify(selector) + ')');
}

async function measureCommands(evaluate) {
  const original = await evaluate('({mode:reading.mode,fan:reading.fan})');
  const trials = [];
  let restore = null;
  try {
    if (original.mode !== 'manual') {
      const result = await clickCommand(evaluate, 'mode', 'manual');
      if (!result.applied) throw new Error('Could not set manual mode: '+result.label);
      await until(() => evaluate('reading?.mode === "manual"'), 'Manual mode not reported');
    }
    for (let i = 0; i < 10; i++) {
      const fanOn = i % 2 === 0 ? !original.fan : original.fan;
      const id = await evaluate('reading?.sample_id');
      const result = await clickCommand(evaluate, 'fan', fanOn);
      const started = performance.now();
      let matched = false;
      if (result.applied) {
        try {
          await until(() => evaluate('Boolean(reading?.sample_id !== ' + JSON.stringify(id) +
            ' && reading?.fan === ' + fanOn + ')'), 'No matching fresh telemetry', 12);
          matched = true;
        } catch (error) {
          console.log(error.message);
        }
      }
      const trial = {trial: i + 1, requested_fan_on: fanOn, ...result, seconds: Math.round(result.seconds * 1000) / 1000,
        fresh_telemetry_matched: matched,
        ack_to_telemetry_observed_s: matched ? Math.round(performance.now() - started) / 1000 : null};
      trials.push(trial);
      console.log('Lệnh', i + 1, fanOn ? 'BẬT' : 'TẮT', trial.label, trial.seconds, matched ? 'telemetry OK' : 'telemetry chưa khớp');
      await sleep(500);
    }
  } finally {
    try {
      const current = await evaluate('({mode:reading?.mode,fan:reading?.fan})');
      if (original.mode !== 'manual' && current.mode !== original.mode) {
        restore = await clickCommand(evaluate, 'mode', original.mode);
        if (restore.applied) await until(() => evaluate('reading?.mode === ' + JSON.stringify(original.mode)), 'Failed to observe restored mode');
      } else if (original.mode === 'manual' && current.fan !== original.fan) {
        restore = await clickCommand(evaluate, 'fan', original.fan);
        if (restore.applied) await until(() => evaluate('reading?.fan === ' + original.fan), 'Failed to observe restored fan state');
      }
    } catch (error) {
      restore = {applied: false, label: error.message};
    }
  }
  return {target_commands: 10, original, restore,
    final: await evaluate('({mode:reading?.mode,fan:reading?.fan})'), trials};
}

const [operation, credentialFile, output] = process.argv.slice(2);
if (!['display', 'commands', 'offline'].includes(operation) || !credentialFile || !output) {
  console.error('Usage: node evaluation/check_hardware_browser.mjs display|commands|offline credentials.json output.json');
  process.exit(2);
}
const credentials = JSON.parse(await readFile(credentialFile, 'utf8'));
if (new URL(credentials.url).origin !== origin) throw new Error('Unexpected account origin');
const profile = await mkdtemp(join(tmpdir(), 'g11-firefox-'));
const started = new Date().toISOString();
const firefox = spawn('firefox', ['--headless', '--no-remote', '--profile', profile, '--remote-debugging-port', '0', 'about:blank'],
  {stdio: ['ignore', 'ignore', 'pipe']});
let bidi;
try {
  bidi = await webdriver(firefox);
  const {context} = await bidi.send('browsingContext.create', {type: 'tab'});
  await bidi.send('browsingContext.navigate', {context, url: origin, wait: 'complete'});
  const evaluate = async expression => {
    const {type, result} = await bidi.send('script.evaluate', {
      expression: '(async () => JSON.stringify(await Promise.resolve(' + expression + ')))()',
      target: {context}, awaitPromise: true,
    });
    if (type !== 'success') throw new Error('Dashboard evaluation failed');
    return JSON.parse(result.value);
  };
  await pageLogin(evaluate, credentials);
  const measure = {display: measureDisplays, commands: measureCommands, offline: measureOffline}[operation];
  const result = await measure(evaluate);
  await writeFile(output, JSON.stringify({data_origin: 'live_esp32_vps_firefox', started_at: started,
    operation, output: result}, null, 2)+'\n');
  console.log('Saved', output);
} finally {
  bidi?.socket.close();
  const exited = new Promise(resolve => firefox.once('exit', () => resolve(true)));
  firefox.kill();
  const stopped = firefox.exitCode !== null || firefox.signalCode !== null ||
    await Promise.race([exited, sleep(2500, false)]);
  if (stopped) await rm(profile, {recursive: true, force: true});
}
