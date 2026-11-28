"use strict";

const $ = id => document.getElementById(id);
const names = {
  http: "HTTP", browser: "ブラウザー", mixed: "HTTP＋ブラウザー",
  burst: "一斉バースト", steady: "継続負荷", ramp: "段階的に増加",
  running: "実行中", stopping: "停止処理中", completed: "完了",
  stopped: "停止", failed: "実行エラー", interrupted: "中断"
};
const viewNames = {test: "テスト実行", history: "履歴・比較", monitor: "サーバー監視"};
const jst = new Intl.DateTimeFormat("ja-JP", {dateStyle: "short", timeStyle: "medium", timeZone: "Asia/Tokyo"});
const shortTime = new Intl.DateTimeFormat("ja-JP", {timeStyle: "short", timeZone: "Asia/Tokyo"});
const formatter = new Intl.NumberFormat("ja-JP", {maximumFractionDigits: 1});
const state = {targets: [], localSpecs: null, history: [], selected: new Set(), run: null, detail: null, view: "test", environment: "linux", busy: false,
  historySort: {key: "created", direction: "desc"}, monitorPoints: [], monitorTimestamp: null, monitorExpired: false, monitorLatest: null,
  monitorDetail: null, monitorStart: null, monitorEnd: null, monitorChartFetched: 0, monitorCursor: null,
  containerSort: {key: "name", direction: "asc"}};

function element(tag, value, className) {
  const node = document.createElement(tag);
  if (value !== undefined) node.textContent = value;
  if (className) node.className = className;
  return node;
}

function number(value) { return value == null ? "—" : formatter.format(value); }
function time(value) { return value ? jst.format(new Date(value)) : "—"; }
function rate(ok, count) { return count ? number(ok * 100 / count) + "%" : "—"; }
function scenarioName(run, id) { return run.config.scenarios.find(scenario => scenario.id === id)?.name || id; }

function notice(message, error = false) {
  $("notice").hidden = !message;
  $("notice").classList.toggle("error", error);
  $("notice").textContent = message || "";
}

async function api(path, body) {
  const options = body === undefined ? {} : {
    method: "POST", headers: {"Content-Type": "application/json", "X-PerformanceManager": "local"},
    body: JSON.stringify(body)
  };
  const response = await fetch("api/" + path, options);
  if (response.status === 401) {
    window.location.replace("login");
    throw new Error("管理画面にログインしてください。");
  }
  const data = await response.json();
  if (!response.ok) throw new Error(data.error || "データを取得できませんでした。");
  return data;
}

function table(container, labels, rows, empty, sorting = null) {
  const wrapper = element("table");
  const head = wrapper.createTHead().insertRow();
  for (const [index, label] of labels.entries()) {
    const cell = element("th");
    cell.scope = "col";
    const key = sorting?.keys[index];
    if (key) {
      const active = sorting.current.key === key;
      if (active) cell.setAttribute("aria-sort", sorting.current.direction === "asc" ? "ascending" : "descending");
      const button = element("button", label, "sort-button");
      button.type = "button";
      button.dataset.sortKey = key;
      button.setAttribute("aria-label", label + "で並べ替え" + (active ? (sorting.current.direction === "asc" ? "（現在は昇順）" : "（現在は降順）") : ""));
      button.append(element("span", active ? (sorting.current.direction === "asc" ? " ▲" : " ▼") : " ⇅", "sort-indicator"));
      button.addEventListener("click", () => sorting.select(key));
      cell.append(button);
    } else cell.textContent = label;
    head.append(cell);
  }
  const body = wrapper.createTBody();
  if (!rows.length) {
    const cell = body.insertRow().insertCell();
    cell.textContent = empty;
    cell.colSpan = labels.length;
    cell.className = "empty";
  }
  for (const row of rows) {
    const line = body.insertRow();
    for (const value of row) {
      const cell = line.insertCell();
      if (value instanceof Node) cell.append(value);
      else cell.textContent = value;
    }
  }
  container.replaceChildren(wrapper);
}

