import asyncio
import http.client
import json
import os
import signal
import socket
import sys
from concurrent.futures import ThreadPoolExecutor
from time import monotonic, perf_counter
from urllib.parse import urlsplit

from .access import run_headers
from .storage import connect, finish, save_sample

HTTP_LIMIT = 10000
BROWSER_LIMIT = 120


def milliseconds(start):
    return round((perf_counter() - start) * 1000, 2)


def http_sample(config, scenario, run_id):
    origin = urlsplit(config["origin"])
    connection = http.client.HTTPConnection if origin.scheme == "http" else http.client.HTTPSConnection
    started = perf_counter()
    client = connection(origin.hostname, origin.port, timeout=4)
    try:
        client.request("GET", scenario["http_path"], headers={
            **run_headers(config, run_id), "User-Agent": "PerformanceManager/1.0",
        })
        response = client.getresponse()
        length = 0
        while block := response.read1(16384):
            length += len(block)
            if length > 2_000_000 or perf_counter() - started > 5:
                return "timeout", milliseconds(started), None, response.status
        status = "ok" if 200 <= response.status < 300 else "error"
        return status, milliseconds(started), None, response.status
    except (TimeoutError, socket.timeout):
        return "timeout", milliseconds(started), None, None
    except (OSError, http.client.HTTPException):
        return "error", milliseconds(started), None, None
    finally:
        client.close()


async def browser_sample(browser, config, scenario, run_id):
    from playwright.async_api import Error, TimeoutError as BrowserTimeout

    origin = config["origin"]
    root = urlsplit(origin)
    started = None
    context = await browser.new_context(
        viewport={"width": 1280, "height": 800}, service_workers="block",
        extra_http_headers=run_headers(config, run_id),
    )
    try:
        async def route_request(route):
            destination = urlsplit(route.request.url)
            if (destination.scheme, destination.netloc) == (root.scheme, root.netloc) and route.request.method in ("GET", "HEAD"):
                await route.continue_()
            else:
                await route.abort()

        async def close_web_socket(route):
            await route.close(code=1008, reason="WebSocket is disabled for this run")

        await context.route("**/*", route_request)
        await context.route_web_socket("**/*", close_web_socket)
        page = await context.new_page()
        page.set_default_timeout(4500)
        await page.goto(origin + scenario["browser_path"], wait_until="domcontentloaded")
        await page.locator(scenario["click"]).wait_for(state="visible")
        if await page.locator(scenario["done"]).is_visible():
            return "error", None, None, None
        await page.evaluate("""({done, first, error, trigger}) => {
            const operation = {start: null, first: null, end: null, failed: false};
            window.pmOperation = operation;
            const visible = selector => {
                if (!selector) return false;
                const result = document.querySelector(selector);
                return result && result.getClientRects().length && getComputedStyle(result).visibility === "visible";
            };
            document.querySelector(trigger).addEventListener("click", () => {
                operation.start = performance.now();
                const frame = () => {
                    const now = performance.now();
                    if (operation.first === null && visible(first)) operation.first = now - operation.start;
                    if (visible(done) || visible(error)) {
                        operation.failed = visible(error);
                        requestAnimationFrame(() => {
                            operation.end = performance.now() - operation.start;
                            document.documentElement.dataset.pmMeasured = "yes";
                        });
                        return;
                    }
                    requestAnimationFrame(frame);
                };
                requestAnimationFrame(frame);
            }, {capture: true, once: true});
        }""", {"done": scenario["done"], "first": scenario.get("first"),
               "error": scenario.get("error"), "trigger": scenario["click"]})
        started = perf_counter()
        await page.locator(scenario["click"]).click()
        await page.locator("html[data-pm-measured=yes]").wait_for(state="attached")
        result = await page.evaluate("window.pmOperation")
        return ("error" if result["failed"] else "ok",
                round(result["end"], 2), result["first"], None)
    except BrowserTimeout:
        return "timeout", milliseconds(started) if started else None, None, None
    except Error:
        return "error", milliseconds(started) if started else None, None, None
    finally:
        await context.close()


