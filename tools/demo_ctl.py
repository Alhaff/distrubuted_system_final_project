#!/usr/bin/env python3
"""Демо-контролер для кнопок "відрізати DC" у панелі "Під капотом".

    python3 tools/demo_ctl.py [--port 48090]

Слухає лише 127.0.0.1. Сторінку відкриваємо через вхід на ноутбуці (tools/demo_entry.sh), який проксіює
/ctl/ сюди, тож це одне джерело (origin) зі сторінкою. Кожна дія запускає tools/demo_dc.sh cut|heal <dc>,
рядки "крок: ..." з його виводу йдуть у журнал панелі.
    GET  /ctl/state           {"dcs": {"dc-a": "up"|"cut"}, "cuttable": [...], "job": {...} | null}
    POST /ctl/cut/<dc>        409, якщо інша дія ще йде
    POST /ctl/heal/<dc>
POST вимагає заголовок X-Demo-Ctl: 1: проста форма з чужого сайту його не надішле (CSRF).
"""
import argparse
import json
import os
import subprocess
import threading
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
SCRIPT = os.path.join(ROOT, "tools", "demo_dc.sh")
CUTTABLE = ["dc-a", "dc-b"]
LOCK = threading.Lock()
STATE = {"dcs": {}, "job": None}


def refresh_dcs():
    out = subprocess.run([SCRIPT, "state"], capture_output=True, text=True, timeout=120).stdout
    dcs = dict(line.split() for line in out.splitlines() if len(line.split()) == 2)
    with LOCK:
        STATE["dcs"] = dcs


def run_job(cmd, dc):
    job = STATE["job"]
    proc = subprocess.Popen([SCRIPT, cmd, dc], stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True)
    for line in proc.stdout:
        line = line.rstrip()
        if line.startswith("крок: "):
            with LOCK:
                job["steps"].append({"t": round(time.time() - job["started"], 1), "text": line[6:]})
    rc = proc.wait()
    refresh_dcs()   # до "running": False, щоб панель не побачила старий стан DC
    with LOCK:
        job["rc"], job["running"] = rc, False
        if rc:
            job["steps"].append({"t": round(time.time() - job["started"], 1), "text": f"помилка, код {rc} (логи в ~/.cache/uz-demo)"})


class Handler(BaseHTTPRequestHandler):
    def send(self, code, body):
        data = json.dumps(body, ensure_ascii=False).encode()
        self.send_response(code)
        self.send_header("Content-Type", "application/json; charset=utf-8")
        self.send_header("Cache-Control", "no-store")
        self.send_header("Content-Length", str(len(data)))
        self.end_headers()
        self.wfile.write(data)

    def do_GET(self):
        if self.path != "/ctl/state":
            return self.send(404, {"code": "NOT_FOUND"})
        with LOCK:
            self.send(200, {**STATE, "cuttable": CUTTABLE})

    def do_POST(self):
        parts = self.path.strip("/").split("/")
        if self.headers.get("X-Demo-Ctl") != "1":
            return self.send(403, {"code": "FORBIDDEN", "message": "потрібен заголовок X-Demo-Ctl"})
        if len(parts) != 3 or parts[0] != "ctl" or parts[1] not in ("cut", "heal") or parts[2] not in CUTTABLE:
            return self.send(404, {"code": "NOT_FOUND"})
        cmd, dc = parts[1], parts[2]
        with LOCK:
            if STATE["job"] and STATE["job"]["running"]:
                return self.send(409, {"code": "BUSY", "message": "попередня дія ще триває"})
            STATE["job"] = {"cmd": cmd, "dc": dc, "running": True, "rc": None, "started": time.time(), "steps": []}
            if cmd == "cut":
                STATE["dcs"][dc] = "cut"
        threading.Thread(target=run_job, args=(cmd, dc), daemon=True).start()
        self.send(202, {"accepted": True})

    def log_message(self, fmt, *args):
        if not self.path.startswith("/ctl/state"):
            super().log_message(fmt, *args)


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--port", type=int, default=48090)
    a = ap.parse_args()
    refresh_dcs()
    print(f"demo_ctl: 127.0.0.1:{a.port}, стан {STATE['dcs']}", flush=True)
    ThreadingHTTPServer(("127.0.0.1", a.port), Handler).serve_forever()


if __name__ == "__main__":
    main()