function updateEnvironmentTitle() {
  if (state.view === "history") {
    $("environment-title").textContent = "対象：すべての接続先の履歴";
    return;
  }
  if (state.environment !== "linux") {
    $("environment-title").textContent = "接続先：さくら VPS（未設定）　｜　スペック：未設定";
    return;
  }
  const specs = state.localSpecs;
  if (!specs) {
    $("environment-title").textContent = "接続先：開発用 Linux　｜　スペック：取得中";
    return;
  }
  const gib = value => Number.isFinite(value) ? number(value / 1024) + " GiB" : "未取得";
  const cpu = specs.cpu_model || "未取得";
  const cores = Number.isInteger(specs.logical_cpus) ? specs.logical_cpus + "論理CPU" : "論理CPU数未取得";
  $("environment-title").textContent = "接続先：開発用 Linux　｜　CPU：" + cpu + "（" + cores + "）　｜　メモリ：" + gib(specs.memory_mib) + "　｜　Swap：" + gib(specs.swap_mib);
}

function setView(view) {
  state.view = view;
  const allHistory = view === "history";
  const available = allHistory || state.environment === "linux";
  $("environment-select").disabled = allHistory;
  $("environment-select").value = allHistory ? "all" : state.environment;
  updateEnvironmentTitle();
  $("environment-hint").textContent = allHistory ? "履歴・比較は全接続先が対象です" :
    available ? "tb1 · ローカル管理" : "未設定 · 接続していません";
  $("environment-unavailable").hidden = available;
  $("linux-run-warning").hidden = available || !["running", "stopping"].includes(state.run?.status);
  const unavailableMessages = {
    test: "接続先を設定すると、テストを実行できるようになります。",
    history: "接続先を設定すると、実行履歴を確認できるようになります。",
    monitor: "接続先を設定すると、監視情報を確認できるようになります。"
  };
  $("unavailable-message").textContent = unavailableMessages[view];
  for (const [key, label] of Object.entries(viewNames)) {
    $("view-" + key).hidden = !available || key !== view;
    const button = document.querySelector("[data-view=" + key + "]");
    if (key === view) {
      button.setAttribute("aria-current", "page");
      $("view-title").textContent = label;
    } else button.removeAttribute("aria-current");
  }
  notice("");
  if (available && view === "history") refreshHistory().catch(showError);
  if (available && view === "monitor") refreshMonitor().catch(showError);
}

function showError(error) { notice(error.message || "接続を確認してください。", true); }
function selectedTarget() { return state.targets.find(target => target.id === $("target").value); }

function renderSettings() {
  const target = selectedTarget();
  if (!target) return;
  const previous = [...$("scenarios").querySelectorAll("input:checked")].map(input => input.value);
  const tiles = target.scenarios.map((scenario, index) => {
    const engine = $("engine").value;
    const label = element("label", undefined, "choice");
    const box = element("input");
    box.type = "checkbox";
    box.name = "scenario";
    box.value = scenario.id;
    const supported = !((engine !== "browser" && !scenario.http) || (engine !== "http" && !scenario.browser));
    box.dataset.supported = String(supported);
    box.checked = supported && (previous.length ? previous.includes(scenario.id) : index === 0);
    const description = element("span", undefined, "choice-content");
    const reason = element("small", "", "choice-reason");
    reason.id = "scenario-reason-" + index;
    box.setAttribute("aria-describedby", reason.id);
    description.append(element("span", scenario.name), reason);
    label.append(box, description);
    return label;
  });
  $("scenarios").replaceChildren(...tiles);
  const cap = Math.min(target.max_workers, $("engine").value === "browser" ? 2 : 100);
  $("workers").max = cap;
  if (+$("workers").value > cap) $("workers").value = cap;
  const rampOption = $("mode").querySelector('option[value="ramp"]');
  rampOption.disabled = cap < 2;
  if (cap < 2 && $("mode").value === "ramp") {
    $("mode").value = "steady";
    notice("この条件では並列数が1までのため、段階的に増加できません。継続負荷に切り替えました。", true);
  }
  if ($("mode").value === "ramp" && +$("workers").value < 2) $("workers").value = 2;
  $("mode-help").textContent = cap < 2 ?
    "この条件では並列数の上限が1のため、段階的に増加できません。" :
    "一斉に1回、一定時間繰り返す、または並列枠を段階的に増やす方法です。";
  updateEstimate();
}

