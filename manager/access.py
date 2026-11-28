import json
import os
import secrets
import tempfile
from functools import lru_cache
from getpass import getpass
from pathlib import Path
from stat import S_IMODE

from werkzeug.security import generate_password_hash

from .storage import DATA, SAMPLE_ORIGIN

ACCESS_FILE = DATA / "access.json"
SAMPLE_HEADER = "X-PerformanceManager-Internal"


@lru_cache(maxsize=1)
def credentials():
    if S_IMODE(ACCESS_FILE.stat().st_mode) != 0o600:
        raise PermissionError("認証設定ファイルの権限を600にしてください")
    settings = json.loads(ACCESS_FILE.read_text(encoding="utf-8"))
    if not all(settings.get(key) for key in ("password_hash", "session_key", "sample_key")):
        raise ValueError("認証設定ファイルに必要な項目がありません")
    return settings


def configure(password):
    if not password or len(password) > 128:
        raise ValueError("パスワードは1〜128文字で入力してください")
    DATA.mkdir(mode=0o750, parents=True, exist_ok=True)
    settings = {
        "password_hash": generate_password_hash(password),
        "session_key": secrets.token_hex(32),
        "sample_key": secrets.token_hex(32),
    }
    with tempfile.NamedTemporaryFile(mode="w", encoding="utf-8", dir=DATA, delete=False) as output:
        temporary = Path(output.name)
        try:
            json.dump(settings, output)
            output.close()
            temporary.replace(ACCESS_FILE)
        finally:
            temporary.unlink(missing_ok=True)
    credentials.cache_clear()


def run_headers(config, run_id):
    headers = {"X-PerformanceManager-Run": run_id}
    if config["target"] == "sample" and config["origin"] == SAMPLE_ORIGIN:
        headers[SAMPLE_HEADER] = os.environ.get("PM_SAMPLE_KEY") or credentials()["sample_key"]
    return headers


if __name__ == "__main__":
    password = getpass("管理パスワード: ")
    if password != getpass("管理パスワード（確認）: "):
        raise SystemExit("入力が一致しません")
    configure(password)
    print("管理パスワードを保存しました。管理サービスを再起動すると反映されます。")
