#!/usr/bin/env python3
"""Станції й маршрути поїздів України з OpenStreetMap для seed (дані © OpenStreetMap contributors, ODbL).

Запускається рідко, вручну; результат комітиться, тож seed не ходить у мережу і лишається детермінованим.

    tools/osm_export.py --fetch            # завантажити з Overpass у data/osm/raw/ (не комітиться) і перетворити
    tools/osm_export.py                    # лише перетворити вже завантажене

Вихід:
  data/osm/stations.json  [{code, name, lat, lon, osm_id}] - railway=station без метро, легкого метро, фунікулера
  data/osm/routes.json    [{osm_id, ref, name, passenger, stations: [code, ...]}] - route=train, зупинки
                           прив'язані до станцій (за назвою, інакше найближча станція в межах 1.5 км)
  ui/stations.json        [[code, name, main], ...] - підказки пошуку в UI (main = 1 для 50 головних, вони першими в порядку KEEP)

Коди: 50 станцій, які вже були в seed (KYIV, LVIV, ...), зберігають свій код; решта = транслітерація
назви за паспортною системою КМУ 2010, великими літерами, не літери і цифри замінено на "_".
"""
import argparse
import json
import math
import sys
import time
import urllib.parse
import urllib.request
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
RAW = ROOT / "data" / "osm" / "raw"
OUT = ROOT / "data" / "osm"
OVERPASS = "https://overpass-api.de/api/interpreter"
AREA = 'area["ISO3166-1"="UA"][admin_level=2]->.ua;'
QUERIES = {
    "stations.json": AREA + '(node["railway"~"^(station|halt)$"](area.ua);rel["route"="train"](area.ua););out body;',
    "stops.json": AREA + 'rel["route"="train"](area.ua);node(r);out body;',
}

# Код seed -> назва станції в OSM (name:uk), якщо назви seed і OSM різні
KEEP = {
    "KYIV": "Київ-Пасажирський", "LVIV": "Львів-Головний", "ODESA": "Одеса-Головна",
    "KHARKIV": "Харків-Пасажирський", "DNIPRO": "Дніпро-Головний", "ZAPORIZHZHIA": "Запоріжжя 1",
    "VINNYTSIA": "Вінниця", "KHMELNYTSKYI": "Хмельницький", "TERNOPIL": "Тернопіль",
    "IVANO_FRANKIVSK": "Івано-Франківськ", "UZHHOROD": "Ужгород", "CHERNIVTSI": "Чернівці",
    "RIVNE": "Рівне", "LUTSK": "Луцьк", "ZHYTOMYR": "Житомир", "CHERNIHIV": "Чернігів", "SUMY": "Суми",
    "POLTAVA": "Полтава-Київська", "KREMENCHUK": "Кременчук", "CHERKASY": "Черкаси",
    "KROPYVNYTSKYI": "Кропивницький", "MYKOLAIV": "Миколаїв", "KHERSON": "Херсон",
    "KRYVYI_RIH": "Кривий Ріг-Головний", "KAMIANSKE": "Кам'янське", "NIKOPOL": "Нікополь",
    "MUKACHEVO": "Мукачево", "KOLOMYIA": "Коломия", "DROHOBYCH": "Дрогобич", "STRYI": "Стрий",
    "KOVEL": "Ковель-Пасажирський", "SARNY": "Сарни", "KOROSTEN": "Коростень", "BERDYCHIV": "Бердичів",
    "KOZIATYN": "Козятин 1", "FASTIV": "Фастів 1", "BILA_TSERKVA": "Біла Церква", "UMAN": "Умань",
    "ZHMERYNKA": "Жмеринка", "PODILSK": "Подільськ", "KONOTOP": "Конотоп", "NIZHYN": "Ніжин",
    "PRYLUKY": "Прилуки", "LUBNY": "Лубни", "MYRHOROD": "Миргород", "LOZOVA": "Лозова",
    "PAVLOHRAD": "Павлоград 1", "IZIUM": "Ізюм", "KUPIANSK": "Куп'янськ-Вузловий", "SHEPETIVKA": "Шепетівка",
}

KEEP_ORDER = {c: i for i, c in enumerate(KEEP)}   # головні станції в підказках за значущістю

TR = {"а": "a", "б": "b", "в": "v", "г": "h", "ґ": "g", "д": "d", "е": "e", "є": "ie", "ж": "zh", "з": "z",
      "и": "y", "і": "i", "ї": "i", "й": "i", "к": "k", "л": "l", "м": "m", "н": "n", "о": "o", "п": "p",
      "р": "r", "с": "s", "т": "t", "у": "u", "ф": "f", "х": "kh", "ц": "ts", "ч": "ch", "ш": "sh",
      "щ": "shch", "ь": "", "ю": "iu", "я": "ia", "ы": "y", "э": "e", "ё": "io", "ъ": ""}
TR_FIRST = {"є": "ye", "ї": "yi", "й": "y", "ю": "yu", "я": "ya"}   # на початку слова
APOS = "'’ʼ`"


def norm(name: str) -> str:
    """Порівняння назв: апострофи, латинська i в кириличних назвах (трапляється в OSM), регістр."""
    s = name.lower().replace("i", "і")
    for a in APOS:
        s = s.replace(a, "'")
    return s


def translit(name: str) -> str:
    out, prev = [], ""
    for ch in name.lower().replace("i", "і"):
        if ch in APOS:
            continue
        if ch in TR:
            word_start = not prev or not (prev in TR or (prev.isascii() and prev.isalnum()))
            if ch == "г" and prev == "з":
                out.append("gh")                  # КМУ 2010: зг = zgh
            else:
                out.append(TR_FIRST.get(ch, TR[ch]) if word_start else TR[ch])
        elif ch.isascii() and ch.isalnum():
            out.append(ch)
        else:
            out.append("_")
        prev = ch
    code = "".join(out).upper()
    while "__" in code:
        code = code.replace("__", "_")
    return code.strip("_") or "STATION"