function updateScenarioAvailability() {
  const mode = $("mode").value;
  const mixed = $("engine").value === "mixed";
  const workers = $("workers").valueAsNumber;
  const validWorkers = Number.isInteger(workers) && workers >= 1 && workers <= Number($("workers").max);
  const limit = mode === "burst" ? (mixed ? 1 : validWorkers ? Math.min(workers, 6) : 0) : 6;
  const boxes = [...$("scenarios").querySelectorAll("input")];
  const count = boxes.filter(box => box.checked).length;
  let explanation = mode === "burst" && mixed ?
    "HTTP＋ブラウザーの一斉バーストでは、シナリオを1件選べます。" :
    mode === "burst" ? (validWorkers ? "一斉バーストでは、並列数に合わせて最大" + Math.min(limit, boxes.filter(box => box.dataset.supported === "true").length) + "種類を選べます。" : "並列数を正しく入力すると、選べる件数が決まります。") :
    "シナリオを複数選べます（最大" + Math.min(6, boxes.filter(box => box.dataset.supported === "true").length) + "種類）。";
  if (count > limit && limit > 0) explanation += " 選択済みの項目を解除して、上限以下にしてください。";
  else if (limit > 0 && count >= limit) explanation += " 別の項目を選ぶには、選択中の項目を解除してください。";
  $("scenario-limit").textContent = explanation;
  for (const box of boxes) {
    const supported = box.dataset.supported === "true";
    const atLimit = !box.checked && count >= limit;
    box.disabled = !supported || atLimit;
    const reason = box.closest("label").querySelector(".choice-reason");
    reason.textContent = !supported ? "この計測方式には未対応" : atLimit ?
      (limit === 0 ? "並列数を入力してください" : "選択上限に達しています") : "";
  }
}

function updateEstimate() {
  updateScenarioAvailability();
  const mode = $("mode").value;
  const burst = mode === "burst";
  $("workers").min = mode === "ramp" ? 2 : 1;
  $("workers-help").textContent = mode === "ramp" ?
    "1枠から始め、ここで指定した並列数まで増やします。段階的増加は2枠以上で指定します。" :
    "同時に動かす処理の枠数です。利用者数そのものを保証する値ではありません。";
  $("seconds").disabled = burst;
  $("seconds-help").textContent = burst ?
    "一斉バーストでは実行時間を指定しません。表示中の数値は使われません。" :
    "この時間を目安に処理を繰り返します。開始済みの処理が終了するまで待つ場合があります。";
  const engine = $("engine").value;
  const engineHelp = {
    http: "リクエストの開始から応答を最後まで受け取るまでを測ります。通信時間も含み、画面の表示時間は含みません。",
    browser: "画面の操作から結果の表示条件を確認し、次の描画機会を経るまでを測ります。操作前のページ読み込みは含みません。",
    mixed: "HTTPとブラウザーの両方を別々に実行して測ります。異なる実行のため、差をそのまま表示処理の時間とは扱えません。"
  };
  $("engine-help").textContent = engineHelp[engine];
  const target = selectedTarget();
  const chosen = [...$("scenarios").querySelectorAll("input:checked")].map(input =>
    target?.scenarios.find(scenario => scenario.id === input.value)?.name).filter(Boolean);
  const workers = $("workers").valueAsNumber;
  const seconds = $("seconds").valueAsNumber;
  const validWorkers = Number.isInteger(workers) && workers >= Number($("workers").min) && workers <= Number($("workers").max);
  const validSeconds = burst || (Number.isInteger(seconds) && seconds >= 3 && seconds <= 60);
  const lines = [];
  if (target) lines.push("対象：" + target.name + "（" + target.release + "）");
  lines.push("シナリオ：" + (chosen.length ? chosen.join("、") : "選択してください"));
  const engineDescription = {
    http: "HTTP応答の完了までを計測します。画面の表示時間は含みません。",
    browser: "ブラウザーで操作し、結果の表示を確認するまでを計測します。",
    mixed: "HTTP応答と、ブラウザーで結果の表示を確認するまでを別々に計測します。"
  };
  lines.push("計測：" + engineDescription[engine]);
  if (!validWorkers || !validSeconds) {
    lines.push("並列数と実行時間を指定された範囲で入力してください。");
  } else {
    const slots = engine === "mixed" ? "HTTP " + workers + "枠とブラウザー1枠" : workers + "並列枠";
    if (burst) lines.push("実行：" + slots + "で各1回実行します。開始時刻は完全には同時になりません。");
    if (mode === "steady") lines.push("実行：" + slots + "で、" + seconds + "秒間、処理を繰り返します。");
    if (mode === "ramp") {
      const interval = number(seconds * .6 / workers);
      const steps = Array.from({length: workers}, (_, index) => String(index + 1)).join(" → ");
      const kind = engine === "mixed" ? "HTTP" : engine === "browser" ? "ブラウザー" : "HTTP";
      lines.push("実行：" + kind + "は1枠から開始し、約" + interval + "秒ごとに " + steps + " 枠へ増やします。" + seconds + "秒間、処理を繰り返します。");
      if (engine === "mixed") lines.push("ブラウザーは1枠で実行し、段階的には増えません。");
    }
    if (burst && (chosen.length > workers || (engine === "mixed" && chosen.length > 1))) {
      lines.push("選択を確認：一斉バーストではシナリオ数を並列数以下にしてください。HTTP＋ブラウザーでは1件のみ選べます。");
    }
  }
  lines.push("上限：" + (engine === "mixed" ? "HTTP 10,000件、ブラウザー 120件" : engine === "http" ? "HTTP 10,000件" : "ブラウザー 120件") + "。途中で上限に達すると、その方式の実行を終了します。");
  if (!burst) lines.push("設定時間を過ぎても、開始済みの処理の完了を待つ場合があります。");
  $("execution-preview").replaceChildren(...lines.map(line => element("p", line)));
}

