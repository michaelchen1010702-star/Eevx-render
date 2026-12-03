#!/usr/bin/env python3
"""
Eevx Local Self-Hosted Server
Zero external dependencies (Python 3 stdlib + SQLite).
Provides local/LAN/Tailscale preset sync, route storage, remote command queue,
webhook relay, research JSON endpoints, and a yellow-themed web control panel.
"""
import json
import os
import sqlite3
import urllib.request
from datetime import datetime, timezone
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from urllib.parse import urlparse

PORT = int(os.environ.get("PORT", os.environ.get("EEVX_PORT", "8787")))
HOST = os.environ.get("EEVX_HOST", "0.0.0.0")
BASE_DIR = os.path.dirname(os.path.abspath(__file__))
DB_PATH = os.environ.get("EEVX_DB", os.path.join(BASE_DIR, "eevx_local.db"))
DATA_DIR = os.path.join(BASE_DIR, "data")


def init_db():
    conn = sqlite3.connect(DB_PATH)
    conn.execute("""
        CREATE TABLE IF NOT EXISTS presets (
            name TEXT PRIMARY KEY,
            config_json TEXT NOT NULL,
            updated_at TEXT NOT NULL
        )
    """)
    conn.execute("""
        CREATE TABLE IF NOT EXISTS routes (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            name TEXT NOT NULL,
            waypoints TEXT NOT NULL,
            created_at TEXT NOT NULL
        )
    """)
    conn.execute("""
        CREATE TABLE IF NOT EXISTS commands (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            command TEXT NOT NULL,
            payload_json TEXT NOT NULL,
            status TEXT NOT NULL DEFAULT 'pending',
            created_at TEXT NOT NULL
        )
    """)
    conn.execute("""
        CREATE TABLE IF NOT EXISTS webhook_logs (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            target_url TEXT NOT NULL,
            payload_json TEXT NOT NULL,
            status_code INTEGER,
            created_at TEXT NOT NULL
        )
    """)
    conn.commit()
    conn.close()


DASHBOARD_HTML = """<!doctype html>
<html lang="en">
<head>
<meta charset="utf-8" />
<meta name="viewport" content="width=device-width,initial-scale=1" />
<title>Eevx Local Server</title>
<style>
  :root {
    --bg: #121008; --raised: #1c180d; --border: #4a4022;
    --primary: #f5d04c; --on-primary: #332600; --text: #faf6e6; --muted: #c7be9e;
  }
  * { box-sizing: border-box; font-family: system-ui, -apple-system, sans-serif; }
  body { margin: 0; background: var(--bg); color: var(--text); padding: 20px; }
  h1 { color: var(--primary); margin-top: 0; }
  .grid { display: grid; gap: 16px; grid-template-columns: repeat(auto-fit, minmax(300px, 1fr)); }
  .card { background: var(--raised); border: 1px solid var(--border); border-radius: 12px; padding: 16px; }
  h2 { color: var(--primary); font-size: 1.05rem; margin-top: 0; }
  input, textarea, button { width: 100%; margin-top: 8px; padding: 10px; border-radius: 8px; border: 1px solid var(--border); background: #262112; color: var(--text); }
  button { background: var(--primary); color: var(--on-primary); font-weight: 700; cursor: pointer; border: none; }
  pre { background: #0e0c06; padding: 10px; border-radius: 8px; overflow: auto; max-height: 220px; color: var(--muted); font-size: 12px; }
</style>
</head>
<body>
  <h1>Eevx Local Server</h1>
  <div class="grid">
    <div class="card">
      <h2>Saved Presets</h2>
      <button onclick="loadPresets()">Refresh Presets</button>
      <pre id="presetsOut">Loading...</pre>
    </div>
    <div class="card">
      <h2>Add Route</h2>
      <input id="routeName" placeholder="Route name (e.g. Taipei Loop)" />
      <textarea id="routeWaypoints" rows="3" placeholder="25.0330,121.5654;25.0345,121.5670"></textarea>
      <button onclick="addRoute()">Save Route</button>
      <pre id="routesOut">Loading...</pre>
    </div>
    <div class="card">
      <h2>Remote Command Queue</h2>
      <input id="cmdName" placeholder="Command (e.g. START_MOCK, STOP_MOCK)" />
      <button onclick="sendCmd()">Queue Command</button>
      <pre id="cmdsOut">Loading...</pre>
    </div>
  </div>
<script>
async function api(path, opts) {
  const r = await fetch(path, opts);
  return r.json();
}
async function loadPresets() {
  document.getElementById('presetsOut').textContent = JSON.stringify(await api('/api/presets'), null, 2);
}
async function loadRoutes() {
  document.getElementById('routesOut').textContent = JSON.stringify(await api('/api/routes'), null, 2);
}
async function loadCmds() {
  document.getElementById('cmdsOut').textContent = JSON.stringify(await api('/api/commands'), null, 2);
}
async function addRoute() {
  await api('/api/routes', {
    method: 'POST',
    headers: {'Content-Type': 'application/json'},
    body: JSON.stringify({
      name: document.getElementById('routeName').value || 'Route',
      waypoints: document.getElementById('routeWaypoints').value
    })
  });
  loadRoutes();
}
async function sendCmd() {
  await api('/api/commands', {
    method: 'POST',
    headers: {'Content-Type': 'application/json'},
    body: JSON.stringify({
      command: document.getElementById('cmdName').value || 'PING',
      payload: {}
    })
  });
  loadCmds();
}
loadPresets(); loadRoutes(); loadCmds();
</script>
</body>
</html>
"""


