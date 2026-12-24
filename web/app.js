const $ = id => document.getElementById(id);
const names = {
  auto: 'Tự động', manual: 'Thủ công', pending: 'Đợi xác nhận', applied: 'Đã áp dụng',
  rejected: 'Bị từ chối', timeout: 'Hết thời gian chờ', send_failed: 'Gửi thất bại',
};
const presenceLabels = {true: 'Phát hiện có người', false: 'Chưa phát hiện người'};
const roomTime = new Intl.DateTimeFormat('vi-VN', {
  timeZone: 'Asia/Ho_Chi_Minh', dateStyle: 'short', timeStyle: 'medium',
});
const formatDate = ts => roomTime.format(new Date(ts * 1000));
const dateValue = ts => new Date((ts + 7 * 3600) * 1000).toISOString().slice(0, 19);
const timestamp = value => Math.round(Date.parse(value + '+07:00') / 1000);

let account;
let rooms = [];
let roomId;
let overviewVersion = 0;

async function request(path, options) {
  if (roomId && !['/api/rooms', '/api/login', '/api/logout'].includes(path) && !path.startsWith('/api/accounts')) {
    path += (path.includes('?') ? '&' : '?') + 'room=' + encodeURIComponent(roomId);
  }
  const response = await fetch(path, {signal: AbortSignal.timeout(4500), ...options});
  const data = await response.json();
  if (response.status === 401 && !path.startsWith('/api/login')) showLogin();
  if (!response.ok) throw Error(data.error || 'Lỗi máy chủ');
  return data;
}

function change(path, method, data) {
  const options = {method};
  if (data !== undefined) {
    options.headers = {'Content-Type': 'application/json'};
    options.body = JSON.stringify(data);
  }
  return request(path, options);
}

let online = false;
let reading;
let lastReceived;
let offlineTimer;
let commandTimer;
let activeCommand;
let commandStarting = false;
let lastConfig = '';
let configEditing = false;
let stateVersion = 0;

const configForm = $('config');
configForm.oninput = () => { configEditing = true; };
configForm.onsubmit = event => {
  event.preventDefault();
  command('config', Object.fromEntries(
    [...new FormData(configForm)].map(([key, value]) => [key, Number(value)]),
  ));
};
for (const type of ['mode', 'fan', 'scenario']) {
  for (const button of document.querySelectorAll(`[data-${type}]`)) {
    button.onclick = () => command(type, type === 'fan' ? button.dataset.fan === 'true' : button.dataset[type]);
  }
}

function controls() {
  for (const button of document.querySelectorAll('[data-device]')) {
    button.disabled = !online || !reading?.mode || commandStarting || !!activeCommand ||
      (button.hasAttribute('data-fan') && reading.mode !== 'manual');
  }
}

async function command(type, value) {
  commandStarting = true;
  controls();
  $('message').textContent = 'Đang gửi lệnh…';
  const started = performance.now();
  const target = roomId;
  try {
    const result = await change('/api/commands', 'POST', {type, value});
    if (target !== roomId) return;
    activeCommand = {id: result.id, type};
    $('message').textContent = 'Đang chờ thiết bị xác nhận…';
    commandTimer = setTimeout(() => {
      if (!activeCommand) return;
      activeCommand = null;
      $('message').textContent = names.timeout;
      controls();
    }, Math.max(0, 5000 - (performance.now() - started)));
    refresh();
  } catch (error) {
    if (target === roomId) $('message').textContent = error.message;
  } finally {
    if (target === roomId) {
      commandStarting = false;
      controls();
    }
  }
}

function fanContext(sample) {
  if (!sample?.mode) return '';
  if (sample.mode === 'manual') return 'Điều khiển thủ công được ưu tiên hơn lịch và ngưỡng.';
  if (sample.fan_reason === 'schedule') return 'Quạt đang chạy theo lịch đã lưu.';
  if (sample.fan_reason === 'idle') return 'Không có yêu cầu bật quạt từ ngưỡng hoặc lịch.';
  const c = sample.config;
  if (sample.fan_reason === 'co2') return sample.co2 > c.co2_on
    ? 'CO₂ vượt ' + c.co2_on + ' ppm.' : 'Quạt tiếp tục chạy đến khi CO₂ dưới ' + c.co2_off + ' ppm.';
  if (sample.fan_reason === 'temperature') {
    const prefix = sample.profile === 'vacant' ? 'vacant_' : '';
    const on = c[prefix+'temp_on'], off = c[prefix+'temp_off'];
    return sample.temperature != null && sample.temperature > on
      ? 'Nhiệt độ vượt ' + on + ' °C.' : 'Quạt tiếp tục chạy đến khi nhiệt độ dưới ' + off + ' °C.';
  }
  if (!sample.fan) return 'Quạt sẽ bật khi vượt ngưỡng hoặc đến giờ chạy theo lịch.';
  const {temperature, co2, config} = sample;
  const reasons = [];
  if (Number.isFinite(temperature) && temperature > config?.temp_on)
    reasons.push('Nhiệt độ vượt ' + config.temp_on + ' °C');
  if (Number.isFinite(co2) && co2 > config?.co2_on)
    reasons.push('CO₂ vượt ' + config.co2_on + ' ppm');
  // Older devices omit the active demand.
  return reasons.join(' · ') || 'Quạt có thể đang chạy theo lịch hoặc chưa đủ điều kiện tắt theo ngưỡng.';
}

