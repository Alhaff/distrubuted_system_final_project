"""Знімки панелей Grafana (d-solo дашборду uz-main) за вікнами прогонів для звіту і презентації.

    .venv/bin/python tools/grafana_shots.py http://<grafana> report/img/grafana report/img/grafana/shots.json

shots.json: [{"name", "panel" (id панелі), "from", "to" (мс)}]. Потрібні google-chrome і websockets.
"""
import asyncio, base64, json, subprocess, sys, time, urllib.request, pathlib
import websockets
BASE, OUT, SHOTS = sys.argv[1], pathlib.Path(sys.argv[2]), json.load(open(sys.argv[3]))
W, H = 1100, 420
port = 9336
chrome = subprocess.Popen(["google-chrome", "--headless=new", "--disable-gpu", "--no-first-run", f"--remote-debugging-port={port}",
                           f"--user-data-dir={OUT}/_gprof", f"--window-size={W},{H}", "about:blank"],
                          stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
for _ in range(50):
    try:
        tabs = json.load(urllib.request.urlopen(f"http://127.0.0.1:{port}/json")); break
    except Exception: time.sleep(0.2)
ws_url = [t for t in tabs if t["type"] == "page"][0]["webSocketDebuggerUrl"]
async def main():
    async with websockets.connect(ws_url, max_size=100_000_000) as ws:
        n = 0
        async def cmd(m, **p):
            nonlocal n; n += 1; await ws.send(json.dumps({"id": n, "method": m, "params": p}))
            while True:
                r = json.loads(await ws.recv())
                if r.get("id") == n: return r.get("result", {})
        await cmd("Page.enable")
        await cmd("Emulation.setDeviceMetricsOverride", width=W, height=H, deviceScaleFactor=1.5, mobile=False)
        for s in SHOTS:
            url = (f"{BASE}/d-solo/uz-main/uz?orgId=1&panelId={s['panel']}&from={s['from']}&to={s['to']}"
                   f"&theme=light&timezone=browser&var-dc=$__all")
            await cmd("Page.navigate", url=url); await asyncio.sleep(s.get("wait", 7))
            shot = await cmd("Page.captureScreenshot", format="png")
            (OUT / f"{s['name']}.png").write_bytes(base64.b64decode(shot["data"]))
            print(s["name"], flush=True)
asyncio.run(main()); chrome.terminate()
