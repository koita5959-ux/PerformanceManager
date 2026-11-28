import csv
import multiprocessing
from concurrent.futures import ProcessPoolExecutor
import io
import json
import logging
import os
import platform
import re
import secrets
import signal
import sqlite3
import subprocess
import sys
import threading
import time
import uuid
from collections import deque
from datetime import datetime, timedelta, timezone
from urllib.parse import urlsplit
from urllib.request import Request, urlopen
from urllib.error import URLError, HTTPError

from flask import Flask, Response, abort, jsonify, redirect, render_template, request, send_from_directory, session, url_for
from flask.sessions import SecureCookieSessionInterface
from werkzeug.middleware.dispatcher import DispatcherMiddleware
from werkzeug.middleware.proxy_fix import ProxyFix
from werkzeug.security import check_password_hash
from werkzeug.serving import make_server

from .access import SAMPLE_HEADER, credentials
from .storage import ROOT, configs, connect, finish, initialize, monitor, now, prune_monitor_records, prune_test_runs, read_run

app = Flask(__name__, static_folder=None, template_folder="web")
app.config.update(
    MAX_CONTENT_LENGTH=16384,
    SESSION_COOKIE_NAME="performance_manager_session",
    SESSION_COOKIE_HTTPONLY=True,
    SESSION_COOKIE_SAMESITE="Lax",
    SESSION_REFRESH_EACH_REQUEST=False,
    PERMANENT_SESSION_LIFETIME=timedelta(hours=8),
)
logging.getLogger("werkzeug").setLevel(logging.WARNING)
WEB = ROOT / "manager" / "web"
LOCK = threading.Lock()
PROCESSES = {}
LOGIN_ATTEMPTS = deque()
LOGIN_LOCK = threading.Lock()
LOCAL_HOSTS = {"localhost", "127.0.0.1"}
PUBLIC_HOST = "taskboard.asuscomm.com"
PUBLIC_PREFIX = "/performance-manager"


class ManagementSession(SecureCookieSessionInterface):
    def get_cookie_path(self, app):
        return request.script_root.rstrip("/") + "/"

    def get_cookie_secure(self, app):
        return bool(request.script_root)


app.session_interface = ManagementSession()

SAMPLE_LABELS = {"fast": "即時応答", "delay": "遅延応答", "fail": "意図的な失敗", "stream": "ストリーミング", "cpu": "CPU負荷"}
SAMPLE_CPU_POOL = None
SAMPLE_CPU_LOCK = threading.Lock()


def sample_cpu_work():
    """一定のCPU時間を消費する、専用サンプル向けの計算。"""
    deadline = time.process_time() + 0.25
    value = 1
    while time.process_time() < deadline:
        for _ in range(10000):
            value = (value * 1664525 + 1013904223) & 0xffffffff
    return value


def sample_cpu_pool():
    global SAMPLE_CPU_POOL
    with SAMPLE_CPU_LOCK:
        if SAMPLE_CPU_POOL is None:
            SAMPLE_CPU_POOL = ProcessPoolExecutor(
                max_workers=min(8, len(os.sched_getaffinity(0))),
                mp_context=multiprocessing.get_context("spawn"))
        return SAMPLE_CPU_POOL


@app.before_request
def require_local_browser():
    if request.script_root:
        if request.host != PUBLIC_HOST or not request.is_secure:
            abort(403, "公開URLはHTTPSで開いてください")
    elif request.host.partition(":")[0] not in LOCAL_HOSTS:
        abort(403, "許可されていないホストです")
    if request.method == "POST":
        origin = request.headers.get("Origin")
        if origin and origin != request.host_url.rstrip("/"):
            abort(403, "別のサイトからの操作は許可されていません")
    if request.endpoint in ("health", "login") or request.path == "/assets/styles.css":
        return None
    if is_sample_request() and not request.script_root:
        token = request.headers.get(SAMPLE_HEADER, "")
        if token and equal_tokens(token, credentials()["sample_key"]):
            return None
    if not session.get("authenticated"):
        if request.path.startswith("/api/") or is_sample_request():
            return jsonify(error="管理画面にログインしてください"), 401
        return redirect(url_for("login"))
    if request.method == "POST" and (
            not request.is_json or request.headers.get("X-PerformanceManager") != "local"):
        abort(403, "管理画面から操作してください")
    return None


def equal_tokens(left, right):
    return secrets.compare_digest(left.encode("utf-8"), right.encode("utf-8"))


def is_sample_request():
    return request.endpoint in ("sample_page", "sample_response") or request.path == "/assets/sample.js"


