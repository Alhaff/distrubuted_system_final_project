#!/usr/bin/env python3
"""Дублі hold за логом load/hold.js (E3, E4): одне місце в двох hold одночасно.

    tools/hold_dups.py results/E3/<точка>/k6.log

Рядок: HOLD trip wagon seats(1-2) hold_id expires_at_ms t_start_ms t_end_ms (час клієнта, один хост з
сервером). Hold B вважаємо дублем до A на тому самому місці, якщо B точно створено після A (t_start_B > t_end_A)
і точно до кінця A (t_end_B < expires_at_A - MARGIN_MS). Серверний час створення B лежить у [t_start_B, t_end_B],
тож це консервативна перевірка: справжнє перекриття, яке потрапляє в межі похибки, не рахується.
"""
import sys
from collections import defaultdict

MARGIN_MS = 200


def main(path):
    by_seat = defaultdict(list)
    n = 0
    for line in open(path, encoding="utf-8", errors="replace"):
        i = line.find("HOLD ")
        if i < 0:
            continue
        p = line[i:].split()
        if len(p) < 8:
            continue
        _, trip, wagon, seats, hold_id, exp, t0, t1 = p[:8]
        t1 = t1.rstrip('"')
        n += 1
        for s in seats.split("-"):
            by_seat[(trip, wagon, s)].append((int(t0), int(t1), int(exp), hold_id))
    dups = []
    for k, hs in by_seat.items():
        hs.sort()
        for i, a in enumerate(hs):
            for b in hs[i + 1:]:
                if b[0] > a[2]:
                    break
                if b[0] > a[1] and b[1] < a[2] - MARGIN_MS:
                    dups.append((k, a[3], b[3]))
    print(f"hold_dups: holds={n} seats={len(by_seat)} dups={len(dups)}")
    for d in dups[:5]:
        print(f"  {d}")
    return 1 if dups else 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1]))
