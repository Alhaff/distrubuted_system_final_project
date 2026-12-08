#!/usr/bin/env python3
"""Покупка в кількох вагонах (S14a, варіант А): успіх, компенсація hold при гонці за місце, компенсація оплати.
CDP без Playwright. Аргументи: URL рейсу з &trip= і &cls=К, shell-команда, що займає місце 9 у вагоні 3 іншим
користувачем (виконується між вибором і "Забронювати"). Друга оплата в сценарії 3 підміняється в браузері на 402.
Скріншоти results/ui/multi-*.png. Змінює дані бронювання в запущеному стеку."""
import asyncio, json, subprocess, sys, time, urllib.request, base64
import websockets
URL = sys.argv[1]
chrome = subprocess.Popen(["google-chrome", "--headless=new", "--disable-gpu", "--no-first-run", "--remote-debugging-port=9336",
    "--user-data-dir=/tmp/claude-1000/s/951571336013/scratchpad/multi-profile", "--window-size=1500,1000", "about:blank"],
    stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
for _ in range(50):
    try: tabs = json.load(urllib.request.urlopen("http://127.0.0.1:9336/json")); break
    except Exception: time.sleep(0.2)
ws_url = [t for t in tabs if t["type"] == "page"][0]["webSocketDebuggerUrl"]
async def main():
    async with websockets.connect(ws_url, max_size=50_000_000) as ws:
        n = 0; errors = []
        async def cmd(method, **p):
            nonlocal n; n += 1; my = n
            await ws.send(json.dumps({"id": my, "method": method, "params": p}))
            while True:
                m = json.loads(await ws.recv())
                if m.get("method") == "Runtime.exceptionThrown": errors.append(str(m["params"]["exceptionDetails"])[:300])
                if m.get("id") == my: return m.get("result", m)
        async def js(e):
            r = await cmd("Runtime.evaluate", expression=e, awaitPromise=True, returnByValue=True)
            return r.get("result", {}).get("value")
        S = asyncio.sleep
        await cmd("Runtime.enable")
        await cmd("Page.navigate", url=URL.split("#")[0]); await S(1)
        await js("localStorage.setItem('uz.tech', '1')")
        await cmd("Page.navigate", url=URL); await S(1); await cmd("Page.reload"); await S(5)
        clk = "(w, n) => [...document.querySelectorAll('.wagon-card')][w].querySelectorAll('button.s').forEach(b => { if (b.textContent === String(n)) b.click(); })"
        fill = "document.querySelectorAll('#checkout input').forEach((i, k) => { if (!i.value) i.value = 'Тест ' + k }); "
        log = "[...document.querySelectorAll('#t-log li')].slice(0, 8).map(l => l.innerText.replace(/\\n/g, ' ')).join('\\n    ')"
        async def pick_and_hold(picks):
            for w, s in picks: await js(f"({clk})({w}, {s})")
            bar = await js("document.querySelector('#selbar').innerText.replace(/\\n/g, ' ')")
            await js("document.querySelector('#selbar button').click()"); await S(0.5)
            await js(fill + "document.querySelector('#btn-hold').click()"); await S(4)
            return bar
        # 1: успіх у двох вагонах
        print("1 вибір:", await pick_and_hold([(0, 1), (1, 1)]))
        print("  після hold:", await js("document.querySelector('#checkout').innerText.replace(/\\n+/g, ' | ')"))
        await js("document.querySelector('#btn-pay').click()"); await S(5)
        print("  після оплати:", await js("document.querySelector('#checkout').innerText.replace(/\\n+/g, ' | ')"))
        r = await cmd("Page.captureScreenshot", format="png"); open("results/ui/multi-1-paid.png", "wb").write(base64.b64decode(r["data"]))
        # 2: компенсація hold (вагон 3 місце 5 уже чуже)
        await js("[...document.querySelectorAll('#checkout button')].find(b => b.textContent === 'Купити ще').click()"); await S(3)
        # гонка: вибрати місця, потім інший користувач займає місце 9 у вагоні 3, потім "Забронювати"
        for w, x in [(0, 3), (1, 9)]: await js(f"({clk})({w}, {x})")
        await js("document.querySelector('#selbar button').click()"); await S(0.5)
        print("2 чужий hold вагон 3 місце 9:", subprocess.run(["bash", "-c", sys.argv[2]], capture_output=True, text=True).stdout.strip())
        await js(fill + "document.querySelector('#btn-hold').click()"); await S(4)
        print("  повідомлення:", await js("document.querySelector('#co-msg').innerText"))
        print("  журнал:\n    " + await js(log))
        r = await cmd("Page.captureScreenshot", format="png"); open("results/ui/multi-2-compensated.png", "wb").write(base64.b64decode(r["data"]))
        # 3: компенсація оплати (друга оплата 402 підмінена в браузері)
        await js("window.__pays = 0; const f0 = window.fetch; window.fetch = (u, o) => (String(u).endsWith('/pay') && ++window.__pays === 2) ? Promise.resolve(new Response(JSON.stringify({code: 'PAYMENT_FAILED', message: 'test'}), {status: 402, headers: {'X-Served-DC': 'test'}})) : f0(u, o)")
        await js("window.B && 0"); 
        await js("B.group = null; clearSel(); renderSel(); document.querySelector('#checkout').hidden = true"); await S(0.5)
        print("3 вибір:", await pick_and_hold([(0, 7), (1, 7)]))
        await js("document.querySelector('#btn-pay').click()"); await S(6)
        print("  повідомлення:", await js("document.querySelector('#co-msg').innerText"))
        print("  журнал:\n    " + await js(log))
        print("errors:", errors)
asyncio.run(main()); chrome.terminate()