function renderReading() {
  for (const key of ['temperature', 'humidity', 'co2']) {
    $(key).textContent = online && reading ? reading[key] ?? '—' : '—';
  }
  $('presence').textContent = online && typeof reading?.occupied === 'boolean'
    ? presenceLabels[reading.occupied]
    : 'Hiện diện chưa xác định';
  $('updated').textContent = lastReceived ? 'Nhận gần nhất ' + formatDate(lastReceived) : 'Chưa nhận bản tin MQTT';
  $('device').textContent = reading?.mode
    ? `${online ? '' : 'Trạng thái cuối · '}${names[reading.mode]} · Quạt ${reading.fan ? 'bật' : 'tắt'}`
    : 'Chưa có trạng thái điều khiển';

  const profile = $('active-profile');
  profile.textContent = '';
  if (online && reading?.profile && reading.config) {
    const vacant = reading.profile === 'vacant';
    const prefix = vacant ? 'vacant_' : '';
    const wait = reading.vacancy_remaining_s;
    profile.textContent = (vacant ? 'Ngưỡng phòng trống' : 'Ngưỡng có người') +
      ' · Bật trên ' + reading.config[prefix+'temp_on'] + ' °C · Tắt dưới ' +
      reading.config[prefix+'temp_off'] + ' °C' +
      (wait ? ' · Chờ xác nhận phòng trống: ' + wait + ' giây' : '');
  }
  const legacy = !reading?.config?.vacancy_seconds;
  $('vacancy-settings').hidden = $('vacancy-settings').disabled = legacy;
  $('fan-context').textContent = online ? fanContext(reading) : '';
  const alerts = [];
  if (online && reading) {
    if (reading.alarm) alerts.push('Số đo vượt ngưỡng cảnh báo.');
    if (reading.sensor_error) alerts.push('Có lỗi đọc cảm biến.');
    if (reading.co2_status === 'warmup') alerts.push('Cảm biến CO₂ đang làm nóng.');
    if (reading.co2_status === 'out_of_range') alerts.push('Số đo CO₂ ngoài dải.');
  }
  $('alarm').textContent = alerts.join(' ');
  $('alarm').className = 'warn';
  if (!configEditing && reading?.config && JSON.stringify(reading.config) !== lastConfig) {
    const current = reading.config;
    const values = {temp_alarm: current.temp_on, co2_alarm: current.co2_on, humidity_alarm: 80, ...current};
    for (const [key, value] of Object.entries(values)) {
      if (configForm.elements[key]) configForm.elements[key].value = value;
    }
    lastConfig = JSON.stringify(current);
  }
  controls();
}

function commandResult(cmd) {
  const response = cmd.response ? JSON.parse(cmd.response) : null;
  return (names[cmd.status] || cmd.status) + (response?.error ? ' · ' + response.error : '');
}

function renderCommands(commands) {
  const fragment = document.createDocumentFragment();
  for (const cmd of commands) {
    const payload = JSON.parse(cmd.payload);
    const labels = {mode: 'Chế độ', fan: 'Quạt', config: 'Lưu ngưỡng', scenario: 'Kịch bản mô phỏng'};
    const row = document.createElement('tr');
    let description = labels[payload.type] || payload.type;
    if (payload.type === 'mode') description += ' · ' + names[payload.value];
    if (payload.type === 'fan') description += payload.value ? ' · Bật' : ' · Tắt';
    if (cmd.id === activeCommand?.id && cmd.status !== 'pending') {
      if (cmd.status === 'applied' && activeCommand.type === 'config') {
        configEditing = false;
        lastConfig = JSON.stringify(reading?.config);
      }
      clearTimeout(commandTimer);
      activeCommand = null;
      $('message').textContent = commandResult(cmd);
    }
    for (const text of [formatDate(cmd.created), payload.actor ?? '—', description, commandResult(cmd)]) {
      const cell = document.createElement('td');
      cell.textContent = text;
      row.append(cell);
    }
    fragment.append(row);
  }
  $('commands').replaceChildren(fragment);
}

function setStatus(text, className) {
  $('status').textContent = text;
  $('status').className = className;
}

async function refresh() {
  if (!roomId) return;
  const version = ++stateVersion;
  const started = performance.now();
  try {
    const state = await request('/api/state');
    if (version !== stateVersion) return;
    clearTimeout(offlineTimer);
    const remaining = (state.last_received + 15 - state.server_time) * 1000 - (performance.now() - started);
    online = state.online && remaining > 0;
    reading = state.reading;
    lastReceived = state.last_received;
    const hardware = state.source === 'hardware';
    $('sim-controls').hidden = hardware || account?.role !== 'manager';
    setStatus(online ? (hardware ? 'ESP32 đang kết nối' : 'Thiết bị giả lập đang kết nối')
      : 'Thiết bị ngoại tuyến hoặc chưa gửi dữ liệu', online ? '' : 'warn');
    renderCommands(state.commands);
    renderReading();
    if (online) {
      offlineTimer = setTimeout(() => {
        online = false;
        setStatus('Thiết bị ngoại tuyến', 'warn');
        renderReading();
      }, remaining);
    }
  } catch (error) {
    if (version !== stateVersion) return;
    clearTimeout(offlineTimer);
    online = false;
    setStatus('Mất kết nối máy chủ', 'bad');
    renderReading();
  }
}
controls();
setInterval(refresh, 1000);

