"""Runner API 用の認証キーを初回のみ作成する。"""
import os
import secrets
from pathlib import Path

path = Path(__file__).resolve().parents[1] / 'data' / 'runner-token'
path.parent.mkdir(mode=0o750, parents=True, exist_ok=True)
try:
    descriptor = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
except FileExistsError:
    print('既存の認証キーを維持しました')
else:
    with os.fdopen(descriptor, 'w', encoding='utf-8') as output:
        output.write(secrets.token_hex(32) + '\n')
    print('Runner API の認証キーを作成しました')
