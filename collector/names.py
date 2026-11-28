"""Docker のコンテナ名だけを取得し、Collector に引き渡す。"""
import json
import os
import subprocess
import sys
import tempfile
import time
from datetime import datetime, timezone
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
OUTPUT = ROOT / 'data' / 'collector' / 'container-names.json'


def collect():
    result = subprocess.run(
        ['docker', 'ps', '--no-trunc', '--format', '{{.ID}}\t{{.Names}}'],
        check=True, capture_output=True, text=True, encoding='utf-8', timeout=10,
    )
    names = {}
    for line in result.stdout.splitlines():
        identifier, separator, name = line.partition('\t')
        if separator and len(identifier) == 64 and all(c in '0123456789abcdef' for c in identifier) and name:
            names[identifier] = name
    OUTPUT.parent.mkdir(mode=0o750, parents=True, exist_ok=True)
    payload = {'timestamp': datetime.now(timezone.utc).isoformat(), 'names': names}
    with tempfile.NamedTemporaryFile(mode='w', encoding='utf-8', dir=OUTPUT.parent, delete=False) as file:
        temporary = Path(file.name)
        try:
            json.dump(payload, file, ensure_ascii=False)
            file.write('\n')
            file.close()
            os.chmod(temporary, 0o640)
            temporary.replace(OUTPUT)
        finally:
            temporary.unlink(missing_ok=True)


def main():
    while True:
        try:
            collect()
        except (OSError, subprocess.SubprocessError) as error:
            print(f'コンテナ名の取得に失敗しました: {type(error).__name__}', file=sys.stderr, flush=True)
        time.sleep(15)


if __name__ == '__main__':
    main()
