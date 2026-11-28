#!/usr/bin/env python3
"""変更を確認し、Git の記録と GitHub への送信を行う。"""
import argparse
import difflib
import os
import subprocess
import sys
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
SCHEMA = ROOT / 'docs' / 'schema.sql'
COMPOSE = Path.home() / 'docker-templates' / 'PerformanceManager'
REMOTE = 'https://github.com/koita5959-ux/PerformanceManager.git'


def git(*args, capture=False):
    return subprocess.run(['git', *args], cwd=ROOT, check=True, text=True,
                          stdout=subprocess.PIPE if capture else None)


def generated_schema():
    # 一時DBを使い、本番データには接続しない。
    program = '''
from manager.storage import connect, initialize
initialize()
with connect() as db:
    rows = db.execute("SELECT sql FROM sqlite_master WHERE sql IS NOT NULL AND name NOT LIKE 'sqlite_%' ORDER BY CASE type WHEN 'table' THEN 0 ELSE 1 END, name").fetchall()
    version = db.execute('PRAGMA user_version').fetchone()[0]
print('-- PerformanceManager の SQLite スキーマ（実データは含まれません）\\n-- 原本: manager/storage.py の initialize()\\n\\nPRAGMA foreign_keys=ON;\\n')
print('\\n\\n'.join(row['sql'].rstrip(';') + ';' for row in rows))
print('\\nPRAGMA user_version=' + str(version) + ';')
'''
    with tempfile.TemporaryDirectory(prefix='pm-schema-') as folder:
        env = {**os.environ, 'PM_DATA': folder, 'PYTHONDONTWRITEBYTECODE': '1'}
        result = subprocess.run([sys.executable, '-c', program], cwd=ROOT, env=env,
                                text=True, stdout=subprocess.PIPE, check=True)
    return result.stdout


def main():
    parser = argparse.ArgumentParser(description='変更確認後に Git へ記録し、GitHub に送信します。')
    parser.add_argument('--check', action='store_true', help='変更を表示するだけで、記録・送信しません')
    parser.add_argument('-m', '--message', help='変更内容を表すコミットメッセージ')
    parser.add_argument('--without-db', action='store_true', help='参照用 DB を更新せずに送信します')
    args = parser.parse_args()
    branch = git('branch', '--show-current', capture=True).stdout.strip()
    remote = git('remote', 'get-url', 'origin', capture=True).stdout.strip()
    if branch != 'main' or remote != REMOTE:
        raise SystemExit('想定する main ブランチまたは送信先ではないため中止しました。')
    if not args.without_db:
        tracked = subprocess.run(['git', 'ls-files', '--error-unmatch', '--', 'docs/reference.sqlite3'],
                                 cwd=ROOT, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        dirty = git('status', '--porcelain', '--', 'docs/reference.sqlite3', capture=True).stdout.strip()
        if tracked.returncode == 0 and dirty:
            raise SystemExit('参照用 DB に未記録の変更があるため、上書きを中止しました。')
        subprocess.run([sys.executable, 'scripts/export_db.py', '--check'], cwd=ROOT, check=True)
    schema = generated_schema()
    current_schema = SCHEMA.read_text(encoding='utf-8') if SCHEMA.exists() else ''
    if schema != current_schema:
        print('DB構造の変更（本番DBのデータは読み取りません）:')
        print(''.join(difflib.unified_diff(current_schema.splitlines(True), schema.splitlines(True),
                                           fromfile='現在のschema.sql', tofile='更新後のschema.sql')))
    else:
        print('DB構造: schema.sql は現在の初期化処理と一致しています。')
    mismatch = False
    for name in ('runner.compose.yaml', 'collector.compose.yaml'):
        source = ROOT / 'deploy' / 'compose' / name
        deployed = COMPOSE / name
        if not deployed.is_file() or source.read_bytes() != deployed.read_bytes():
            print(f'Docker定義: {name} は管理原本と運用先が一致しません。内容を確認してください。')
            mismatch = True
        else:
            print(f'Docker定義: {name} は管理原本と運用先が一致しています。')
    print('\nGit の変更状況:', flush=True)
    git('status', '--short', '--branch')
    print('\n追跡済みファイルの変更:', flush=True)
    git('--no-pager', 'diff', 'HEAD', '--', '.')
    print('\n未追跡ファイルの内容は自動表示されません。公開前に確認してください。')
    print('公開先: ' + REMOTE)
    if args.check:
        return
    if mismatch:
        raise SystemExit('Docker定義の差分を確認してから再実行してください。')
    message = args.message or input('変更内容（コミットメッセージ）: ').strip()
    if not message:
        raise SystemExit('変更内容が空のため中止しました。')
    if input('表示した変更と未追跡ファイルを確認し、公開しますか？ [yes/N]: ').strip() != 'yes':
        raise SystemExit('中止しました。')
    if not args.without_db:
        subprocess.run([sys.executable, 'scripts/export_db.py'], cwd=ROOT, check=True)
    if schema != current_schema:
        SCHEMA.parent.mkdir(exist_ok=True)
        SCHEMA.write_text(schema, encoding='utf-8')
    git('add', '-A')
    git('diff', '--cached', '--check')
    changes = subprocess.run(['git', 'diff', '--cached', '--quiet'], cwd=ROOT)
    if changes.returncode == 1:
        git('commit', '-m', message)
    elif changes.returncode != 0:
        raise SystemExit('変更状態を確認できませんでした。')
    else:
        print('新しいコミットはありません。未送信の履歴があれば送信します。', flush=True)
    git('push', 'origin', 'main')
    print('GitHub への送信が完了しました。')


if __name__ == '__main__':
    try:
        main()
    except subprocess.CalledProcessError as error:
        raise SystemExit(f'コマンドが失敗したため停止しました（終了コード {error.returncode}）。') from error