def km(a_lat, a_lon, b_lat, b_lon) -> float:
    p = math.pi / 180
    h = (math.sin((b_lat - a_lat) * p / 2) ** 2
         + math.cos(a_lat * p) * math.cos(b_lat * p) * math.sin((b_lon - a_lon) * p / 2) ** 2)
    return 12742 * math.asin(math.sqrt(h))


def fetch():
    RAW.mkdir(parents=True, exist_ok=True)
    for fname, q in QUERIES.items():
        for i in range(6):
            req = urllib.request.Request(OVERPASS, data=urllib.parse.urlencode({"data": "[out:json][timeout:280];" + q}).encode(),
                                         headers={"User-Agent": "uz-booking-student-project"})
            try:
                with urllib.request.urlopen(req, timeout=320) as r:
                    body = r.read()
                json.loads(body)
                (RAW / fname).write_bytes(body)
                print(f"{fname}: {len(body)} байт")
                break
            except Exception as e:   # 429 / 502 / 504 у години пік Overpass
                wait = 20 * 2 ** i
                print(f"{fname}: {e}, повтор через {wait} с", file=sys.stderr)
                time.sleep(wait)
        else:
            sys.exit(f"{fname}: Overpass недоступний")


def name_of(tags: dict) -> str:
    return tags.get("name:uk") or tags.get("name") or ""


def build():
    elems = json.loads((RAW / "stations.json").read_text())["elements"]
    stops = {e["id"]: e for e in json.loads((RAW / "stops.json").read_text())["elements"]}
    nodes = [e for e in elems if e["type"] == "node"
             and e["tags"].get("railway") == "station"
             and e["tags"].get("station") not in ("subway", "light_rail", "funicular", "monorail")
             and name_of(e["tags"])]
    nodes.sort(key=lambda e: e["id"])

    # коди: спершу 50 збережених (за назвою), далі транслітерація; дублікати _2, _3 за порядком osm id
    by_name = {}
    for e in nodes:
        by_name.setdefault(norm(name_of(e["tags"])), []).append(e)
    code_of = {}
    for code, nm in KEEP.items():
        cands = by_name.get(norm(nm), [])
        if not cands:
            sys.exit(f"{code}: станції '{nm}' немає в OSM, онови KEEP")
        code_of[cands[0]["id"]] = code
    used = set(code_of.values())
    for e in nodes:
        if e["id"] in code_of:
            continue
        base = translit(name_of(e["tags"]))
        code, n = base, 2
        while code in used:
            code, n = f"{base}_{n}", n + 1
        used.add(code)
        code_of[e["id"]] = code
    stations = [{"code": code_of[e["id"]], "name": name_of(e["tags"]),
                 "lat": round(e["lat"], 5), "lon": round(e["lon"], 5), "osm_id": e["id"]} for e in nodes]

    # зупинки маршрутів: вузол станції напряму, інакше станція з тією ж назвою поруч, інакше найближча < 1.5 км
    st_by_id = {e["id"]: e for e in nodes}

    def station_for(ref: int):
        if ref in st_by_id:
            return code_of[ref]
        s = stops.get(ref)
        if not s or "lat" not in s:
            return None
        nm = norm(name_of(s.get("tags", {})))
        best = None
        for e in nodes:
            d = km(s["lat"], s["lon"], e["lat"], e["lon"])
            if d > 1.5:
                continue
            score = d - (10 if nm and norm(name_of(e["tags"])) == nm else 0)
            if best is None or score < best[0]:
                best = (score, e["id"])
        return code_of[best[1]] if best else None

    routes = []
    for r in sorted((e for e in elems if e["type"] == "relation"), key=lambda e: e["id"]):
        seq = []
        for m in r["members"]:
            if m["type"] != "node" or not m["role"].startswith("stop"):
                continue
            c = station_for(m["ref"])
            if c and (not seq or seq[-1] != c):
                seq.append(c)
        if len(seq) >= 2 and seq[0] != seq[-1]:
            t = r["tags"]
            routes.append({"osm_id": r["id"], "ref": t.get("ref", ""), "name": t.get("name:uk") or t.get("name", ""),
                           "passenger": t.get("passenger", ""), "stations": seq})

    meta = {"source": "OpenStreetMap, Overpass API", "license": "ODbL 1.0, © OpenStreetMap contributors"}
    (OUT / "stations.json").write_text(json.dumps({**meta, "stations": stations}, ensure_ascii=False, indent=0) + "\n")
    (OUT / "routes.json").write_text(json.dumps({**meta, "routes": routes}, ensure_ascii=False, indent=1) + "\n")
    (ROOT / "ui" / "stations.json").write_text(
        json.dumps([[s["code"], s["name"], 1 if s["code"] in KEEP else 0]
                    for s in sorted(stations, key=lambda s: (s["code"] not in KEEP, KEEP_ORDER.get(s["code"], 0), s["name"]))],
                   ensure_ascii=False) + "\n")
    kinds = {}
    for r in routes:
        kinds[r["passenger"] or "?"] = kinds.get(r["passenger"] or "?", 0) + 1
    print(f"станцій {len(stations)}, маршрутів із зупинками {len(routes)} {kinds}")


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--fetch", action="store_true", help="спершу завантажити з Overpass")
    a = ap.parse_args()
    if a.fetch:
        fetch()
    build()


if __name__ == "__main__":
    main()