def allow_login_attempt():
    with LOGIN_LOCK:
        now_seconds = time.monotonic()
        while LOGIN_ATTEMPTS and now_seconds - LOGIN_ATTEMPTS[0] >= 60:
            LOGIN_ATTEMPTS.popleft()
        if len(LOGIN_ATTEMPTS) >= 5:
            return False
        LOGIN_ATTEMPTS.append(now_seconds)
        return True


def reserve_public_login_attempt():
    now_seconds = time.time()
    with connect() as db:
        db.execute("BEGIN IMMEDIATE")
        db.execute("DELETE FROM public_login_attempts WHERE timestamp <= ?", (now_seconds - 86400,))
        today, recent = db.execute(
            "SELECT COUNT(*), COUNT(CASE WHEN timestamp > ? THEN 1 END) FROM public_login_attempts",
            (now_seconds - 900,),
        ).fetchone()
        if today >= 20 or recent >= 5:
            return None
        return db.execute("INSERT INTO public_login_attempts (timestamp) VALUES (?)",
                          (now_seconds,)).lastrowid


@app.get("/healthz")
def health():
    return jsonify(service="performance-manager")


@app.route("/login", methods=["GET", "POST"])
def login():
    if session.get("authenticated"):
        return redirect(url_for("dashboard"))
    csrf = session.get("login_csrf")
    if not csrf:
        csrf = session["login_csrf"] = secrets.token_urlsafe(32)
    if request.method == "GET":
        return render_template("login.html", csrf=csrf)
    if not equal_tokens(request.form.get("csrf", ""), csrf):
        return render_template("login.html", csrf=csrf, error="画面を読み直してお試しください"), 400
    public = bool(request.script_root)
    public_attempt = reserve_public_login_attempt() if public else None
    if public and public_attempt is None:
        return render_template("login.html", csrf=csrf, error="公開URLのログイン試行上限に達しました。時間をおいてお試しください"), 429
    if not public and not allow_login_attempt():
        return render_template("login.html", csrf=csrf, error="ログイン試行が続いたため、1分ほど待ってください"), 429
    password = request.form.get("password", "")
    if not 1 <= len(password) <= 128 or not check_password_hash(credentials()["password_hash"], password):
        return render_template("login.html", csrf=csrf, error="パスワードが違います"), 401
    if public:
        with connect() as db:
            db.execute("DELETE FROM public_login_attempts WHERE id=?", (public_attempt,))
    else:
        with LOGIN_LOCK:
            LOGIN_ATTEMPTS.clear()
    session.clear()
    session.permanent = True
    session["authenticated"] = True
    return redirect(url_for("dashboard"), code=303)


@app.post("/api/logout")
def logout():
    session.clear()
    return jsonify(ok=True)


@app.after_request
def headers(response):
    response.headers["Cache-Control"] = "no-store"
    response.headers["X-Content-Type-Options"] = "nosniff"
    response.headers["Content-Security-Policy"] = (
        "default-src 'self'; object-src 'none'; frame-ancestors 'none'; base-uri 'none'; form-action 'self'"
    )
    return response


@app.errorhandler(400)
@app.errorhandler(403)
@app.errorhandler(404)
@app.errorhandler(413)
def request_error(error):
    return jsonify(error=error.description), error.code


@app.get("/")
def dashboard():
    return send_from_directory(WEB, "index.html")


@app.get("/assets/<name>")
def assets(name):
    if name not in ("styles.css", "dashboard.js", "sample.js"):
        abort(404, "ファイルが見つかりません")
    return send_from_directory(WEB, name)


def local_host_specs():
    cpu_model = None
    memory = {}
    try:
        with open("/proc/cpuinfo", encoding="utf-8") as source:
            for line in source:
                key, separator, value = line.partition(":")
                if separator and key.strip() in ("model name", "Hardware"):
                    cpu_model = value.strip()
                    break
    except OSError:
        pass
    try:
        with open("/proc/meminfo", encoding="utf-8") as source:
            for line in source:
                key, separator, value = line.partition(":")
                if separator and key in ("MemTotal", "SwapTotal"):
                    fields = value.split()
                    if len(fields) >= 2 and fields[0].isdigit() and fields[1] == "kB":
                        memory[key] = int(fields[0]) / 1024
    except OSError:
        pass
    return {"cpu_model": cpu_model or platform.machine() or None,
            "logical_cpus": os.cpu_count(), "memory_mib": memory.get("MemTotal"),
            "swap_mib": memory.get("SwapTotal")}


