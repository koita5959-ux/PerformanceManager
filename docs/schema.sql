-- PerformanceManager の SQLite スキーマ（実データは含まれません）
-- 原本: manager/storage.py の initialize()

PRAGMA foreign_keys=ON;

CREATE TABLE monitor_records (
                source TEXT NOT NULL, timestamp TEXT NOT NULL, payload TEXT NOT NULL,
                PRIMARY KEY (source, timestamp)
            );

CREATE TABLE public_login_attempts (
                id INTEGER PRIMARY KEY AUTOINCREMENT, timestamp REAL NOT NULL
            );

CREATE TABLE runs (
                id TEXT PRIMARY KEY, status TEXT NOT NULL, created TEXT NOT NULL,
                ended TEXT, config TEXT NOT NULL, reason TEXT, note TEXT NOT NULL DEFAULT ''
            );

CREATE TABLE samples (
                run_id TEXT NOT NULL REFERENCES runs(id), sequence INTEGER NOT NULL,
                engine TEXT NOT NULL, scenario TEXT NOT NULL, timestamp TEXT NOT NULL,
                status TEXT NOT NULL, elapsed REAL, first_visible REAL, code INTEGER,
                PRIMARY KEY (run_id, sequence)
            );

CREATE UNIQUE INDEX active_run ON runs ((1))
                WHERE status IN ('running', 'stopping');

CREATE INDEX monitor_record_time ON monitor_records(timestamp);

CREATE INDEX run_end_time ON runs(ended);

PRAGMA user_version=3;
