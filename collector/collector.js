"use strict";

const fs = require("node:fs");
const path = require("node:path");

const source = process.env.PM_SOURCE || "tb1";
if (!/^[a-z0-9][a-z0-9-]{0,32}$/.test(source)) throw new Error("採取元名の形式が不正です");
const base = "/host";
const destination = path.join("/out", source + ".ndjson");
const normalGrain = 5_000;
const runGrain = 1_000;
const activityFile = path.join("/out", ".run-active");
let lastSample = 0;
let lastCleanup = 0;
const retentionMs = 24 * 60 * 60 * 1000;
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


function pruneFiles(now) {
  for (const file of [destination, destination + ".previous"]) {
    try {
      const text = fs.readFileSync(file, "utf8");
      const lines = text.split("\n");
      let removed = false;
      const keep = lines.filter(line => {
        if (!line) return true;
        try {
          const stamp = Date.parse(JSON.parse(line).timestamp);
          if (Number.isFinite(stamp) && stamp < now - retentionMs) {
            removed = true;
            return false;
          }
        } catch { /* 読み取れない行は保持する。 */ }
        return true;
      });
      if (removed) {
        const temporary = file + ".retention-tmp";
        fs.writeFileSync(temporary, keep.join("\n"), {encoding: "utf8", mode: 0o640});
        fs.renameSync(temporary, file);
      }
    } catch (error) {
      if (error.code !== "ENOENT") console.error("監視ファイルを整理できません", error.code);
    }
  }
}

function tick() {
  const now = Date.now();
  if (now - lastCleanup >= 60_000) {
    pruneFiles(now);
    lastCleanup = now;
  }
  let active = false;
  try {
    const age = now - fs.statSync(activityFile).mtimeMs;
    active = age >= -5000 && age < 4000;
  } catch (error) {
    if (error.code !== "ENOENT") console.warn("負荷試験状態を確認できません", error.code);
  }
  const grain = active ? runGrain : normalGrain;
  if (now - lastSample >= grain - 50) {
    sample();
    lastSample = now;
  }
}

tick();
const interval = setInterval(tick, 1000);
process.on("SIGTERM", () => clearInterval(interval));