@app.get("/api/bootstrap")
def bootstrap():
    targets = [{"id": t["id"], "name": t["name"], "release": t["release"],
                "max_workers": t["max_workers"], "scenarios": [
                    {"id": s["id"], "name": s["name"],
                     "http": bool(s.get("http_path")), "browser": bool(s.get("browser_path"))}
                    for s in t["scenarios"]]}
               for t in configs() if t["id"] == "sample" or t.get("approved") is True]
    return jsonify(targets=targets, local_specs=local_host_specs())


@app.get("/api/runs")
def list_runs():
    with connect() as db:
        rows = db.execute("""SELECT runs.*, (SELECT COUNT(*) FROM samples WHERE run_id=runs.id) AS count
                             FROM runs ORDER BY created DESC, id DESC""").fetchall()
    return jsonify([{**dict(row), "config": json.loads(row["config"])} for row in rows])


def run_details(run_id):
    with connect() as db:
        row = db.execute("SELECT * FROM runs WHERE id=?", (run_id,)).fetchone()
        if row is None:
            abort(404, "指定したテストが見つかりません")
        return read_run(row, db, detailed=True)


@app.get("/api/runs/<run_id>")
def get_run(run_id):
    return jsonify(run_details(run_id))


def export_value(value):
    if not isinstance(value, str):
        return value
    return "'" + value if value.lstrip().startswith(("=", "+", "-", "@")) else value


@app.get("/api/runs/<run_id>/csv")
def export_csv(run_id):
    run = run_details(run_id)
    output = io.StringIO(newline="")
    writer = csv.writer(output)
    writer.writerow(["実行ID", "対象", "リリース", "モード", "並列数", "設定秒数", "実行状態",
                     "方式", "シナリオ", "取得時刻（UTC）", "結果", "経過ms", "初回表示ms", "HTTPコード"])
    config = run["config"]
    prefix = [run_id, config["target_name"], config["release"], config["mode"], config["workers"],
              config["seconds"], run["status"]]
    for sample in run["samples"]:
        values = [sample[key] for key in ("engine", "scenario", "timestamp", "status",
                                          "elapsed", "first_visible", "code")]
        writer.writerow([export_value(value) for value in prefix + values])
    return Response("\ufeff" + output.getvalue(), content_type="text/csv; charset=utf-8",
                    headers={"Content-Disposition": f'attachment; filename="run-{run_id}.csv"'})


def valid_path(path):
    return isinstance(path, str) and path.startswith("/") and not path.startswith("//") and not re.search(r"[\s\\#]", path)


def parse_run(body):
    if not isinstance(body, dict):
        abort(400, "テスト設定を入力してください")
    target = next((item for item in configs() if item["id"] == body.get("target")), None)
    if not target or (target["id"] != "sample" and target.get("approved") is not True):
        abort(400, "許可されたテスト対象を選択してください")
    origin = urlsplit(target["origin"])
    if (origin.scheme not in ("http", "https") or not origin.hostname or
            origin.username or origin.password or origin.path or origin.query or origin.fragment):
        abort(400, "対象URLの設定を確認してください")
    engine = body.get("engine")
    if engine not in ("http", "browser", "mixed"):
        abort(400, "実行方式を選択してください")
    mode = body.get("mode")
    if mode not in ("burst", "steady", "ramp"):
        abort(400, "負荷モードを選択してください")
    limit = min(2 if engine == "browser" else 100, target["max_workers"])
    workers, seconds, ids = (body.get(key) for key in ("workers", "seconds", "scenarios"))
    if type(workers) is not int or type(seconds) is not int or not 1 <= workers <= limit or not 3 <= seconds <= 60:
        abort(400, f"並列数は1〜{limit}、時間は3〜60秒で指定してください")
    if not isinstance(ids, list) or not 1 <= len(ids) <= 6 or not all(isinstance(key, str) for key in ids):
        abort(400, "シナリオを1件以上選択してください")
    selected = {item["id"]: item for item in target["scenarios"]}
    if len(ids) != len(set(ids)) or any(key not in selected for key in ids):
        abort(400, "シナリオの選択を確認してください")
    scenarios = [selected[key] for key in ids]
    for item in scenarios:
        if engine != "browser" and not valid_path(item.get("http_path")):
            abort(400, "選択したシナリオにはHTTP計測の設定がありません")
        if engine != "http" and (not valid_path(item.get("browser_path")) or
                                not item.get("click") or not item.get("done")):
            abort(400, "選択したシナリオにはブラウザー計測の設定がありません")
    if mode == "burst" and (len(ids) > workers or (engine == "mixed" and len(ids) > 1)):
        abort(400, "一斉バーストの並列数とシナリオ数を確認してください。混合方式では1件を選択してください")
    return {"target": target["id"], "target_name": target["name"], "origin": target["origin"],
            "release": target["release"], "scenarios": scenarios, "mode": mode,
            "engine": engine, "workers": workers, "seconds": seconds}


