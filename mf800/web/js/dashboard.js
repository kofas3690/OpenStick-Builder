"use strict";
const $ = id => document.getElementById(id);
const css = name => getComputedStyle(document.documentElement).getPropertyValue(name).trim();
const MISSING = "Not reported";
const KEEP = 90; // readings, one every 2 seconds = 3 minutes

const speed = v => v == null ? "–" : v >= 1024 ? `${(v / 1024).toFixed(1)} mb/s` : `${Math.round(v * 10) / 10} kb/s`;
const bytes = v => v == null ? MISSING : v >= 1e9 ? `${(v / 1e9).toFixed(2)} GB` : `${(v / 1e6).toFixed(1)} MB`;

// Router values are always added as text, never as HTML.
function facts(id, rows) {
  $(id).replaceChildren(...rows.map(([label, value]) => {
    const row = document.createElement("div"), dt = document.createElement("dt"), dd = document.createElement("dd");
    dt.textContent = label;
    dd.textContent = value ?? MISSING;
    row.append(dt, dd);
    return row;
  }));
}
function tableRow(cells) {
  const tr = document.createElement("tr");
  for (const c of cells) tr.insertCell().textContent = c;
  return tr;
}

const readings = Array.from({ length: KEEP }, () => ({ time: "", down: null, up: null }));
const crosshair = {
  id: "crosshair",
  afterDraw(c) {
    const p = c.tooltip?.getActiveElements()[0];
    if (!p) return;
    c.ctx.save();
    c.ctx.strokeStyle = css("--soft");
    c.ctx.beginPath();
    c.ctx.moveTo(p.element.x, c.chartArea.top);
    c.ctx.lineTo(p.element.x, c.chartArea.bottom);
    c.ctx.stroke();
    c.ctx.restore();
  },
};
const line = label => ({ label, data: [], borderWidth: 2, pointRadius: 0, pointHoverRadius: 4, tension: 0, spanGaps: false });
const chart = new Chart($("chart"), {
  type: "line",
  data: { labels: [], datasets: [line("Download"), line("Upload")] },
  plugins: [crosshair],
  options: {
    animation: false, maintainAspectRatio: false, interaction: { mode: "index", intersect: false },
    scales: {
      x: { grid: { display: false }, ticks: { maxTicksLimit: 6, maxRotation: 0 } },
      y: { beginAtZero: true, suggestedMax: 10, border: { display: false }, ticks: { maxTicksLimit: 5, callback: speed } },
    },
    plugins: { legend: { display: false }, tooltip: { callbacks: { label: i => ` ${speed(i.raw)} ${i.dataset.label.toLowerCase()}` } } },
  },
});
function paint() {
  const [d, u] = chart.data.datasets;
  d.borderColor = d.backgroundColor = css("--down");
  u.borderColor = u.backgroundColor = css("--up");
  for (const axis of Object.values(chart.options.scales)) axis.ticks.color = css("--soft");
  chart.options.scales.y.grid = { color: css("--line") };
}
function addReading(down, up) {
  readings.push({ time: new Date().toLocaleTimeString(), down, up });
  readings.shift();
  chart.data.labels = readings.map(r => r.time);
  chart.data.datasets[0].data = readings.map(r => r.down);
  chart.data.datasets[1].data = readings.map(r => r.up);
  chart.update();
  $("readings").replaceChildren(...readings.filter(r => r.time).reverse().map(r => tableRow([r.time, speed(r.down), speed(r.up)])));
}
matchMedia("(prefers-color-scheme: dark)").addEventListener("change", () => { paint(); chart.update(); });

async function get(name) {
  let r;
  try { r = await fetch(`/api/router/${name}`); }
  catch { throw new Error("Lost contact with the router. Check that you are on its Wi-Fi or USB connection."); }
  if (r.ok) return r.json();
  const e = await r.json().catch(() => ({}));
  throw new Error(e.error === "unreachable"
    ? "The router isn't answering. Retrying automatically."
    : `The router sent an unexpected reply (${e.detail ?? r.status}).`);
}

const jobs = {
  speed: { every: 2, show(d) {
    $("down").textContent = speed(d.download);
    $("up").textContent = speed(d.upload);
    addReading(d.download, d.upload);
  } },
  status: { every: 10, show(d) {
    $("state").textContent = d.online ? "Online" : d.mobileData ? "No mobile connection" : "Mobile data is off";
    $("state").className = `state ${d.online ? "on" : "off"}`;
    const s = d.signal;
    $("signal").textContent = s == null ? MISSING : `${s} dBm`;
    $("signal-word").textContent = s == null ? "" : s >= -85 ? "Strong" : s >= -95 ? "Good" : s >= -105 ? "Fair" : "Weak";
    $("marker").hidden = s == null;
    if (s != null) $("marker").style.left = `${Math.min(100, Math.max(0, (s + 120) / 60 * 100))}%`;
    jobs.mobile = d;
    showMobile();
  } },
  network: { every: 30, show(d) {
    jobs.apn = d.apn;
    showMobile();
    facts("usage", [["Download", bytes(d.usage.download)], ["Upload", bytes(d.usage.upload)], ["Total", bytes(d.usage.total)]]);
  } },
  info: { every: 30, show(d) {
    facts("router", [["Wi-Fi name", d.ssid], ["Uptime", d.uptime], ["Model", d.model], ["Software", d.software], ["Hardware", d.hardware], ["MAC address", d.mac]]);
  } },
  devices: { every: 15, show(list) {
    $("devices").replaceChildren(...(list.length
      ? list.map(d => tableRow([d.ip ?? MISSING, d.mac ?? MISSING, d.blocked == null ? MISSING : d.blocked ? "Blocked" : "Allowed"]))
      : [tableRow(["No devices connected", "", ""])]));
  } },
};
function showMobile() {
  const m = jobs.mobile ?? {}, a = jobs.apn ?? {};
  facts("mobile", [["Operator", m.operator], ["APN profile", a.name], ["APN", a.apn], ["SIM", m.sim], ["IP address", m.ip], ["DNS", m.dns?.join(", ") || null]]);
}

const failed = new Map();
function showProblem() {
  const text = [...new Set(failed.values())].join(" ");
  $("problem").textContent = text;
  $("problem").hidden = !text;
  document.body.classList.toggle("stale", failed.has("speed"));
  if (failed.has("speed")) { $("state").textContent = "Not connected"; $("state").className = "state off"; }
}

const NAMES = ["speed", "status", "network", "info", "devices"];
const due = Object.fromEntries(NAMES.map(n => [n, 0]));
// One request at a time, and none while the tab is hidden, to go easy on the router.
async function loop() {
  if (!document.hidden) for (const name of NAMES) {
    if (Date.now() < due[name] || (name !== "speed" && failed.has("speed"))) continue;
    due[name] = Date.now() + jobs[name].every * 1000 - 50;
    try {
      jobs[name].show(await get(name));
      if (name === "speed" && failed.has("speed")) for (const n of NAMES) if (n !== "speed") due[n] = 0;
      failed.delete(name);
    } catch (e) {
      failed.set(name, e.message);
      if (name === "speed") addReading(null, null);
    }
    showProblem();
  }
  setTimeout(loop, 250);
}
paint();
loop();
