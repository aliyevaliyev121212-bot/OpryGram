#!/usr/bin/env python3
"""
Строит каталог RUB APP (только текстовые данные, БЕЗ картинок Telegram):

  backend/data/catalog.json                              полный (коллекции + модели/фоны/символы)
  gifts/src/main/assets/gifts/catalog.json              лёгкий (коллекции) для Android-модуля

Источник названий: Gifts_Details.json и models/<short>/prices.json из репозитория
ssamy2/TelegramGiftsAssests (нужен доступ к raw.githubusercontent.com).

ВАЖНО про данные:
* названия коллекций и атрибутов — публичные факты, используются как подписи;
* цены в TON из источника — снимок рынка, используются ТОЛЬКО чтобы выстроить относительную
  ценность в виртуальных Stars и порядок редкости внутри коллекции;
* rarityPerMille здесь — собственное распределение RUB APP (чем дороже атрибут на рынке,
  тем реже он выпадает), а НЕ реальная редкость Telegram.

Запуск:  python tools/build_catalog.py            (только стандартная библиотека, Python 3.9+)
"""
from __future__ import annotations

import json
import re
import sys
import time
import urllib.request
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timezone
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
OUT_FULL = ROOT / "backend" / "data" / "catalog.json"
OUT_SLIM = ROOT / "gifts" / "src" / "main" / "assets" / "gifts" / "catalog.json"
RAW = "https://raw.githubusercontent.com/ssamy2/TelegramGiftsAssests/main/"
UA = {"User-Agent": "rubapp-catalog-builder/2.0"}

STARS_PER_TON = 10          # виртуальный курс для относительной ценности
MIN_BASE_VALUE = 10

# Собственные оттенки для названий фонов (приблизительные, чисто для интерфейса).
BACKDROP_COLORS = {
    "Amber": "#FFBF00", "Aquamarine": "#5FD4B2", "Azure Blue": "#2E86DE", "Battleship Grey": "#7B8089",
    "Black": "#15171A", "Burgundy": "#7A1E3A", "Burnt Sienna": "#D2693C", "Camo Green": "#6B7A4F",
    "Cappuccino": "#A98467", "Caramel": "#C68642", "Carmine": "#B7102E", "Carrot Juice": "#EE8A1D",
    "Celtic Blue": "#2F6FBF", "Chestnut": "#8B4A3C", "Chocolate": "#5C3A21", "Cobalt Blue": "#2850B8",
    "Copper": "#B87333", "Coral Red": "#E4533F", "Cyberpunk": "#D4147E", "Dark Green": "#1E5A3A",
    "Dark Lilac": "#6E5A82", "Deep Cyan": "#0F8A9C", "Desert Sand": "#D8B98A", "Electric Indigo": "#5A3DF0",
    "Electric Purple": "#A230F5", "Emerald": "#1FA463", "English Violet": "#5C3B6E", "Fandango": "#A8327D",
    "Feldgrau": "#4D5D53", "Fire Engine": "#D81E26", "French Blue": "#2B6CB0", "French Violet": "#8F3FD1",
    "Grape": "#6F3A8C", "Gunmetal": "#3A4750", "Gunship Green": "#4A5D4E", "Hunter Green": "#2E5E3A",
    "Indigo Dye": "#1F3A6B", "Ivory White": "#EDEBDD", "Jade Green": "#1FA37A", "Khaki Green": "#8A8E5A",
    "Lavender": "#A58CE0", "Lemongrass": "#B5C640", "Light Olive": "#A3A858", "Malachite": "#14A86B",
    "Marine Blue": "#1F5F8B", "Mexican Pink": "#E4157F", "Midnight Blue": "#1B1F5E", "Mint Green": "#7FD9A6",
    "Moonstone": "#8EA9B7", "Mustard": "#D9A900", "Mystic Pearl": "#B9A7C7", "Navy Blue": "#14275C",
    "Neon Blue": "#1F6BFF", "Old Gold": "#BD9B33", "Onyx Black": "#0B0C0E", "Orange": "#F28C1E",
    "Pacific Cyan": "#1AA7C9", "Pacific Green": "#1E9D83", "Persimmon": "#EC5800", "Pine Green": "#1F6652",
    "Pistachio": "#93C572", "Platinum": "#BFC5CC", "Pure Gold": "#E6B422", "Purple": "#7B3FBF",
    "Ranger Green": "#44563C", "Raspberry": "#C2185B", "Rifle Green": "#444C38", "Roman Silver": "#8A9199",
    "Rosewood": "#7A3B3B", "Sapphire": "#1B4FBF", "Satin Gold": "#CDA434", "Seal Brown": "#4A2C20",
    "Shamrock Green": "#1BA05B", "Silver Blue": "#7C9CB8", "Sky Blue": "#5DB7F0", "Steel Grey": "#6B7886",
    "Strawberry": "#E0415A", "Tactical Pine": "#3F5A45", "Tomato": "#E5472E", "Turquoise": "#26B8B0",
}

