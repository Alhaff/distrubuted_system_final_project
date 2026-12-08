#!/usr/bin/env python3
"""Прохід пасажирської сторінки (ui/index.html) кліками через Chrome DevTools Protocol, без Playwright/Puppeteer.
Вибір місць 9 і 11 у першому вагоні, hold, оплата, друге бронювання (місце 13), "Мої квитки", скасування,
повернення одного квитка. Скріншоти results/ui/flow-*.png. Змінює дані бронювання в запущеному стеку.

    .venv/bin/python tools/ui_flow.py "http://localhost:18080/ui/#/?from=KYIV&to=LVIV&date=YYYY-MM-DD&trip=ID&cls=К" /tmp/профіль
"""
import asyncio, base64, json, subprocess, sys, time, urllib.request
import websockets

URL, PROFILE = sys.argv[1], sys.argv[2]
chrome = subprocess.Popen(["google-chrome", "--headless=new", "--disable-gpu", "--no-first-run",
                           "--remote-debugging-port=9333", f"--user-data-dir={PROFILE}", "--window-size=1280,1100",
                           "about:blank"], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
for _ in range(50):
    try:
        tabs = json.load(urllib.request.urlopen("http://127.0.0.1:9333/json"))
        break
    except Exception:
        time.sleep(0.2)
ws_url = [t for t in tabs if t["type"] == "page"][0]["webSocketDebuggerUrl"]


async def main():
    async with websockets.connect(ws_url, max_size=50_000_000) as ws:
        n = 0

        async def cmd(method, **params):
            nonlocal n
            n += 1
            my = n
            await ws.send(json.dumps({"id": my, "method": method, "params": params}))
            while True:
                m = json.loads(await ws.recv())
                if m.get("id") == my:
                    return m.get("result", m)

        async def js(expr):
            r = await cmd("Runtime.evaluate", expression=expr, awaitPromise=True, returnByValue=True)
            return r.get("result", {}).get("value", r)

        async def shot(name):
            r = await cmd("Page.captureScreenshot", format="png")
            open(f"results/ui/{name}.png", "wb").write(base64.b64decode(r["data"]))

        sleep = asyncio.sleep
        await cmd("Page.navigate", url=URL)
        await sleep(4)
        await js("window.confirm = () => true")
        clk = ("(w, n) => [...document.querySelectorAll('.wagon-card')][w].querySelectorAll('button.s')"
               ".forEach(b => { if (b.textContent === String(n)) b.click(); })")
        print("1 вибір:", await js(f"({clk})(0, 9); ({clk})(0, 11); document.querySelector('#selbar').innerText"))
        await js("document.querySelector('#selbar button').click()")
        await sleep(0.5)
        await js("document.querySelectorAll('#checkout input').forEach((i, k) => { if (!i.value) i.value = 'Тестовий Пасажир ' + k }); document.querySelector('#btn-hold').click()")
        await sleep(4)
        print("2 hold:", await js("document.querySelector('#checkout').innerText"))
        await shot("flow-1-hold")
        await js("document.querySelector('#btn-pay').click()")
        await sleep(4)
        print("3 оплата:", await js("document.querySelector('#checkout').innerText"))
        await shot("flow-2-paid")
        # друге бронювання, щоб скасувати його з "Моїх квитків"
        await js("[...document.querySelectorAll('#checkout button')].find(b => b.textContent === 'Купити ще').click()")
        await sleep(3)
        await js(f"({clk})(0, 13)")
        await js("document.querySelector('#selbar button').click()")
        await sleep(0.5)
        await js("document.querySelectorAll('#checkout input').forEach((i, k) => { if (!i.value) i.value = 'Тестовий Пасажир ' + k }); document.querySelector('#btn-hold').click()")
        await sleep(4)
        print("4 hold 2:", await js("document.querySelector('#checkout').innerText.split('\\n').slice(0, 2).join(' | ')"))
        await js("location.hash = '#/mine'")
        await sleep(4)
        print("5 мої:", await js("document.querySelector('#mine').innerText"))
        await shot("flow-3-mine")
        await js("[...document.querySelectorAll('#mine button')].find(b => b.textContent === 'Скасувати бронювання').click()")
        await sleep(4)
        await js("[...document.querySelectorAll('#mine button')].find(b => b.textContent === 'Повернути').click()")
        await sleep(4)
        print("6 після скасування і повернення:", await js("document.querySelector('#mine').innerText"))
        await shot("flow-4-mine-after")

try:
    asyncio.run(main())
finally:
    chrome.terminate()