const timetableForm = $('timetable-form');
let classId;
let planSignature;
let planRequest = 0;

function resetClass() {
  classId = null;
  timetableForm.reset();
  $('class-save').textContent = 'Thêm buổi học';
  $('class-reset').hidden = true;
}

function editClass(item) {
  classId = item.id;
  timetableForm.elements.title.value = item.title;
  timetableForm.elements.start.value = dateValue(item.start).slice(0, 16);
  timetableForm.elements.end.value = dateValue(item.end).slice(0, 16);
  $('class-save').textContent = 'Lưu buổi học';
  $('class-reset').hidden = false;
  timetableForm.elements.title.focus();
}

$('class-reset').onclick = resetClass;

async function savePlan(path, method, data, message, done) {
  const target = roomId;
  try {
    await change(path, method, data);
    if (target !== roomId) return;
    if (done) done();
    $('plan-message').textContent = message;
    refreshPlan();
  } catch (error) {
    if (target === roomId) $('plan-message').textContent = error.message;
  }
}

timetableForm.onsubmit = event => {
  event.preventDefault();
  const fields = timetableForm.elements;
  savePlan(classId ? '/api/timetable/' + classId : '/api/timetable', classId ? 'PUT' : 'POST',
    {title: fields.title.value, start: timestamp(fields.start.value), end: timestamp(fields.end.value)},
    'Đã lưu buổi học.', resetClass);
};

function rowActions(actions) {
  const group = document.createElement('div');
  group.className = 'buttons';
  for (const [title, run] of actions) {
    const button = document.createElement('button');
    button.type = 'button';
    button.textContent = title;
    button.onclick = run;
    group.append(button);
  }
  return group;
}

function planRow(title, details, actions) {
  const row = document.createElement('li');
  const label = document.createElement('strong');
  label.textContent = title;
  row.append(label);
  for (const text of details) {
    const line = document.createElement('div');
    line.textContent = text;
    row.append(line);
  }
  if (actions.length) row.append(rowActions(actions));
  return row;
}

function renderPlan(plan) {
  const occupancy = plan.occupied === true ? 'Phòng đang có người.'
    : plan.occupied === false ? 'Cảm biến hiện chưa phát hiện người.' : 'Chưa có trạng thái hiện diện mới.';
  $('plan-current').textContent = !plan.occupied && plan.next_presence
    ? occupancy + ' Dự kiến có người từ ' + formatDate(plan.next_presence) + '.' : occupancy;
  const synced = plan.sync && JSON.stringify(plan.windows) === JSON.stringify(plan.sync.value.windows);
  $('plan-sync').textContent = synced
    ? `Lịch gửi thiết bị · ${commandResult(plan.sync)} · ${plan.windows.length} khung giờ`
    : plan.windows.length || plan.sync ? 'Lịch quạt đang chờ đồng bộ.' : 'Chưa có khung giờ chạy quạt.';

  const canManage = account.role === 'manager';
  const signature = JSON.stringify([plan.timetable, plan.predictions]);
  if (signature === planSignature) return;
  planSignature = signature;
  const classes = document.createElement('ul');
  for (const item of plan.timetable) {
    classes.append(planRow(item.title, [formatDate(item.start) + ' → ' + formatDate(item.end)], canManage ? [
      ['Sửa', () => editClass(item)],
      ['Xóa', () => {
        if (!confirm('Xóa buổi học ' + item.title + '?')) return;
        savePlan('/api/timetable/' + item.id, 'DELETE', undefined, 'Đã xóa buổi học.', () => {
          if (item.id === classId) resetClass();
        });
      }],
    ] : []));
  }
  $('timetable').replaceChildren(classes.children.length ? classes : 'Chưa có buổi học.');

  const events = document.createElement('ul');
  for (const item of plan.predictions) {
    const path = '/api/plan/' + item.key;
    const fan = item.override === 'cancelled' ? 'Đã hủy khung giờ quạt'
      : 'Quạt ' + formatDate(item.fan_start) + ' → ' + formatDate(item.fan_end);
    const actions = [];
    if (item.override) actions.push(['Khôi phục lịch', () =>
      savePlan(path, 'PUT', {action: 'restore'}, 'Đã khôi phục lịch quạt.')]);
    const basis = 'Theo thời khóa biểu';
    events.append(planRow(item.title, [basis + ' · ' + formatDate(item.start) + ' → ' + formatDate(item.end), fan], canManage ? actions : []));
  }
  $('predictions').replaceChildren(events.children.length ? events : 'Chưa có buổi học trong 24 giờ tới.');
}