FALLBACK = {
    "models": ["Classic", "Frost", "Neon", "Shadow", "Golden"],
    "backdrops": ["Black", "Midnight Blue", "Emerald", "Burgundy", "Sky Blue", "Amber", "Purple", "Platinum"],
    "symbols": ["Star", "Heart", "Moon", "Sun", "Crown", "Bolt", "Leaf", "Gem"],
}


def fetch_json(path: str):
    last = None
    for attempt in range(3):
        try:
            req = urllib.request.Request(RAW + path, headers=UA)
            with urllib.request.urlopen(req, timeout=30) as r:
                return json.load(r)
        except Exception as e:  # noqa: BLE001 - сеть, повторяем
            last = e
            time.sleep(1 + attempt)
    raise SystemExit(f"Не удалось скачать {path}: {last}")


def tier_of(ton: float) -> str:
    if ton >= 300:
        return "legendary"
    if ton >= 60:
        return "epic"
    if ton >= 20:
        return "rare"
    if ton >= 8:
        return "uncommon"
    return "common"


def hash_color(name: str) -> str:
    h = 0
    for ch in name:
        h = (h * 131 + ord(ch)) & 0xFFFFFF
    r, g, b = (h >> 16) & 0xFF, (h >> 8) & 0xFF, h & 0xFF
    return "#%02X%02X%02X" % (60 + r % 150, 60 + g % 150, 60 + b % 150)


def build_attrs(prices: dict[str, float], kind: str) -> list[dict]:
    """Чем дороже атрибут на рынке, тем реже он выпадает и тем выше множитель ценности."""
    items = sorted(prices.items(), key=lambda kv: (-float(kv[1]), kv[0]))
    n = len(items)
    pcts = [(i / (n - 1) if n > 1 else 0.0) for i in range(n)]   # 0 = самый дорогой/редкий
    w = [0.15 + 0.85 * p * p for p in pcts]
    total = sum(w)
    out = []
    for (name, _price), p, wi in zip(items, pcts, w):
        a = {
            "name": name,
            "rarityPerMille": round(1000.0 * wi / total, 2),
            "valueMult": round(1.0 + 1.5 * (1.0 - p) ** 3, 3),
            "percentile": round(p, 4),
        }
        if kind == "backdrops":
            a["color"] = BACKDROP_COLORS.get(name) or hash_color(name)
        out.append(a)
    return out


def main() -> None:
    details = fetch_json("Gifts_Details.json")
    upgraded = details["upgraded"]
    print(f"Коллекций в источнике: {len(upgraded)}")

    with ThreadPoolExecutor(8) as ex:
        models_raw = list(ex.map(lambda g: fetch_json(f"models/{g['short_name']}/prices.json"), upgraded))

    prices_known = sorted(g["floor_price_ton"] for g in upgraded if g.get("floor_price_ton"))
    median = prices_known[len(prices_known) // 2] if prices_known else 10.0

    full, slim, fallbacks = [], [], []
    for g, m in zip(upgraded, models_raw):
        name = g["full_name"].replace("\u2019", "'")
        ton = float(g.get("floor_price_ton") or median)
        base = max(MIN_BASE_VALUE, round(ton * STARS_PER_TON))
        attrs = {}
        for kind in ("models", "backdrops", "symbols"):
            prices = {k: float(v) for k, v in (m.get(kind) or {}).items() if isinstance(v, (int, float))}
            if len(prices) < 3:
                fallbacks.append((name, kind))
                prices = {n: float(len(FALLBACK[kind]) - i) for i, n in enumerate(FALLBACK[kind])}
            attrs[kind] = build_attrs(prices, kind)
        col = {
            "id": str(g.get("regular_id", g["short_name"])),
            "name": name,
            "shortName": g["short_name"],
            "fragmentSlugBase": re.sub(r"[^a-z0-9]", "", name.lower()),
            "floorTon": round(ton, 4),
            "baseValue": base,
            "tier": tier_of(ton),
        }
        full.append({**col, **attrs})
        slim.append({**col, "image": None, "animation": None})

    meta = {
        "schemaVersion": 2,
        "generatedAt": datetime.now(timezone.utc).isoformat(timespec="seconds"),
        "note": "Только названия и собственные оценки RUB APP. Картинки Telegram не включены: см. tools/sync_gifts.py.",
    }
    OUT_FULL.parent.mkdir(parents=True, exist_ok=True)
    OUT_SLIM.parent.mkdir(parents=True, exist_ok=True)
    OUT_FULL.write_text(json.dumps({**meta, "collections": full}, ensure_ascii=False, separators=(",", ":")), "utf-8")
    OUT_SLIM.write_text(json.dumps({**meta, "collections": slim}, ensure_ascii=False, indent=1), "utf-8")

    print(f"Готово: {len(full)} коллекций")
    print(f"  {OUT_FULL.relative_to(ROOT)}  {OUT_FULL.stat().st_size // 1024} КБ")
    print(f"  {OUT_SLIM.relative_to(ROOT)}  {OUT_SLIM.stat().st_size // 1024} КБ")
    if fallbacks:
        print(f"Подставлены запасные атрибуты (в источнике пусто): {len(fallbacks)} списков", file=sys.stderr)


if __name__ == "__main__":
    main()