def runner_request(path, body=None):
    token = (ROOT / "data" / "runner-token").read_text(encoding="utf-8").strip()
    if len(token) < 32:
        raise ValueError("Runner認証キーが設定されていません")
    data = None if body is None else json.dumps(body, ensure_ascii=False).encode("utf-8")
    req = Request("http://127.0.0.1:5202" + path, data=data,
                  headers={"Authorization": "Bearer " + token, "Content-Type": "application/json"})
    with urlopen(req, timeout=5) as response:
        return json.load(response)


def collect_run(run_id, timeout):
    deadline = time.monotonic() + timeout
    after = 0
    received = set()
    try:
        while time.monotonic() < deadline:
            result = runner_request("/runs/" + run_id + "?after=" + str(after))
            with connect() as db:
                for sample in result["samples"]:
                    db.execute("INSERT OR IGNORE INTO samples VALUES (?,?,?,?,?,?,?,?,?)", tuple(
                        sample[key] for key in ("run_id", "sequence", "engine", "scenario", "timestamp", "status", "elapsed", "first_visible", "code")))
            received.update(sample["sequence"] for sample in result["samples"])
            while after + 1 in received:
                after += 1
                received.remove(after)
            if result["status"] not in ("running", "stopping"):
                finish(run_id, result["status"], result["reason"])
                return
            time.sleep(.5)
        try:
            runner_request("/runs/" + run_id + "/stop", {})
        finally:
            finish(run_id, "failed", "実行期限に達したため停止を指示しました")
    except (OSError, ValueError, KeyError, URLError) as error:
        app.logger.error("Runner通信エラー: %s", type(error).__name__)
        finish(run_id, "failed", "Runnerとの通信に失敗しました。実行側の状態を確認してください")
    finally:
        with LOCK:
            PROCESSES.pop(run_id, None)


@app.post("/api/runs")
def start_run():
    config = parse_run(request.get_json())
    run_id = uuid.uuid4().hex
    with LOCK:
        if PROCESSES:
            return jsonify(error="実行中のテストが終了してから開始してください"), 409
        try:
            with connect() as db:
                db.execute("INSERT INTO runs (id,status,created,config) VALUES (?,?,?,?)",
                           (run_id, "running", now(), json.dumps(config, ensure_ascii=False)))
        except sqlite3.IntegrityError:
            return jsonify(error="実行中のテストがあります"), 409
        try:
            runner_request("/runs/" + run_id, {"config": config, "sample_key": credentials()["sample_key"] if config["target"] == "sample" else ""})
        except (OSError, ValueError, URLError):
            finish(run_id, "failed", "Runner APIに接続できませんでした")
            return jsonify(error="Runner APIに接続できません。Dockerの実行状態と認証設定を確認してください"), 503
        PROCESSES[run_id] = True
        threading.Thread(target=collect_run, args=(run_id, config["seconds"] + 35), daemon=True).start()
    return jsonify(id=run_id), 201


@app.post("/api/runs/<run_id>/stop")
def stop_run(run_id):
    with LOCK:
        with connect() as db:
            changed = db.execute("UPDATE runs SET status='stopping',reason=? WHERE id=? AND status='running'",
                                 ("管理画面から停止", run_id)).rowcount
        if changed:
            try:
                runner_request("/runs/" + run_id + "/stop", {})
            except (OSError, ValueError, URLError):
                with connect() as db:
                    db.execute("UPDATE runs SET status='failed',ended=?,reason=? WHERE id=? AND status='stopping'",
                               (now(), "停止指示を送信できませんでした。実行側を確認してください", run_id))
                return jsonify(error="停止指示を送信できませんでした。実行側を確認してください"), 503
    return jsonify(id=run_id)


@app.post("/api/runs/<run_id>/note")
def save_note(run_id):
    body = request.get_json()
    if not isinstance(body, dict) or not isinstance(body.get("note"), str) or len(body["note"]) > 500:
        abort(400, "メモは500文字以内で入力してください")
    with connect() as db:
        changed = db.execute("UPDATE runs SET note=? WHERE id=?", (body["note"], run_id)).rowcount
    if not changed:
        abort(404, "指定したテストが見つかりません")
    return jsonify(id=run_id)