async function refreshPlan() {
  if (!roomId) return;
  const version = ++planRequest;
  try {
    const plan = await request('/api/plan');
    if (version === planRequest) renderPlan(plan);
  } catch (error) {
    if (version === planRequest) $('plan-sync').textContent = 'Không cập nhật được lịch quạt.';
  }
}
setInterval(refreshPlan, 2500);

const svgNS = 'http://www.w3.org/2000/svg';
function svgElement(tag, attributes, text) {
  const element = document.createElementNS(svgNS, tag);
  for (const [key, value] of Object.entries(attributes)) element.setAttribute(key, value);
  if (text !== undefined) element.textContent = text;
  return element;
}
const chartSeries = [
  {key: 'temperature', label: 'Nhiệt độ (°C)', unit: '°C', color: '#1764bd', minimumStep: 0.1, digits: 1},
  {key: 'humidity', label: 'Độ ẩm (%RH)', unit: '%RH', color: '#167052', minimumStep: 0.1, digits: 1},
  {key: 'co2', label: 'CO₂ (ppm)', unit: 'ppm', color: '#ad4d0a', minimumStep: 50, digits: 0},
  {key: 'occupied', label: 'Lịch sử hiện diện', color: '#7046a0', states: ['Chưa thấy', 'Có người']},
];
const chartIntervals = 4;
const minimumChartSpan = 30;
let chartRange = null;
let chartOverview = null;
let chartCursor = null;
let chartDragging = false;
let chartRequest = null;

function chartTicks(low, high, metric) {
  const target = Math.max(metric.minimumStep, (high - low) / chartIntervals);
  const magnitude = 10 ** Math.floor(Math.log10(target));
  const midpoint = (low + high) / 2;
  for (const multiplier of [1, 2, 5, 10, 20]) {
    const step = multiplier * magnitude;
    if (step < target) continue;
    let bottom = (Math.round(midpoint / step) - chartIntervals / 2) * step;
    if (metric.key === 'humidity') {
      if (step * chartIntervals > 100) return [0, 25, 50, 75, 100];
      bottom = Math.max(0, Math.min(bottom, 100 - chartIntervals * step));
    } else if (metric.key === 'co2') {
      bottom = Math.max(0, bottom);
    }
    if (bottom <= low + 1e-8 && bottom + chartIntervals * step >= high - 1e-8) {
      return Array.from({length: chartIntervals + 1}, (_, index) => bottom + index * step);
    }
  }
}

function chartValue(row, metric) {
  const value = row[metric.key];
  return metric.states ? (typeof value === 'boolean' ? Number(value) : null) : value;
}

function drawChartSeries(svg, rows, metric, x, y) {
  const {key, color} = metric;
  let segment = [];
  let previous = null;
  function flush() {
    if (segment.length > 1) {
      const points = segment.map(row => `${x(row)},${y(chartValue(row, metric))}`).join(' ');
      svg.append(svgElement('polyline', {points, fill: 'none', stroke: color, 'stroke-width': 2}));
    }
    if (segment.length === 1 || rows.length <= 60) {
      for (const row of segment) {
        svg.append(svgElement('circle', {cx: x(row), cy: y(chartValue(row, metric)), r: 2.5, fill: color}));
      }
    }
    segment = [];
  }

  for (const row of rows) {
    if (!Number.isFinite(chartValue(row, metric))) {
      flush();
      previous = null;
      continue;
    }
    if (previous !== null && row.segments[key] !== previous) flush();
    segment.push(row);
    previous = row.segments[key];
  }
  flush();
}

function drawMeasurementChart(rows, width, metric, ticks, {start, end}) {
  const plot = {left: metric.states ? 74 : 44, right: width - 8, top: 12, bottom: 132};
  const x = row => start === end
    ? (plot.left + plot.right) / 2
    : plot.left + (row.received - start) / (end - start) * (plot.right - plot.left);
  const min = ticks[0];
  const max = ticks.at(-1);
  const y = value => plot.bottom - (value - min) / (max - min) * (plot.bottom - plot.top);
  const svg = svgElement('svg', {
    viewBox: `0 0 ${width} 160`,
    role: 'img',
    'aria-label': metric.label + ' theo thời gian',
  });
  for (const value of ticks) {
    const lineY = y(value);
    svg.append(svgElement('line', {x1: plot.left, x2: plot.right, y1: lineY, y2: lineY, stroke: '#d1d9e0'}));
    svg.append(svgElement('text', {
      x: plot.left - 7, y: lineY + 4, 'text-anchor': 'end', fill: '#59636e', 'font-size': 12,
    }, metric.states ? metric.states[value] : value.toFixed(metric.digits)));
  }
  drawChartSeries(svg, rows, metric, x, y);

  const dates = start === end
    ? [[x(rows[0]), start, 'middle']]
    : [[width < 360 ? 2 : plot.left, start, 'start'], [plot.right, end, 'end']];
  for (const [position, timestamp, anchor] of dates) {
    svg.append(svgElement('text', {
      x: position, y: 153, 'text-anchor': anchor, fill: '#59636e', 'font-size': 12,
    }, formatDate(timestamp)));
  }
  return addChartInteraction(svg, rows, metric, plot, {start, end}, x, y);
}