function renderSummary(container, run, compact = false) {
  const rows = run.summary.map(item => {
    const common = [names[item.engine], scenarioName(run, item.scenario), number(item.count),
      rate(item.ok, item.count), number(item.p95)];
    return compact ? common : [names[item.engine], scenarioName(run, item.scenario),
      number(item.count), rate(item.ok, item.count), number(item.failed + item.timeouts),
      number(item.p50), number(item.p95), number(item.p99), number(item.max), number(item.first_p50)];
  });
  const labels = compact ? ["方式", "シナリオ", "件数", "成功率", "p95 ms"] :
    ["方式", "シナリオ", "件数", "成功率", "失敗等", "p50 ms", "p95 ms", "p99 ms", "最大 ms", "初回表示 p50 ms"];
  table(container, labels, rows, "計測データがありません。");
}

function live(run) {
  const active = ["running", "stopping"].includes(run.status);
  state.run = run;
  $("linux-run-warning").hidden = state.environment === "linux" || !active;
  $("run-state").textContent = names[run.status];
  $("run-state").className = "badge " + run.status;
  $("run-subtitle").textContent = run.config.target_name;
  $("run-period").hidden = false;
  $("run-period").textContent = "開始：" + time(run.created) + "　終了：" + (run.ended ? time(run.ended) : "実行中");
  $("run-duration").hidden = false;
  const elapsed = run.ended ? (Date.parse(run.ended) - Date.parse(run.created)) / 1000 : null;
  $("run-duration-value").textContent = elapsed !== null && Number.isFinite(elapsed) && elapsed >= 0 ?
    elapsed.toLocaleString("ja-JP", {minimumFractionDigits: 2, maximumFractionDigits: 2}) + " 秒" :
    active ? "計測中" : "取得できません";
  const successes = run.summary.reduce((sum, row) => sum + row.ok, 0);
  $("stat-count").textContent = number(run.count);
  $("stat-ok").textContent = number(successes);
  $("stat-errors").textContent = number(run.count - successes);
  $("run-reason").hidden = !run.reason;
  $("run-reason").textContent = run.reason || "";
  $("stop").hidden = !active;
  $("stop").disabled = run.status === "stopping";
  $("to-history").hidden = active;
  $("start").disabled = active || state.busy || !state.targets.length;
  renderSummary($("live-summary"), run, true);
}

async function refreshHistory() {
  state.history = await api("runs");
  renderHistory();
}

function renderHistory() {
  const query = $("history-search").value.trim().toLocaleLowerCase("ja-JP");
  const status = $("history-status").value;
  const visible = state.history.filter(run => {
    const text = (run.config.target_name + " " + run.config.release).toLocaleLowerCase("ja-JP");
    return (!query || text.includes(query)) && (!status || run.status === status);
  });
  const {key, direction} = state.historySort;
  const value = run => ({
    created: () => Date.parse(run.created), target: () => run.config.target_name || "",
    release: () => run.config.release || "", engine: () => names[run.config.engine] || run.config.engine || "",
    mode: () => names[run.config.mode] || run.config.mode || "", status: () => names[run.status] || run.status || "",
    count: () => Number(run.count) || 0
  })[key]();
  const compareValues = (a, b) => typeof a === "number" && typeof b === "number" ? a - b :
    String(a).localeCompare(String(b), "ja", {numeric: true});
  visible.sort((a, b) => (direction === "asc" ? 1 : -1) * compareValues(value(a), value(b)) ||
    Date.parse(b.created) - Date.parse(a.created) || String(a.id).localeCompare(String(b.id)));
  const rows = visible.map(run => {
    const choice = element("input");
    choice.type = "checkbox";
    choice.checked = state.selected.has(run.id);
    choice.disabled = !choice.checked && state.selected.size >= 2;
    choice.setAttribute("aria-label", time(run.created) + " の実行を比較に選ぶ");
    choice.addEventListener("change", () => {
      if (choice.checked) state.selected.add(run.id);
      else state.selected.delete(run.id);
      renderHistory();
    });
    const details = element("button", time(run.created), "table-link");
    details.type = "button";
    details.addEventListener("click", () => openDetails(run.id).catch(showError));
    return [choice, details, run.config.target_name, run.config.release, names[run.config.engine],
      names[run.config.mode], names[run.status], number(run.count)];
  });
  table($("history-table"), ["比較", "開始（JST）", "対象", "リリース", "方式", "負荷モード", "状態", "件数"],
    rows, "表示できる履歴がありません。", {
      keys: [null, "created", "target", "release", "engine", "mode", "status", "count"],
      current: state.historySort,
      select: key => {
        const previous = state.historySort;
        state.historySort = {key, direction: previous.key === key && previous.direction === "asc" ? "desc" : "asc"};
        $("history-sort").value = "custom";
        renderHistory();
        $("history-table").querySelector('[data-sort-key="' + key + '"]')?.focus();
      }
    });
  $("compare").disabled = state.selected.size !== 2;
}

