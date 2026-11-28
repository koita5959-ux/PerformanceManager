import json
import os
import sqlite3
from contextlib import contextmanager
from datetime import datetime, timedelta, timezone
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
DATA = Path(os.environ.get("PM_DATA", ROOT / "data")).resolve()
DB = DATA / "runs.sqlite3"
SAMPLE_ORIGIN = "http://127.0.0.1:5201"
ACTIVE = ("running", "stopping")
MONITOR_RETENTION = timedelta(days=1)
RUN_RETENTION = timedelta(days=14)


def now():
    return datetime.now(timezone.utc).isoformat(timespec="milliseconds")


@contextmanager
def connect():
    db = sqlite3.connect(DB, timeout=10)
    db.row_factory = sqlite3.Row
    db.execute("PRAGMA foreign_keys=ON")
    try:
        with db:
            yield db
    finally:
        db.close()


def initialize():
    DATA.mkdir(mode=0o750, parents=True, exist_ok=True)
    with connect() as db:
        db.execute("PRAGMA journal_mode=WAL")
        db.executescript("""
            CREATE TABLE IF NOT EXISTS runs (
                id TEXT PRIMARY KEY, status TEXT NOT NULL, created TEXT NOT NULL,
                ended TEXT, config TEXT NOT NULL, reason TEXT, note TEXT NOT NULL DEFAULT ''
            );
            CREATE TABLE IF NOT EXISTS samples (
                run_id TEXT NOT NULL REFERENCES runs(id), sequence INTEGER NOT NULL,
                engine TEXT NOT NULL, scenario TEXT NOT NULL, timestamp TEXT NOT NULL,
                status TEXT NOT NULL, elapsed REAL, first_visible REAL, code INTEGER,
                PRIMARY KEY (run_id, sequence)
            );
            CREATE UNIQUE INDEX IF NOT EXISTS active_run ON runs ((1))
                WHERE status IN ('running', 'stopping');
            CREATE TABLE IF NOT EXISTS public_login_attempts (
                id INTEGER PRIMARY KEY AUTOINCREMENT, timestamp REAL NOT NULL
            );
            CREATE TABLE IF NOT EXISTS monitor_records (
                source TEXT NOT NULL, timestamp TEXT NOT NULL, payload TEXT NOT NULL,
                PRIMARY KEY (source, timestamp)
            );
            CREATE INDEX IF NOT EXISTS monitor_record_time ON monitor_records(timestamp);
            CREATE INDEX IF NOT EXISTS run_end_time ON runs(ended);
            PRAGMA user_version=3;
        """)
        db.execute("""UPDATE runs SET ended=?, status='interrupted', reason='管理アプリが再起動しました'
                      WHERE status IN ('running','stopping')""", (now(),))


def configs():
    config = ROOT / "config" / "targets.json"
    targets = [{
        "id": "sample", "name": "専用サンプル", "origin": SAMPLE_ORIGIN,
        "release": "demo-v1", "max_workers": 100,
        "scenarios": [
            {"id": key, "name": label, "http_path": "/sample/api/" + key,
             "browser_path": "/sample/" + key, "click": "#sample-start",
             "done": "#sample-result[data-state=done]", "error": "#sample-result[data-state=error]",
             "first": "#sample-result[data-first=yes]"}
            for key, label in (("fast", "即時応答"), ("delay", "遅延応答"),
                               ("fail", "意図的な失敗"), ("stream", "ストリーミング"),
                               ("cpu", "CPU負荷"))
        ],
    }]
    if config.is_file():
        extra = json.loads(config.read_text(encoding="utf-8"))
        if not isinstance(extra, list):
            raise ValueError("対象設定は配列で指定してください")
        targets.extend(extra)
    return targets


def finish(run_id, status, reason=None):
    with connect() as db:
        db.execute("""UPDATE runs SET status=CASE WHEN status='stopping' THEN 'stopped' ELSE ? END,
                      ended=?, reason=CASE WHEN status='stopping' THEN reason ELSE ? END
                      WHERE id=? AND status IN ('running','stopping')""",
                   (status, now(), reason, run_id))


