"""ローカル限定の Runner API。データは管理 DB と共有しない。"""
import hmac
import json
import os
import signal
import subprocess
import sys
import threading

from flask import Flask, abort, jsonify, request
from manager.storage import connect, finish, initialize, now

app = Flask(__name__)
TOKEN = os.environ['PM_RUNNER_TOKEN']
if len(TOKEN) < 32:
    raise RuntimeError('Runner 認証キーが短すぎます')
lock = threading.Lock()
processes = {}

@app.before_request
def authenticate():
    if not hmac.compare_digest(request.headers.get('Authorization', ''), 'Bearer ' + TOKEN):
        abort(401)

@app.post('/runs/<run_id>')
def start(run_id):
    if len(run_id) != 32 or any(c not in '0123456789abcdef' for c in run_id):
        abort(400)
    body = request.get_json()
    if not isinstance(body, dict) or not isinstance(body.get('config'), dict):
        abort(400)
    config = body['config']
    with lock:
        if processes:
            abort(409)
        with connect() as db:
            db.execute('INSERT INTO runs (id,status,created,config) VALUES (?,?,?,?)',
                       (run_id, 'running', now(), json.dumps(config, ensure_ascii=False)))
        env = os.environ.copy()
        env['PM_SAMPLE_KEY'] = body.get('sample_key', '')
        try:
            process = subprocess.Popen([sys.executable, '-m', 'manager.runner', run_id, str(os.getpid())],
                                       env=env, start_new_session=True)
        except OSError:
            finish(run_id, 'failed', 'Runnerを起動できませんでした')
            abort(500)
        processes[run_id] = process
        def reap():
            try:
                process.wait(timeout=min(int(config['seconds']), 60) + 22)
            except subprocess.TimeoutExpired:
                os.killpg(process.pid, signal.SIGKILL)
                process.wait()
                finish(run_id, 'failed', '実行期限に達しました')
            finally:
                finish(run_id, 'failed', 'Runnerが終了しました')
                with lock:
                    processes.pop(run_id, None)
        threading.Thread(target=reap, daemon=True).start()
    return jsonify(id=run_id), 201

@app.get('/runs/<run_id>')
def status(run_id):
    with connect() as db:
        row = db.execute('SELECT status,ended,reason FROM runs WHERE id=?', (run_id,)).fetchone()
        if row is None:
            abort(404)
        samples = [dict(s) for s in db.execute('SELECT * FROM samples WHERE run_id=? ORDER BY sequence', (run_id,))]
    return jsonify(**dict(row), samples=samples)

@app.post('/runs/<run_id>/stop')
def stop(run_id):
    with lock:
        process = processes.get(run_id)
        if process and process.poll() is None:
            with connect() as db:
                db.execute("UPDATE runs SET status='stopping',reason='管理画面から停止' WHERE id=? AND status='running'", (run_id,))
            try:
                os.killpg(process.pid, signal.SIGTERM)
            except ProcessLookupError:
                pass
    return jsonify(id=run_id)

if __name__ == '__main__':
    initialize()
    app.run(host='127.0.0.1', port=5202, threaded=True, use_reloader=False)