async function openDetails(id) {
  const run = await api("runs/" + id);
  state.detail = run;
  $("detail-card").hidden = false;
  $("detail-caption").textContent = time(run.created) + " · " + run.config.target_name + " · " +
    run.config.release + " · " + names[run.status];
  $("download-csv").href = "api/runs/" + id + "/csv";
  $("download-json").href = "api/runs/" + id;
  $("download-json").download = "run-" + id + ".json";
  $("run-note").value = run.note || "";
  renderSummary($("detail-summary"), run);
  $("detail-monitor").textContent = "同時刻の監視データを確認中";
  const monitor = await api("monitor");
  if (state.detail?.id !== id) return;
  const range = monitor.records.filter(event => event.source === "tb1" &&
    Date.parse(event.timestamp) >= Date.parse(run.created) && Date.parse(event.timestamp) <= Date.parse(run.ended || new Date()));
  const cpu = range.map(event => event.cpu_percent).filter(value => Number.isFinite(value));
  const cpuLabel = cpu.length ? " · 最大CPU " + number(Math.max(...cpu)) + "%" : "";
  $("detail-monitor").textContent = range.length ?
    "同時刻のtb1監視データ " + range.length + "件" + cpuLabel :
    "テスト期間内のtb1監視データは、この画面の取得範囲にありません。";
}

function comparisonSignature({config}) {
  return JSON.stringify([config.target, config.origin, config.engine, config.mode, config.workers,
    config.seconds, config.scenarios]);
}

async function compare() {
  const [first, second] = await Promise.all([...state.selected].map(id => api("runs/" + id)));
  if (!first || !second) return;
  $("comparison-card").hidden = false;
  const metrics = new Map();
  for (const [index, run] of [first, second].entries()) {
    for (const row of run.summary) {
      const key = row.engine + "/" + row.scenario;
      if (!metrics.has(key)) metrics.set(key, {title: names[row.engine] + " / " + scenarioName(run, row.scenario)});
      metrics.get(key)[index] = row;
    }
  }
  const title = run => time(run.created) + " " + run.config.release;
  const display = metric => metric ? number(metric.p95) + " / " + rate(metric.ok, metric.count) +
    " / " + number(metric.count) + "件" : "—";
  const settings = run => [run.config.target_name, names[run.config.engine], names[run.config.mode],
    run.config.workers + "並列", run.config.seconds + "秒",
    run.config.scenarios.map(scenario => scenario.name).join("・")].join(" · ");
  $("comparison-caption").textContent = comparisonSignature(first) === comparisonSignature(second) ?
    "同じ実行設定です。数値は p95（ms） / 成功率 / 件数です。" :
    "実行設定が異なります。条件を確認してから結果を比較してください。数値は p95（ms） / 成功率 / 件数です。";
  table($("comparison-table"), ["条件・計測", title(first), title(second)],
    [["実行条件", settings(first), settings(second)],
      ...[...metrics.values()].map(metric => [metric.title, display(metric[0]), display(metric[1])])], "");
  $("comparison-card").scrollIntoView({block: "nearest"});
}