def save_sample(run_id, sequence, engine, scenario, status, elapsed, first_visible=None, code=None):
    with connect() as db:
        db.execute("INSERT INTO samples VALUES (?,?,?,?,?,?,?,?,?)",
                   (run_id, sequence, engine, scenario, now(), status, elapsed, first_visible, code))


def distribution(values):
    if not values:
        return {}
    ordered = sorted(values)

    def percentile(p):
        pos = (len(ordered) - 1) * p
        low = int(pos)
        high = min(low + 1, len(ordered) - 1)
        return round(ordered[low] + (pos - low) * (ordered[high] - ordered[low]), 1)

    return {"p50": percentile(.50), "p95": percentile(.95),
            "p99": percentile(.99), "max": round(ordered[-1], 1)}


def summaries(samples):
    groups = {}
    for sample in samples:
        groups.setdefault((sample["engine"], sample["scenario"]), []).append(sample)
    output = []
    for (engine, scenario), group in groups.items():
        successes = [row for row in group if row["status"] == "ok"]
        latency = distribution([row["elapsed"] for row in successes if row["elapsed"] is not None])
        first = distribution([row["first_visible"] for row in successes if row["first_visible"] is not None])
        output.append({
            "engine": engine, "scenario": scenario, "count": len(group), "ok": len(successes),
            "failed": sum(row["status"] == "error" for row in group),
            "timeouts": sum(row["status"] == "timeout" for row in group),
            "first_p50": first.get("p50"), **latency,
        })
    return output


def read_run(row, db, detailed=False):
    run = dict(row)
    run["config"] = json.loads(run["config"])
    samples = [dict(s) for s in db.execute(
        "SELECT * FROM samples WHERE run_id=? ORDER BY sequence", (run["id"],))]
    run["count"] = len(samples)
    if detailed:
        run["samples"] = samples
        run["summary"] = summaries(samples)
    return run



def prune_test_runs():
    cutoff = (datetime.now(timezone.utc) - RUN_RETENTION).isoformat()
    with connect() as db:
        parameters = (cutoff,)
        expired = "status NOT IN ('running','stopping') AND ended IS NOT NULL AND julianday(ended) < julianday(?)"
        db.execute("DELETE FROM samples WHERE run_id IN (SELECT id FROM runs WHERE " + expired + ")", parameters)
        return db.execute("DELETE FROM runs WHERE " + expired, parameters).rowcount


def prune_monitor_records():
    cutoff = (datetime.now(timezone.utc) - MONITOR_RETENTION).isoformat()
    with connect() as db:
        return db.execute("DELETE FROM monitor_records WHERE julianday(timestamp) < julianday(?)", (cutoff,)).rowcount


def monitor():
    cutoff = datetime.now(timezone.utc) - MONITOR_RETENTION
    folder = DATA / "collector"
    records = []
    for path in sorted(folder.glob("*.ndjson")):
        try:
            with path.open("rb") as file:
                file.seek(max(0, path.stat().st_size - 262144))
                for line in file:
                    try:
                        value = json.loads(line)
                        if isinstance(value, dict) and isinstance(value.get("timestamp"), str) and "host" in value:
                            timestamp = datetime.fromisoformat(value["timestamp"].replace("Z", "+00:00"))
                            if timestamp.tzinfo is not None and timestamp >= cutoff:
                                value["source"] = path.stem
                                records.append(value)
                    except (ValueError, TypeError, OverflowError):
                        continue
        except OSError:
            continue
    with connect() as db:
        db.executemany("INSERT OR IGNORE INTO monitor_records (source,timestamp,payload) VALUES (?,?,?)",
                       [(item["source"], item["timestamp"], json.dumps(item, ensure_ascii=False)) for item in records])
        rows = db.execute("SELECT payload FROM monitor_records ORDER BY timestamp DESC LIMIT 240").fetchall()
    return [json.loads(row["payload"]) for row in reversed(rows)]
