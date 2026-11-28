"""起動済みのローカル管理画面をChromeで操作する。専用サンプルの実行履歴が残る。"""

import json
import os
from getpass import getpass
import time
from urllib.error import HTTPError
from urllib.request import Request, urlopen

from playwright.sync_api import expect, sync_playwright

BASE = "http://127.0.0.1:5201/"
HEADERS = {"Content-Type": "application/json", "X-PerformanceManager": "local"}


def api(path, body=None, headers=None):
    payload = None if body is None else json.dumps(body).encode("utf-8")
    request = Request(BASE + "api/" + path, data=payload, headers=headers or HEADERS)
    with urlopen(request, timeout=5) as result:
        return result.read() if path.endswith("/csv") else json.load(result)


def wait_for(run_id, status):
    deadline = time.monotonic() + 24
    while time.monotonic() < deadline:
        result = api("runs/" + run_id)
        if result["status"] not in ("running", "stopping"):
            assert result["status"] == status, result
            return result
        time.sleep(.20)
    raise AssertionError(f"実行の完了待ちがタイムアウトしました: {run_id}")


def start_from_page(page):
    with page.expect_response(lambda response: response.url.endswith("/api/runs") and
                              response.request.method == "POST") as result:
        page.get_by_role("button", name="テスト開始").click()
    assert result.value.status == 201, result.value.json()
    return result.value.json()["id"]


def smoke(password):
    with sync_playwright() as playwright:
        browser = playwright.chromium.launch(channel="chrome")
        page = browser.new_page(viewport={"width": 1440, "height": 900})
        errors = []
        page.on("pageerror", lambda error: errors.append(str(error)))
        page.goto(BASE)
        expect(page.get_by_role("heading", name="管理画面にログイン")).to_be_visible()
        assert page.request.get(BASE + "api/runs").status == 401
        assert page.request.get(BASE + "sample/api/fast").status == 401
        page.get_by_label("管理パスワード").fill(password + "0")
        page.get_by_role("button", name="ログイン").click()
        expect(page.get_by_text("パスワードが違います")).to_be_visible()
        page.get_by_label("管理パスワード").fill(password)
        page.get_by_role("button", name="ログイン").click()
        expect(page.get_by_role("heading", name="テスト実行")).to_be_visible()
        HEADERS["Cookie"] = "; ".join(
            cookie["name"] + "=" + cookie["value"] for cookie in page.context.cookies(BASE)
        )
        print("ログイン必須、誤パスワード拒否、共通パスワードによるログインを確認")
        expect(page.get_by_role("button", name="テスト開始")).to_be_enabled()
        page.get_by_label("遅延応答").check()
        first = wait_for(start_from_page(page), "completed")
        assert first["count"] == 2 and len(first["summary"]) == 2, first
        assert next(s for s in first["samples"] if s["scenario"] == "delay")["elapsed"] >= 350

        page.get_by_role("combobox", name="計測方式").select_option("mixed")
        page.get_by_label("即時応答").uncheck()
        page.get_by_label("遅延応答").uncheck()
        page.get_by_label("ストリーミング").check()
        second = wait_for(start_from_page(page), "completed")
        sample = next(s for s in second["samples"] if s["engine"] == "browser")
        assert sample["status"] == "ok" and sample["first_visible"] < sample["elapsed"], sample
        print("HTTP＋Chrome計測、初回・最終表示(ms)", sample["first_visible"], sample["elapsed"])

        page.get_by_role("button", name="履歴・比較").click()
        boxes = page.locator("#history-table input")
        boxes.nth(0).check()
        boxes.nth(1).check()
        page.get_by_role("button", name="選択した2件を比較").click()
        expect(page.get_by_text("実行設定が異なります", exact=False)).to_be_visible()
        page.locator("#history-table .table-link").first.click()
        page.get_by_label("操作・体感メモ").fill("動作確認：ストリーミングの初回・最終表示を確認")
        page.get_by_role("button", name="メモを保存").click()
        expect(page.get_by_text("メモを保存しました。", exact=True)).to_be_visible()
        assert api("runs/" + second["id"] + "/csv").startswith(b"\xef\xbb\xbf")
        assert api("runs/" + second["id"])["note"]
        print("履歴・比較・メモ・CSV出力を確認")

        page.get_by_role("button", name="サーバー監視").click()
        expect(page.get_by_text("取得中", exact=True)).to_be_visible()
        source = next(item for item in api("monitor")["sources"] if item["source"] == "tb1")
        assert source["containers"] and source["cpu_percent"] is not None, source
        print("CollectorのCPU・コンテナ別メモリを確認", len(source["containers"]), "コンテナ")

        page.get_by_role("button", name="テスト実行").click()
        page.get_by_role("combobox", name="計測方式").select_option("http")
        page.get_by_role("combobox", name="負荷モード").select_option("steady")
        page.get_by_role("spinbutton", name="実行時間（秒）").fill("35")
        page.get_by_label("ストリーミング").uncheck()
        page.get_by_label("遅延応答").check()
        run_id = start_from_page(page)
        time.sleep(.8)
        try:
            api("runs", {"target": "sample", "mode": "burst", "engine": "http",
                         "workers": 1, "seconds": 3, "scenarios": ["fast"]})
        except HTTPError as error:
            assert error.code == 409
        else:
            raise AssertionError("実行中に二重起動を許可しました")
        page.get_by_role("button", name="テスト停止").click()
        stopped = wait_for(run_id, "stopped")
        assert stopped["count"] > 0 and stopped["ended"], stopped
        assert not errors, errors
        print("テスト停止と二重起動の拒否を確認")
        try:
            api("runs", {}, {**HEADERS, "Origin": "https://example.invalid"})
        except HTTPError as error:
            assert error.code == 403
        else:
            raise AssertionError("他のオリジンを拒否しませんでした")
        page.get_by_role("button", name="ログアウト").click()
        expect(page.get_by_role("heading", name="管理画面にログイン")).to_be_visible()
        assert page.request.get(BASE + "api/runs").status == 401
        print("ログアウト後に履歴APIへアクセスできないことを確認")
        browser.close()


if __name__ == "__main__":
    smoke(os.environ.get("PM_SMOKE_PASSWORD") or getpass("管理パスワード: "))