function graph(points, selected) {
  const canvas = $("cpu-chart");
  const displayWidth = canvas.clientWidth;
  if (!displayWidth) return;
  const ratio = window.devicePixelRatio || 1;
  const height = 160;
  canvas.width = Math.round(displayWidth * ratio);
  canvas.height = height * ratio;
  canvas.style.height = height + "px";
  const context = canvas.getContext("2d");
  context.scale(ratio, ratio);
  const left = 48, right = displayWidth - 12, top = 16, bottom = height - 30;
  context.font = "13px sans-serif";
  context.fillStyle = "#546576";
  for (const percentage of [0, 25, 50, 75, 100]) {
    const y = bottom - (bottom - top) * percentage / 100;
    context.strokeStyle = "#dce4ea";
    context.beginPath();
    context.moveTo(left, y);
    context.lineTo(right, y);
    context.stroke();
    context.fillText(percentage + "%", 4, y + 4);
  }
  const start = state.monitorStart, end = state.monitorEnd;
  if (!Number.isFinite(start) || !Number.isFinite(end)) return;
  const xFor = stamp => start === end ? right : left + (right - left) * (stamp - start) / (end - start);
  const yFor = value => bottom - (bottom - top) * value / 100;
  context.strokeStyle = "#00685c";
  context.lineWidth = 2;
  context.beginPath();
  let previous = null;
  for (const point of points) {
    const stamp = Date.parse(point.timestamp);
    const x = xFor(stamp), y = yFor(point.cpu_percent);
    if (previous == null || stamp - previous > 45000) context.moveTo(x, y);
    else context.lineTo(x, y);
    previous = stamp;
  }
  context.stroke();
  if (selected) {
    const x = xFor(Date.parse(selected.timestamp)), y = yFor(selected.cpu_percent);
    context.setLineDash([3, 3]);
    context.strokeStyle = "#355d56";
    context.lineWidth = 1;
    context.beginPath(); context.moveTo(x, top); context.lineTo(x, bottom); context.stroke();
    context.setLineDash([]);
    context.fillStyle = "#00685c";
    context.beginPath(); context.arc(x, y, 4, 0, 2 * Math.PI); context.fill();
    context.strokeStyle = "#ffffff"; context.lineWidth = 1.5; context.stroke();
  }
  context.fillStyle = "#546576";
  context.fillText(jst.format(start), left, height - 7);
  context.textAlign = "right";
  context.fillText(jst.format(end), right, height - 7);
}

function renderMonitorSelection() {
  const points = state.monitorPoints;
  const selectedPoint = points.find(point => point.timestamp === state.monitorTimestamp);
  if (state.monitorTimestamp && !selectedPoint) {
    state.monitorTimestamp = null;
    state.monitorExpired = true;
  }
  const latest = state.monitorTimestamp === null;
  const selected = latest ? state.monitorLatest :
    (state.monitorDetail?.timestamp === state.monitorTimestamp ? state.monitorDetail : selectedPoint);
  $("monitor-latest").disabled = latest;
  $("chart-caption").textContent = points.length ?
    (state.monitorExpired ? "選択時刻が表示範囲外になったため最新に戻しました。 " : "") +
      (latest ? "最新のCPU採取点" : "選択中") + "：" + time(selected.timestamp) + " · CPU " + number(selected.cpu_percent) + "%" :
    "CPUの採取データがありません。メモリは最新の値を表示します。";
  $("container-caption").textContent = selected ?
    "tb1 · " + (latest ? "最新" : "選択中") + " · " + time(selected.timestamp) :
    "CPUと対応する採取データがありません。";
  $("selected-host-cpu").textContent = Number.isFinite(selected?.cpu_percent) ? number(selected.cpu_percent) + "%" : "未取得";
  const total = selected?.mem_total_mib;
  const available = selected?.mem_available_mib;
  const hasMemory = Number.isFinite(total) && Number.isFinite(available) && total >= available;
  $("selected-host-memory").textContent = hasMemory ? number(total - available) + " / " + number(total) + " MiB" : "未取得";
  $("selected-host-hint").textContent = hasMemory ? "メモリ使用量は総容量から利用可能量を引いた目安です。" :
    Number.isFinite(available) ? "この時刻は総容量が未記録のため使用量を算出できません。利用可能：" + number(available) + " MiB" :
    "この時刻のメモリ使用量は取得できません。";
  const focusedSort = $("container-table").contains(document.activeElement) ? document.activeElement.dataset.sortKey : null;
  const {key, direction} = state.containerSort;
  const containers = [...(selected?.containers || [])];
  containers.sort((a, b) => {
    const first = key === "name" ? a.name : key === "id" ? a.id : a.memory_mib;
    const second = key === "name" ? b.name : key === "id" ? b.id : b.memory_mib;
    const missingA = first == null || first === "" || (key === "memory" && !Number.isFinite(first));
    const missingB = second == null || second === "" || (key === "memory" && !Number.isFinite(second));
    if (missingA !== missingB) return missingA ? 1 : -1;
    const order = missingA ? 0 : key === "memory" ? first - second :
      String(first).localeCompare(String(second), "ja", {numeric: true});
    return (direction === "asc" ? 1 : -1) * order || String(a.id).localeCompare(String(b.id));
  });
  table($("container-table"), ["コンテナ名", "コンテナID", "メモリ"], containers.map(item =>
    [item.name || "名前未取得", item.id.slice(0, 12), number(item.memory_mib) + " MiB"]), "取得できる項目がありません。", {
      keys: ["name", "id", "memory"], current: state.containerSort,
      select: key => {
        const previous = state.containerSort;
        state.containerSort = {key, direction: previous.key === key && previous.direction === "asc" ? "desc" : "asc"};
        renderMonitorSelection();
      }
    });
  if (focusedSort) $("container-table").querySelector('[data-sort-key="' + focusedSort + '"]')?.focus({preventScroll: true});
  graph(points, latest ? points.at(-1) : selectedPoint);
}