@app.get("/api/monitor")
def monitor_status():
    events = monitor()
    sources = {}
    threshold = (datetime.now(timezone.utc) - timedelta(seconds=45)).isoformat()
    for event in events:
        sources[event["source"]] = {**event, "stale": event["timestamp"] < threshold}
    return jsonify(sources=list(sources.values()), records=[] if request.args.get("latest") == "1" else events)


@app.get("/api/monitor/chart")
def monitor_chart():
    end = datetime.now(timezone.utc)
    start = end - timedelta(days=1)
    after = request.args.get("after", "")
    if after:
        try:
            parsed_after = datetime.fromisoformat(after.replace("Z", "+00:00"))
            if parsed_after.tzinfo is None or len(after) > 64:
                raise ValueError
            start_query = max(start, parsed_after.astimezone(timezone.utc))
        except ValueError:
            abort(400, "採取時刻を確認してください")
    else:
        start_query = start
    with connect() as db:
        rows = db.execute("""SELECT timestamp, json_extract(payload, '$.cpu_percent') AS cpu_percent
                             FROM monitor_records WHERE source=? AND timestamp>? AND timestamp<=?
                             ORDER BY timestamp""",
                          ("tb1", start_query.isoformat(timespec="milliseconds").replace("+00:00", "Z"),
                           end.isoformat(timespec="milliseconds").replace("+00:00", "Z"))).fetchall()
    return jsonify(start=start.isoformat(), end=end.isoformat(), records=[dict(row) for row in rows])


@app.get("/api/monitor/point")
def monitor_point():
    timestamp = request.args.get("timestamp", "")
    if not timestamp or len(timestamp) > 64:
        abort(400, "採取時刻を確認してください")
    with connect() as db:
        row = db.execute("SELECT payload FROM monitor_records WHERE source=? AND timestamp=?",
                         ("tb1", timestamp)).fetchone()
    if row is None:
        abort(404, "採取データが見つかりません")
    return jsonify(json.loads(row["payload"]))


@app.get("/sample/<key>")
def sample_page(key):
    if key not in SAMPLE_LABELS:
        abort(404, "サンプルが見つかりません")
    return Response(f"""<!doctype html><html lang="ja"><meta charset="UTF-8">
        <title>{SAMPLE_LABELS[key]} | 専用サンプル</title>
        <h1>{SAMPLE_LABELS[key]}</h1><button id="sample-start">サンプルを実行</button>
        <p id="sample-result" data-key="{key}" aria-live="polite"></p>
        <script src="{url_for('assets', name='sample.js')}" defer></script></html>""", content_type="text/html; charset=utf-8")


@app.get("/sample/api/<key>")
def sample_response(key):
    if key == "cpu":
        sample_cpu_pool().submit(sample_cpu_work).result()
        return Response("CPU計算が完了しました\n", content_type="text/plain; charset=utf-8")
    if key == "fast":
        return Response("完了\n", content_type="text/plain; charset=utf-8")
    if key == "delay":
        time.sleep(.45)
        return Response("待機後に完了\n", content_type="text/plain; charset=utf-8")
    if key == "fail":
        return Response("サンプルのエラー\n", status=503, content_type="text/plain; charset=utf-8")
    if key != "stream":
        abort(404, "サンプルが見つかりません")

    def chunks():
        yield "最初の結果\n"
        time.sleep(.45)
        yield "最後の結果\n"

    return Response(chunks(), content_type="text/plain; charset=utf-8")


if __name__ == "__main__":
    app.secret_key = credentials()["session_key"]
    proxied = ProxyFix(app, x_for=0, x_proto=1)
    application = DispatcherMiddleware(app, {PUBLIC_PREFIX: proxied})
    server = make_server("127.0.0.1", 5201, application, threaded=True)
    initialize()
    def collect_monitor():
        next_cleanup = 0.0
        while True:
            try:
                if time.monotonic() >= next_cleanup:
                    deleted = prune_monitor_records()
                    deleted_runs = prune_test_runs()
                    if deleted or deleted_runs:
                        app.logger.info("保存期限を過ぎた監視データ %s 件、テスト履歴 %s 件を整理しました", deleted, deleted_runs)
                    next_cleanup = time.monotonic() + 60
                with LOCK:
                    active = bool(PROCESSES)
                if active:
                    (ROOT / "data" / "collector" / ".run-active").touch()
                monitor()
            except Exception:
                app.logger.exception("監視データの保存または整理に失敗しました")
            time.sleep(1)
    threading.Thread(target=collect_monitor, daemon=True).start()
    print("管理画面 http://127.0.0.1:5201/ を起動しました", flush=True)
    server.serve_forever()