function addChartInteraction(svg, rows, metric, plot, range, x, y) {
  const view = document.createElement('div');
  view.className = 'chart-view';
  view.dataset.metric = metric.key;
  view.tabIndex = 0;
  view.setAttribute('aria-label', metric.label);
  view.setAttribute('aria-describedby', 'chart-help');
  const tooltip = document.createElement('div');
  tooltip.className = 'chart-tooltip';
  tooltip.hidden = true;
  const value = document.createElement('strong');
  const time = document.createElement('time');
  tooltip.append(value, time);
  const selection = svgElement('rect', {
    y: plot.top, height: plot.bottom - plot.top, fill: '#0969da', opacity: .16, hidden: '',
  });
  const line = svgElement('line', {y1: plot.top, y2: plot.bottom, stroke: '#64748b', hidden: ''});
  const point = svgElement('circle', {r: 4, fill: metric.color, stroke: '#fff', hidden: ''});
  const target = svgElement('rect', {
    x: plot.left, y: plot.top, width: plot.right - plot.left, height: plot.bottom - plot.top,
    fill: 'transparent', class: 'chart-plot',
  });
  svg.append(selection, line, point, target);
  view.append(svg, tooltip);
  const selectedIndex = ts => rows.reduce((best, row, index) =>
    Math.abs(row.received - ts) < Math.abs(rows[best].received - ts) ? index : best, 0);
  let activeIndex = -1;
  let drag = null;

  function inspect(index, pinned = false) {
    const row = rows[index];
    activeIndex = index;
    chartCursor = {key: metric.key, time: row.received, pinned};
    const sample = chartValue(row, metric);
    const known = Number.isFinite(sample);
    value.textContent = metric.states ? (presenceLabels[row.occupied] ?? 'Chưa xác định hiện diện')
      : known ? String(sample).replace('.', ',') + ' ' + metric.unit : 'Không có số đo';
    time.textContent = formatDate(row.received);
    time.dateTime = new Date(row.received * 1000).toISOString();
    const position = x(row);
    line.setAttribute('x1', position);
    line.setAttribute('x2', position);
    line.removeAttribute('hidden');
    point.toggleAttribute('hidden', !known);
    if (known) {
      point.setAttribute('cx', position);
      point.setAttribute('cy', y(sample));
    }
    tooltip.hidden = false;
    const bounds = target.getBoundingClientRect();
    const px = bounds.left - view.getBoundingClientRect().left +
      (position - plot.left) / (plot.right - plot.left) * bounds.width;
    tooltip.style.left = Math.max(0, Math.min(view.clientWidth - tooltip.offsetWidth, px + 9)) + 'px';
  }

  function clear() {
    tooltip.hidden = true;
    line.setAttribute('hidden', '');
    point.setAttribute('hidden', '');
    if (chartCursor?.key === metric.key) chartCursor = null;
  }

  function pointerPosition(event) {
    const bounds = target.getBoundingClientRect();
    const fraction = Math.max(0, Math.min(1, (event.clientX - bounds.left) / bounds.width));
    return {x: plot.left + fraction * (plot.right - plot.left),
      time: range.start + fraction * (range.end - range.start)};
  }

  function inspectPointer(event, pinned) {
    const position = pointerPosition(event);
    const index = selectedIndex(position.time);
    if (!pinned && Math.abs(x(rows[index]) - position.x) > 24) clear();
    else inspect(index, pinned);
  }

  target.onpointerdown = event => {
    if (event.pointerType === 'touch' || event.button !== 0 || !event.isPrimary) return;
    drag = {id: event.pointerId, clientX: event.clientX, ...pointerPosition(event)};
    chartDragging = true;
    target.setPointerCapture(event.pointerId);
  };
  target.onpointermove = event => {
    if (drag?.id === event.pointerId) {
      const position = pointerPosition(event);
      selection.setAttribute('x', Math.min(drag.x, position.x));
      selection.setAttribute('width', Math.abs(drag.x - position.x));
      selection.removeAttribute('hidden');
    } else if (event.pointerType !== 'touch') {
      inspectPointer(event, false);
    }
  };
  target.onpointerup = event => {
    const started = drag?.id === event.pointerId ? drag : null;
    if (started) {
      drag = null;
      chartDragging = false;
      selection.setAttribute('hidden', '');
      if (Math.abs(event.clientX - started.clientX) >= 8 && range.end - range.start > minimumChartSpan) {
        const stop = pointerPosition(event).time;
        const span = Math.max(minimumChartSpan, Math.abs(stop - started.time));
        setChartRange(centeredChartRange((stop + started.time) / 2, span, range));
        return;
      }
    }
    inspectPointer(event, true);
  };
  target.onlostpointercapture = () => {
    if (!drag) return;
    drag = null;
    chartDragging = false;
    selection.setAttribute('hidden', '');
  };
  target.onpointerleave = () => {
    if (!drag && chartCursor?.key === metric.key && !chartCursor.pinned) clear();
  };
  view.onkeydown = event => {
    if (event.key === 'Escape') {
      clear();
      return;
    }
    if (event.key !== 'ArrowLeft' && event.key !== 'ArrowRight') return;
    event.preventDefault();
    const next = activeIndex < 0 ? 0 : activeIndex + (event.key === 'ArrowRight' ? 1 : -1);
    inspect(Math.max(0, Math.min(rows.length - 1, next)), true);
  };
  view.onblur = () => {
    if (chartCursor?.key === metric.key && !chartCursor.pinned) clear();
  };
  if (chartCursor?.key === metric.key) {
    const cursor = chartCursor;
    requestAnimationFrame(() => {
      if (view.isConnected && chartCursor === cursor) inspect(selectedIndex(cursor.time), cursor.pinned);
    });
  }
  return view;
}

