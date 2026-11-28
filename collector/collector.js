"use strict";

const fs = require("node:fs");
const path = require("node:path");

const source = process.env.PM_SOURCE || "tb1";
if (!/^[a-z0-9][a-z0-9-]{0,32}$/.test(source)) throw new Error("採取元名の形式が不正です");
const base = "/host";
const destination = path.join("/out", source + ".ndjson");
const grain = 15_000;
const maxBytes = 1_000_000;
let previousCpu;

function read(file) {
  try { return fs.readFileSync(file, "utf8"); }
  catch (error) {
    if (error.code !== "ENOENT" && error.code !== "EACCES") console.warn(error.code, file);
    return "";
  }
}

function directories(folder) {
  try {
    return fs.readdirSync(folder, {withFileTypes: true}).filter(entry => entry.isDirectory());
  } catch { return []; }
}

function cpu() {
  const totals = read(base + "/stat").split("\n")[0].trim().split(/\s+/).slice(1, 9).map(Number);
  if (totals.length < 5 || !totals.every(Number.isFinite)) return null;
  const idle = totals[3] + totals[4];
  const total = totals.reduce((sum, value) => sum + value, 0);
  const previous = previousCpu;
  previousCpu = {idle, total};
  if (!previous || total <= previous.total) return null;
  return Math.max(0, Math.min(100, 100 * (1 - (idle - previous.idle) / (total - previous.total))));
}

function meminfo() {
  return Object.fromEntries([...read(base + "/meminfo").matchAll(/^(\w+):\s+(\d+)\s+kB/gm)]
    .map(match => [match[1], Number(match[2]) / 1024]));
}

function containerNames() {
  try {
    const snapshot = JSON.parse(read(path.join('/out', 'container-names.json')));
    const age = Date.now() - Date.parse(snapshot.timestamp);
    if (!Number.isFinite(age) || age < -5000 || age > 45000 ||
        !snapshot.names || typeof snapshot.names !== 'object') return {};
    return snapshot.names;
  } catch { return {}; }
}

function containers() {
  const names = containerNames();
  const groups = [
    [base + "/cgroup/system.slice", /^docker-([0-9a-f]{64})\.scope$/],
    [base + "/cgroup/docker", /^([0-9a-f]{64})$/],
  ];
  const found = new Map();
  for (const [folder, pattern] of groups) {
    for (const entry of directories(folder)) {
      const id = entry.name.match(pattern)?.[1];
      if (!id || found.has(id)) continue;
      const current = read(path.join(folder, entry.name, "memory.current")).trim();
      if (!/^\d+$/.test(current)) continue;
      const name = typeof names[id] === 'string' ? names[id] : null;
      found.set(id, {id, name, memory_mib: Number(current) / 1048576});
    }
  }
  return [...found.values()];
}

function sample() {
  const memory = meminfo();
  const swap = memory.SwapTotal == null || memory.SwapFree == null ? null : memory.SwapTotal - memory.SwapFree;
  const load = read(base + "/loadavg").trim().split(/\s+/).slice(0, 3);
  const record = {
    timestamp: new Date().toISOString(), host: source, cpu_percent: cpu(),
    mem_total_mib: memory.MemTotal ?? null, mem_available_mib: memory.MemAvailable ?? null, swap_used_mib: swap,
    load_average: load.length === 3 ? load.map(Number) : null, containers: containers()
  };
  try {
    if (fs.existsSync(destination) && fs.statSync(destination).size >= maxBytes) {
      fs.renameSync(destination, destination + ".previous");
    }
    fs.appendFileSync(destination, JSON.stringify(record) + "\n", {encoding: "utf8", mode: 0o640});
  } catch (error) {
    console.error("監視データの書き込みエラー", error.code);
  }
}

sample();
const interval = setInterval(sample, grain);
process.on("SIGTERM", () => clearInterval(interval));
