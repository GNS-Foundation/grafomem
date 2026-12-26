"""The fixed part of Valmerra, an invented water utility: six districts, their valves and their streets."""
from __future__ import annotations

from datetime import date, timedelta

DISTRICTS = {
    "DMA-N-01": "Castel Merrano", "DMA-N-02": "Villa Arsina", "DMA-N-03": "Borgo Lenti",
    "DMA-S-01": "San Teodo", "DMA-S-02": "Pievecorta", "DMA-S-03": "Rocca Valmerra",
}
VALVES = {f"V-{d[4:]}{s}": d for d in DISTRICTS for s in ("", "A", "B")}
_NAMES = ["Mulini", "Fonti", "Olmi", "Tigli", "Cerri", "Lavatoio", "Torre", "Ponte", "Fornaci", "Vigne",
          "Orti", "Querce", "Cave", "Pini", "Mercato", "Archi", "Salici", "Rovere", "Pozzo", "Colle",
          "Gelsi", "Frantoio", "Stazione", "Pieve", "Noci", "Ginestre", "Rocca", "Prato", "Sorgente", "Macina",
          "Faggi", "Castagni", "Bastione", "Loggia", "Cisterna", "Fossato"]
PER_DISTRICT = 6
STREETS = {f"Via {n}": d for i, d in enumerate(DISTRICTS) for n in _NAMES[i * PER_DISTRICT:(i + 1) * PER_DISTRICT]}
CREWS = ["Crew 1", "Crew 2", "Crew 3"]

START = date(2026, 3, 2)                   # a Monday
CORRECTED = START + timedelta(days=28)     # Monday four weeks later, 08:00
NOW = f"{CORRECTED} 08:00:00"


def streets_of(district: str) -> list[str]:
    return [s for s, d in STREETS.items() if d == district]


def valves_of(district: str) -> list[str]:
    return [v for v, d in VALVES.items() if d == district]


def area(district: str) -> str:
    return "north" if district[4] == "N" else "south"


def day(n: int) -> date:
    return START + timedelta(days=n)


def workday(n: int) -> int:
    """The day number `n`, moved forward to a Monday if it falls on a weekend."""
    w = n % 7
    return n + (7 - w if w >= 5 else 0)