async function refreshMonitor() {
  const data = await api("monitor?latest=1");
  table($("collector-status"), ["採取元", "状態", "最新（JST）", "CPU", "利用可能メモリ", "Swap使用"],
    data.sources.map(item => [item.source, item.stale ? "欠測" : "取得中", time(item.timestamp),
      item.cpu_percent == null ? "—" : number(item.cpu_percent) + "%",
      item.mem_available_mib == null ? "—" : number(item.mem_available_mib) + " MiB",
      item.swap_used_mib == null ? "—" : number(item.swap_used_mib) + " MiB"]),
    "監視データがありません。");
  state.monitorLatest = data.sources.find(item => item.source === "tb1") || null;
  if (!state.monitorEnd || Date.now() - state.monitorChartFetched >= 1000) {
    const chart = await api("monitor/chart" + (state.monitorCursor ? "?after=" + encodeURIComponent(state.monitorCursor) : ""));
    state.monitorStart = Date.parse(chart.start);
    state.monitorEnd = Date.parse(chart.end);
    if (chart.records.length) state.monitorCursor = chart.records.at(-1).timestamp;
    state.monitorPoints = [...state.monitorPoints, ...chart.records.filter(record =>
      Number.isFinite(record.cpu_percent) && Number.isFinite(Date.parse(record.timestamp)))].filter(point =>
      Date.parse(point.timestamp) >= state.monitorStart);
    state.monitorChartFetched = Date.now();
  }
  renderMonitorSelection();
}

async function selectMonitorPoint(index) {
  const point = state.monitorPoints[index];
  if (!point) return;
  state.monitorTimestamp = point.timestamp;
  state.monitorDetail = null;
  state.monitorExpired = false;
  renderMonitorSelection();
  try {
    const detail = await api("monitor/point?timestamp=" + encodeURIComponent(point.timestamp));
    if (state.monitorTimestamp === point.timestamp) {
      state.monitorDetail = detail;
      renderMonitorSelection();
    }
  } catch (error) { showError(error); }
}

$("cpu-chart").addEventListener("click", event => {
  const points = state.monitorPoints;
  if (!points.length) return;
  const rect = event.currentTarget.getBoundingClientRect();
  const left = 48, right = rect.width - 12;
  const fraction = Math.max(0, Math.min(1, (event.clientX - rect.left - left) / (right - left)));
  const start = state.monitorStart, end = state.monitorEnd;
  const desired = start + fraction * (end - start);
  let closest = 0;
  for (let i = 1; i < points.length; i++) {
    if (Math.abs(Date.parse(points[i].timestamp) - desired) < Math.abs(Date.parse(points[closest].timestamp) - desired)) closest = i;
  }
  selectMonitorPoint(closest);
});

$("cpu-chart").addEventListener("keydown", event => {
  if (!["ArrowLeft", "ArrowRight"].includes(event.key) || !state.monitorPoints.length) return;
  event.preventDefault();
  const current = state.monitorTimestamp ? state.monitorPoints.findIndex(point => point.timestamp === state.monitorTimestamp) : state.monitorPoints.length - 1;
  selectMonitorPoint(Math.max(0, Math.min(state.monitorPoints.length - 1, current + (event.key === "ArrowLeft" ? -1 : 1))));
});