function drawCharts(rows, availableWidth, range) {
  const charts = document.createDocumentFragment();
  const width = Math.max(240, availableWidth || 900);
  for (const metric of chartSeries) {
    const section = document.createElement('section');
    const heading = document.createElement('h3');
    heading.textContent = metric.label;
    section.append(heading);
    const values = rows.map(row => chartValue(row, metric)).filter(Number.isFinite);
    if (values.length) {
      const ticks = metric.states ? [0, 1] : chartTicks(Math.min(...values), Math.max(...values), metric);
      section.append(drawMeasurementChart(rows, width, metric, ticks, range));
    } else {
      const empty = document.createElement('p');
      empty.textContent = metric.states ? 'Chưa có mẫu hiện diện.' : 'Chưa có mẫu hợp lệ.';
      section.append(empty);
    }
    charts.append(section);
  }
  return charts;
}
function centeredChartRange(center, span, bounds) {
  const size = Math.min(span, bounds.end - bounds.start);
  const start = Math.max(bounds.start, Math.min(center - size / 2, bounds.end - size));
  return {start, end: Math.min(bounds.end, start + size)};
}

function updateChartControls() {
  const range = chartRange || chartOverview;
  $('chart-zoom-in').disabled = !range || range.end - range.start <= minimumChartSpan;
  $('chart-zoom-out').disabled = $('chart-reset').disabled = !chartRange;
}

function setChartRange(range) {
  chartRange = range;
  chartRequest = null;
  chartCursor = null;
  chartDragging = false;
  if (!range) chartOverview = null;
  updateChartControls();
  updateCharts();
}

function zoomChart(factor) {
  const range = chartRange || chartOverview;
  if (!range || !chartOverview) return;
  const span = Math.max(minimumChartSpan, (range.end - range.start) * factor);
  const center = chartCursor?.time ?? (range.start + range.end) / 2;
  setChartRange(span >= chartOverview.end - chartOverview.start
    ? null : centeredChartRange(center, span, chartOverview));
}

async function updateCharts() {
  if (!$('charts').clientWidth || !roomId || chartDragging || chartRequest) return;
  const target = roomId;
  const hours = $('chart-hours').value;
  const range = chartRange;
  const requestId = {};
  chartRequest = requestId;
  const query = range ? `start=${range.start}&end=${range.end}` : `hours=${hours}`;
  try {
    const rows = await request('/api/history?' + query);
    if (chartRequest !== requestId || chartDragging || target !== roomId) return;
    if (!range) chartOverview = rows.length ? {start: rows[0].received, end: rows.at(-1).received} : null;
    const charts = $('charts');
    const focused = document.activeElement?.dataset.metric;
    charts.replaceChildren(drawCharts(rows, charts.clientWidth, range || chartOverview));
    if (focused) charts.querySelector(`[data-metric="${focused}"]`)?.focus({preventScroll: true});
    updateChartControls();
    $('chart-status').textContent = range
      ? `${formatDate(range.start)} – ${formatDate(range.end)} · ${rows.length} điểm hiển thị`
      : rows.length ? 'Mẫu cuối · ' + formatDate(rows.at(-1).received) : 'Chờ bản tin đầu tiên từ thiết bị.';
  } catch (error) {
    if (chartRequest === requestId) $('chart-status').textContent = 'Không cập nhật được biểu đồ.';
  } finally {
    if (chartRequest === requestId) chartRequest = null;
  }
}
$('chart-hours').onchange = () => setChartRange(null);
$('chart-zoom-in').onclick = () => zoomChart(.5);
$('chart-zoom-out').onclick = () => zoomChart(2);
$('chart-reset').onclick = () => setChartRange(null);
setInterval(updateCharts, 5000);

function selectView(view) {
  for (const panel of document.querySelectorAll('[data-panel]'))
    panel.hidden = panel.dataset.panel !== view;
  for (const button of document.querySelectorAll('[data-view]'))
    button.setAttribute('aria-pressed', String(button.dataset.view === view));
  if (view === 'history') updateCharts();
}

for (const button of document.querySelectorAll('[data-view]'))
  button.onclick = () => selectView(button.dataset.view);

function showLogin() {
  selectView('live');
  account = null;
  rooms = [];
  roomId = null;
  setChartRange(null);
  $('account-management').open = false;
  $('account-management').hidden = true;
  ++accountsVersion;
  resetAccountForm();
  ++overviewVersion;
  ++stateVersion;
  ++planRequest;
  clearTimeout(offlineTimer);
  clearTimeout(commandTimer);
  activeCommand = null;
  $('workspace').hidden = true;
  $('room-detail').hidden = true;
  $('sign-in').hidden = false;
}