class Handler(BaseHTTPRequestHandler):
    def _send_json(self, code, obj):
        body = json.dumps(obj).encode("utf-8")
        self.send_response(code)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(body)))
        self.send_header("Access-Control-Allow-Origin", "*")
        self.end_headers()
        self.wfile.write(body)

    def _read_json(self):
        length = int(self.headers.get("Content-Length", "0"))
        raw = self.rfile.read(length) if length > 0 else b"{}"
        return json.loads(raw.decode("utf-8"))

    def do_OPTIONS(self):
        self.send_response(204)
        self.send_header("Access-Control-Allow-Origin", "*")
        self.send_header("Access-Control-Allow-Methods", "GET,POST,PUT,DELETE,OPTIONS")
        self.send_header("Access-Control-Allow-Headers", "Content-Type")
        self.end_headers()

    def do_GET(self):
        path = urlparse(self.path).path
        if path == "/":
            body = DASHBOARD_HTML.encode("utf-8")
            self.send_response(200)
            self.send_header("Content-Type", "text/html; charset=utf-8")
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)
            return

        if path == "/health":
            self._send_json(200, {"status": "ok", "mode": "self-hosted"})
            return

        conn = sqlite3.connect(DB_PATH)
        conn.row_factory = sqlite3.Row
        if path == "/api/presets":
            rows = [dict(r) for r in conn.execute("SELECT name, config_json, updated_at FROM presets")]
            for r in rows:
                r["config"] = json.loads(r.pop("config_json"))
            conn.close()
            self._send_json(200, {"presets": rows})
            return

        if path == "/api/routes":
            rows = [dict(r) for r in conn.execute("SELECT id, name, waypoints, created_at FROM routes ORDER BY id DESC")]
            conn.close()
            self._send_json(200, {"routes": rows})
            return

        if path == "/api/commands":
            rows = [dict(r) for r in conn.execute("SELECT id, command, payload_json, status, created_at FROM commands ORDER BY id DESC LIMIT 50")]
            conn.close()
            self._send_json(200, {"commands": rows})
            return

        conn.close()
        if path == "/api/research/field":
            with open(os.path.join(DATA_DIR, "field-research.json"), "r", encoding="utf-8") as f:
                self._send_json(200, json.load(f))
            return

        if path == "/api/research/events":
            with open(os.path.join(DATA_DIR, "event-research.json"), "r", encoding="utf-8") as f:
                self._send_json(200, json.load(f))
            return

        self._send_json(404, {"error": "not_found"})

    def do_PUT(self):
        path = urlparse(self.path).path
        now = datetime.now(timezone.utc).isoformat()
        if path == "/api/presets":
            data = self._read_json()
            name = data.get("name", "default")
            cfg = json.dumps(data.get("config", {}))
            conn = sqlite3.connect(DB_PATH)
            conn.execute(
                "INSERT INTO presets(name, config_json, updated_at) VALUES(?,?,?) "
                "ON CONFLICT(name) DO UPDATE SET config_json=excluded.config_json, updated_at=excluded.updated_at",
                (name, cfg, now),
            )
            conn.commit()
            conn.close()
            self._send_json(200, {"saved": name, "updated_at": now})
            return
        self._send_json(404, {"error": "not_found"})

    def do_POST(self):
        path = urlparse(self.path).path
        now = datetime.now(timezone.utc).isoformat()
        data = self._read_json()
        conn = sqlite3.connect(DB_PATH)
        if path == "/api/routes":
            conn.execute(
                "INSERT INTO routes(name, waypoints, created_at) VALUES(?,?,?)",
                (data.get("name", "Route"), data.get("waypoints", ""), now),
            )
            conn.commit()
            conn.close()
            self._send_json(201, {"status": "created"})
            return

        if path == "/api/commands":
            conn.execute(
                "INSERT INTO commands(command, payload_json, status, created_at) VALUES(?,?,?,?)",
                (data.get("command", "PING"), json.dumps(data.get("payload", {})), "pending", now),
            )
            conn.commit()
            conn.close()
            self._send_json(201, {"status": "queued"})
            return

        if path == "/api/webhooks/relay":
            target = data.get("target_url", "")
            payload = data.get("payload", {})
            code = 0
            if target.startswith("http://") or target.startswith("https://"):
                req = urllib.request.Request(
                    target,
                    data=json.dumps(payload).encode("utf-8"),
                    headers={"Content-Type": "application/json"},
                    method="POST",
                )
                try:
                    with urllib.request.urlopen(req, timeout=5) as resp:
                        code = resp.status
                except Exception:
                    code = 502
            conn.execute(
                "INSERT INTO webhook_logs(target_url, payload_json, status_code, created_at) VALUES(?,?,?,?)",
                (target, json.dumps(payload), code, now),
            )
            conn.commit()
            conn.close()
            self._send_json(200, {"relayed": True, "status_code": code})
            return

        conn.close()
        self._send_json(404, {"error": "not_found"})


if __name__ == "__main__":
    init_db()
    srv = ThreadingHTTPServer((HOST, PORT), Handler)
    print(f"Eevx Local Server listening on http://{HOST}:{PORT}")
    srv.serve_forever()