$("monitor-latest").addEventListener("click", () => {
  state.monitorTimestamp = null;
  state.monitorDetail = null;
  state.monitorExpired = false;
  renderMonitorSelection();
});

async function poll() {
  const connection = $("connection");
  try {
    const runs = await api("runs");
    const selected = runs.find(run => ["running", "stopping"].includes(run.status)) || runs[0];
    if (selected) live(await api("runs/" + selected.id));
    else $("start").disabled = state.busy || !state.targets.length;
    connection.lastChild.textContent = "管理サーバーに接続中";
    connection.classList.remove("offline");
    if (state.environment === "linux" && state.view === "monitor") await refreshMonitor();
  } catch (error) {
    connection.lastChild.textContent = "接続を確認してください";
    connection.classList.add("offline");
  } finally {
    window.setTimeout(poll, 1000);
  }
}

$("environment-select").addEventListener("change", event => {
  state.environment = event.target.value;
  state.selected.clear();
  state.detail = null;
  $("detail-card").hidden = true;
  $("comparison-card").hidden = true;
  setView(state.view);
});

document.querySelectorAll("[data-view]").forEach(button => button.addEventListener("click", () => setView(button.dataset.view)));
$("target").addEventListener("change", () => {$("scenarios").replaceChildren(); renderSettings();});
$("engine").addEventListener("change", renderSettings);
$("mode").addEventListener("change", () => {
  if ($("mode").value === "ramp" && +$("workers").value < 3) {
    $("workers").value = Math.min(3, Number($("workers").max));
  }
  updateEstimate();
});
$("scenarios").addEventListener("change", updateEstimate);
$("workers").addEventListener("input", updateEstimate);
$("seconds").addEventListener("input", updateEstimate);
$("history-search").addEventListener("input", renderHistory);
$("history-status").addEventListener("change", renderHistory);
$("history-sort").addEventListener("change", event => {
  const choices = {recent: {key: "created", direction: "desc"}, old: {key: "created", direction: "asc"},
    count: {key: "count", direction: "desc"}};
  if (choices[event.target.value]) state.historySort = choices[event.target.value];
  renderHistory();
});
$("compare").addEventListener("click", () => compare().catch(showError));
$("logout").addEventListener("click", async () => {
  try {
    await api("logout", {});
    window.location.replace("login");
  } catch (error) { showError(error); }
});

$("test-form").addEventListener("submit", async event => {
  event.preventDefault();
  if (state.environment !== "linux") return;
  const scenarioCount = $("scenarios").querySelectorAll("input:checked").length;
  if (!scenarioCount || scenarioCount > 6 || ($("mode").value === "burst" &&
      (scenarioCount > $("workers").valueAsNumber || ($("engine").value === "mixed" && scenarioCount > 1)))) {
    notice("シナリオの選択数を確認してください。", true);
    return;
  }
  notice("");
  state.busy = true;
  $("start").disabled = true;
  try {
    const config = {
      target: $("target").value, engine: $("engine").value, mode: $("mode").value,
      workers: +$("workers").value, seconds: $("mode").value === "burst" ? 3 : +$("seconds").value,
      scenarios: new FormData(event.currentTarget).getAll("scenario")
    };
    const result = await api("runs", config);
    live(await api("runs/" + result.id));
  } catch (error) {
    showError(error);
  } finally {
    state.busy = false;
    $("start").disabled = ["running", "stopping"].includes(state.run?.status) || !state.targets.length;
  }
});

$("stop").addEventListener("click", async () => {
  if (!state.run) return;
  $("stop").disabled = true;
  try {
    await api("runs/" + state.run.id + "/stop", {});
    live(await api("runs/" + state.run.id));
  } catch (error) {
    showError(error);
    $("stop").disabled = false;
  }
});

$("to-history").addEventListener("click", () => {
  setView("history");
  if (state.run) openDetails(state.run.id).catch(showError);
});
$("note-form").addEventListener("submit", async event => {
  event.preventDefault();
  if (!state.detail) return;
  try {
    await api("runs/" + state.detail.id + "/note", {note: $("run-note").value});
    notice("メモを保存しました。");
  } catch (error) { showError(error); }
});

api("bootstrap").then(data => {
  state.targets = data.targets;
  state.localSpecs = data.local_specs || {};
  updateEnvironmentTitle();
  $("target").replaceChildren(...state.targets.map(target => new Option(target.name + " · " + target.release, target.id)));
  renderSettings();
}).catch(showError).finally(poll);