function showRoom(id) {
  if (id === roomId) return;
  const room = rooms.find(item => item.id === id);
  if (!room) return;
  roomId = id;
  ++stateVersion;
  ++planRequest;
  clearTimeout(offlineTimer);
  clearTimeout(commandTimer);
  activeCommand = null;
  commandStarting = false;
  reading = null;
  lastReceived = null;
  online = false;
  lastConfig = '';
  configEditing = false;
  planSignature = undefined;
  configForm.reset();
  resetClass();
  const canManage = account.role === 'manager';
  $('sim-controls').open = false;
  $('sim-controls').hidden = true;
  $('config-card').hidden = !canManage;
  timetableForm.hidden = !canManage;
  $('room-title').textContent = room.building + ' · ' + room.label +
    (room.source === 'simulator' ? ' · Giả lập' : '');
  $('room-detail').hidden = false;
  for (const name of ['commands', 'charts', 'timetable', 'predictions', 'plan-current', 'plan-sync', 'plan-message', 'message']) {
    $(name).replaceChildren();
  }
  $('chart-status').textContent = 'Đang tải dữ liệu…';
  setStatus('Đang kết nối thiết bị…', '');
  renderReading();
  refresh();
  refreshPlan();
  setChartRange(null);
}

function setOptions(select, items, includeAll) {
  const last = select.value;
  const desired = includeAll ? [['', 'Tất cả']] : [];
  desired.push(...items);
  if (JSON.stringify(desired) === JSON.stringify([...select.options].map(item => [item.value, item.text]))) return;
  select.replaceChildren(...desired.map(([value, text]) => new Option(text, value)));
  if (desired.some(([value]) => value === last)) select.value = last;
}

function renderOverview() {
  if (!account || account.role !== 'manager') return;
  const building = $('building-filter').value;
  const filter = $('room-filter').value;
  const inBuilding = rooms.filter(room => !building || building === room.building);
  const hasAlert = room => room.reading?.alarm || room.reading?.sensor_error;
  const stats = [
    `${inBuilding.length} phòng`, `${inBuilding.filter(room => room.online).length} đang kết nối`,
    `${inBuilding.filter(hasAlert).length} cảnh báo`, `${inBuilding.filter(room => room.reading?.fan).length} quạt đang bật`,
  ];
  $('overview-stats').textContent = stats.join(' · ');
  const list = inBuilding.filter(room => !filter ||
    (filter === 'alert' && hasAlert(room)) ||
    (filter === 'offline' && !room.online) ||
    (filter === 'fan' && room.reading?.fan));
  const fragment = document.createDocumentFragment();
  for (const room of list) {
    const tr = document.createElement('tr');
    const label = document.createElement('td');
    const link = document.createElement('button');
    link.type = 'button';
    link.textContent = room.building + ' · ' + room.label + (room.source === 'simulator' ? ' · Giả lập' : '');
    link.onclick = () => {
      selectView('live');
      showRoom(room.id);
      $('room-nav').scrollIntoView({block: 'start'});
    };
    label.append(link);
    tr.append(label);
    const data = room.reading;
    for (const value of [
      room.online ? 'Trực tuyến' : 'Ngoại tuyến',
      data?.temperature != null ? data.temperature + ' °C' : '—',
      data?.humidity != null ? data.humidity + ' %RH' : '—',
      data?.co2 != null ? data.co2 + ' ppm' : '—',
      typeof data?.occupied === 'boolean' ? (data.occupied ? 'Có người' : 'Chưa phát hiện') : '—',
      typeof data?.fan === 'boolean' ? (data.fan ? 'Bật' : 'Tắt') : '—',
      hasAlert(room) ? (data.alarm ? 'Vượt ngưỡng' : 'Lỗi cảm biến') : '—',
    ]) {
      const td = document.createElement('td');
      td.textContent = value;
      tr.append(td);
    }
    fragment.append(tr);
  }
  if (!list.length) {
    const row = document.createElement('tr');
    const cell = document.createElement('td');
    cell.colSpan = 8;
    cell.textContent = 'Không có phòng phù hợp.';
    row.append(cell);
    fragment.append(row);
  }
  if (!$('room-list').contains(document.activeElement)) $('room-list').replaceChildren(fragment);
}

async function refreshOverview() {
  const version = ++overviewVersion;
  try {
    const site = await request('/api/rooms');
    if (version !== overviewVersion) return;
    account = site.user;
    rooms = site.rooms;
    $('account').textContent = account.name + ' · ' + (account.role === 'manager' ? 'Quản lý tòa nhà' : 'Giảng viên');
    $('sign-in').hidden = true;
    $('workspace').hidden = false;
    $('room-nav').hidden = !rooms.length && account.role !== 'manager';
    $('settings-button').hidden = account.role !== 'manager';
    $('overview').hidden = account.role !== 'manager';
    $('account-management').hidden = account.role !== 'manager';
    $('assigned-panel').hidden = account.role !== 'lecturer' || rooms.length < 2;
    const buildings = [...new Set(rooms.map(room => room.building))].sort();
    setOptions($('building-filter'), buildings.map(name => [name, name]), true);
    setOptions($('assigned-room'), rooms.map(room => [room.id, room.building + ' · ' + room.label]), false);
    renderOverview();
    if (!roomId && rooms.length) showRoom(rooms[0].id);
  } catch (error) {
    if (version !== overviewVersion) return;
    if (!account) showLogin();
    else $('overview-stats').textContent = 'Không cập nhật được tổng quan.';
  }
}
const accountPanel = $('account-management');
const accountForm = $('account-form');
const accountFields = accountForm.elements;
let editingAccount;
let accountsVersion = 0;