async def exercise(run_id, config, stop):
    stop_at = monotonic() + config["seconds"]
    workers = config["workers"]
    if config["engine"] in ("http", "mixed"):
        asyncio.get_running_loop().set_default_executor(ThreadPoolExecutor(max_workers=workers))
    scenarios = config["scenarios"]
    count = {"http": 0, "browser": 0}
    sequence = 0
    browser = None
    playwright = None
    if config["engine"] != "http":
        from playwright.async_api import async_playwright

        playwright = await async_playwright().start()
        try:
            browser = await playwright.chromium.launch(channel=os.environ.get("PM_BROWSER_CHANNEL", "chrome"), timeout=10000)
        except BaseException:
            await playwright.stop()
            raise
        stop_at = monotonic() + config["seconds"]

    async def worker(engine, index, slots):
        nonlocal sequence
        capacity = HTTP_LIMIT if engine == "http" else BROWSER_LIMIT
        iteration = 0
        while not stop.is_set() and (monotonic() < stop_at or (config["mode"] == "burst" and iteration == 0)):
            if count[engine] >= capacity:
                return
            scenario = scenarios[(index + iteration * slots) % len(scenarios)]
            count[engine] += 1
            sequence += 1
            sample_sequence = sequence
            if engine == "http":
                result = await asyncio.to_thread(http_sample, config, scenario, run_id)
            else:
                result = await browser_sample(browser, config, scenario, run_id)
            save_sample(run_id, sample_sequence, engine, scenario["id"], *result)
            iteration += 1
            if config["mode"] == "burst":
                return
            try:
                await asyncio.wait_for(stop.wait(), timeout=0.02 if engine == "http" else 0.20)
            except asyncio.TimeoutError:
                pass

    async def launch(engine, slots):
        tasks = []
        for index in range(slots):
            if config["mode"] == "ramp" and index:
                try:
                    await asyncio.wait_for(stop.wait(), timeout=(config["seconds"] * .6) / slots)
                    break
                except asyncio.TimeoutError:
                    pass
            if stop.is_set():
                break
            tasks.append(asyncio.create_task(worker(engine, index, slots)))
        await asyncio.gather(*tasks)

    try:
        jobs = []
        if config["engine"] in ("http", "mixed"):
            jobs.append(launch("http", workers))
        if browser:
            jobs.append(launch("browser", 1 if config["engine"] == "mixed" else workers))
        await asyncio.gather(*jobs)
    finally:
        if browser:
            try:
                await browser.close()
            finally:
                await playwright.stop()

    reached_limit = any(count[engine] >= limit for engine, limit in
                        (("http", HTTP_LIMIT), ("browser", BROWSER_LIMIT)))
    return "サンプル上限に到達しました" if reached_limit else None


async def run(run_id, parent):
    stop = asyncio.Event()
    loop = asyncio.get_running_loop()
    loop.add_signal_handler(signal.SIGTERM, stop.set)
    loop.add_signal_handler(signal.SIGINT, stop.set)
    with connect() as db:
        row = db.execute("SELECT status,config FROM runs WHERE id=?", (run_id,)).fetchone()
    if row["status"] == "stopping":
        finish(run_id, "stopped")
        return
    config = json.loads(row["config"])

    async def watch():
        while not stop.is_set():
            if os.getppid() != parent:
                stop.set()
                return
            await asyncio.sleep(.2)

    watchdog = asyncio.create_task(watch())
    try:
        reason = await exercise(run_id, config, stop)
        finish(run_id, "stopped" if stop.is_set() else "completed", reason)
    except Exception as error:
        print(f"計測失敗 {run_id}: {type(error).__name__}: {error}", file=sys.stderr)
        finish(run_id, "failed", "計測を継続できませんでした。サービスログを確認してください")
    finally:
        watchdog.cancel()


if __name__ == "__main__":
    asyncio.run(run(sys.argv[1], int(sys.argv[2])))
