#!/usr/bin/env python3
"""運用 DB の参照用コピーを作る。認証試行情報は含めない。"""
import argparse
import json
import os
import re
import sqlite3
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
SOURCE = ROOT / 'data' / 'runs.sqlite3'
DESTINATION = ROOT / 'docs' / 'reference.sqlite3'
ALLOWED_TABLES = {'runs', 'samples', 'monitor_records', 'public_login_attempts'}
SENSITIVE_KEY = re.compile(r'password|passwd|authorization|secret|api[_-]?key|access[_-]?token|sample[_-]?key', re.IGNORECASE)
SENSITIVE_VALUE = re.compile(r'github_pat_[A-Za-z0-9_]+|gh[pousr]_[A-Za-z0-9_]+|sk-[A-Za-z0-9_-]{16,}|-----BEGIN [A-Z ]*PRIVATE KEY-----|(?:password|passwd|api[_-]?key|access[_-]?token)\s*[:=]\s*\S+', re.IGNORECASE)


def contains_sensitive_key(value):
    if isinstance(value, dict):
        return any((SENSITIVE_KEY.search(str(key)) and child not in (None, '')) or contains_sensitive_key(child)
                   for key, child in value.items())
    if isinstance(value, list):
        return any(contains_sensitive_key(child) for child in value)
    return False


def verify_export(db):
    tables = {row[0] for row in db.execute("SELECT name FROM sqlite_master WHERE type='table' AND name NOT LIKE 'sqlite_%'")}
    if tables != ALLOWED_TABLES:
        raise ValueError('DB のテーブル構成が変わったため、公開対象を確認してください')
    for name in sorted(tables - {'public_login_attempts'}):
        for row in db.execute('SELECT * FROM "' + name + '"'):
            for value in row:
                if not isinstance(value, str):
                    continue
                if SENSITIVE_VALUE.search(value):
                    raise ValueError('認証情報に見える文字列があるため、公開を中止しました')
                if value.startswith(('{', '[')):
                    try:
                        decoded = json.loads(value)
                    except ValueError:
                        continue
                    if contains_sensitive_key(decoded):
                        raise ValueError('認証情報に関わる項目があるため、公開を中止しました')
    if db.execute('PRAGMA integrity_check').fetchone()[0] != 'ok':
        raise ValueError('DB の整合性を確認できませんでした')


def main():
    parser = argparse.ArgumentParser(description='参照用 DB を作成します。')
    parser.add_argument('--check', action='store_true', help='コピー先を変更せず内容を確認します')
    args = parser.parse_args()
    DESTINATION.parent.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(prefix='pm-export-') as folder:
        temporary = Path(folder) / 'reference.sqlite3'
        with sqlite3.connect(SOURCE.resolve().as_uri() + '?mode=ro', uri=True) as source:
            with sqlite3.connect(temporary) as destination:
                source.backup(destination)
                verify_export(destination)
                destination.execute('DELETE FROM public_login_attempts')
                destination.execute("DELETE FROM sqlite_sequence WHERE name='public_login_attempts'")
                destination.commit()
                destination.execute('PRAGMA journal_mode=DELETE')
                destination.execute('VACUUM')
                verify_export(destination)
                counts = {table: destination.execute('SELECT count(*) FROM "' + table + '"').fetchone()[0]
                          for table in ('runs', 'samples', 'monitor_records')}
        print('公開用 DB：テスト履歴 {runs} 件、計測結果 {samples} 件、監視記録 {monitor_records} 件'.format(**counts))
        print('認証試行は除外。実際の監視値・コンテナ名・履歴・メモを含みます。')
        if not args.check:
            # 同一ディレクトリへ一旦コピーしてから置き換える。
            with tempfile.NamedTemporaryFile(dir=DESTINATION.parent, delete=False) as output:
                staging = Path(output.name)
                try:
                    with temporary.open('rb') as source:
                        for block in iter(lambda: source.read(1024 * 1024), b''):
                            output.write(block)
                    output.close()
                    os.chmod(staging, 0o644)
                    staging.replace(DESTINATION)
                finally:
                    staging.unlink(missing_ok=True)
            print('参照用 DB を更新:', DESTINATION)


if __name__ == '__main__':
    try:
        main()
    except (OSError, sqlite3.Error, ValueError) as error:
        raise SystemExit('参照用 DB の作成を中止しました: ' + str(error)) from error