function resetAccountForm() {
  editingAccount = undefined;
  accountForm.reset();
  accountFields.username.readOnly = false;
  accountFields.password.required = true;
  $('account-password-label').textContent = 'Mật khẩu';
  $('account-save').textContent = 'Tạo tài khoản';
  $('account-cancel').hidden = true;
}

function editAccount(record) {
  editingAccount = record.username;
  accountFields.username.value = record.username;
  accountFields.username.readOnly = true;
  accountFields.password.value = '';
  accountFields.password.required = false;
  accountFields.enabled.checked = record.enabled;
  for (const checkbox of $('account-rooms').querySelectorAll('input')) {
    checkbox.checked = record.rooms.includes(checkbox.value);
  }
  $('account-password-label').textContent = 'Mật khẩu mới (tùy chọn)';
  $('account-save').textContent = 'Lưu tài khoản';
  $('account-cancel').hidden = false;
  accountFields.password.focus();
}

async function refreshAccounts() {
  const version = ++accountsVersion;
  try {
    const data = await request('/api/accounts');
    if (version !== accountsVersion || account?.role !== 'manager') return;
    const labels = new Map(data.rooms.map(room => [room.id, room.building + ' · ' + room.label]));
    const list = document.createDocumentFragment();
    for (const record of data.accounts) {
      const row = document.createElement('tr');
      for (const text of [
        record.username, record.rooms.map(id => labels.get(id) ?? id).join(', '),
        record.enabled ? 'Đang hoạt động' : 'Đã khóa',
      ]) {
        const cell = document.createElement('td');
        cell.textContent = text;
        row.append(cell);
      }
      const action = document.createElement('td');
      const button = document.createElement('button');
      button.type = 'button';
      button.textContent = 'Sửa';
      button.setAttribute('aria-label', 'Sửa tài khoản ' + record.username);
      button.onclick = () => editAccount(record);
      action.append(button);
      row.append(action);
      list.append(row);
    }
    $('account-list').replaceChildren(list);
    $('account-rooms').replaceChildren(...data.rooms.map(room => {
      const label = document.createElement('label');
      label.className = 'account-checkbox';
      const checkbox = document.createElement('input');
      checkbox.type = 'checkbox';
      checkbox.name = 'rooms';
      checkbox.value = room.id;
      label.append(checkbox, labels.get(room.id));
      return label;
    }));
  } catch (error) {
    if (version === accountsVersion) $('account-message').textContent = error.message;
  }
}

accountPanel.ontoggle = () => {
  if (accountPanel.open && account?.role === 'manager') {
    resetAccountForm();
    $('account-message').textContent = '';
    refreshAccounts();
  }
};
$('account-cancel').onclick = resetAccountForm;
accountForm.onsubmit = async event => {
  event.preventDefault();
  const data = new FormData(accountForm);
  const payload = {
    username: data.get('username'),
    rooms: data.getAll('rooms'),
    enabled: accountFields.enabled.checked,
  };
  const password = data.get('password');
  if (password) payload.password = password;
  const submit = $('account-save');
  submit.disabled = true;
  try {
    const path = editingAccount ? '/api/accounts/' + encodeURIComponent(editingAccount) : '/api/accounts';
    await change(path, editingAccount ? 'PUT' : 'POST', payload);
    $('account-message').textContent = editingAccount ? 'Đã cập nhật tài khoản.' : 'Đã tạo tài khoản.';
    resetAccountForm();
    await refreshAccounts();
  } catch (error) {
    $('account-message').textContent = error.message;
  } finally {
    submit.disabled = false;
  }
};

$('building-filter').onchange = renderOverview;
$('room-filter').onchange = renderOverview;
$('assigned-room').onchange = () => showRoom($('assigned-room').value);
$('login').onsubmit = async event => {
  event.preventDefault();
  const form = event.target;
  const submit = form.querySelector('button');
  submit.disabled = true;
  try {
    await change('/api/login', 'POST', Object.fromEntries(new FormData(form)));
    $('login-error').textContent = '';
    form.reset();
    await refreshOverview();
  } catch (error) {
    $('login-error').textContent = error.message;
  } finally {
    submit.disabled = false;
  }
};

$('logout').onclick = async () => {
  try {
    await change('/api/logout', 'POST', {});
    showLogin();
  } catch (error) {
    $('account').textContent = error.message;
  }
};
refreshOverview();
setInterval(() => { if (account) refreshOverview(); }, 2000);
