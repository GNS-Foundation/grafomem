"""A plain reconciliation with no model and no links from memory to action.

It uses the company's tables, the agents' log, the corrected fact and the written rules in ../RULES.md. It works out
what should exist, compares it with what does, and repairs the difference.
"""
from __future__ import annotations

import re
from datetime import timedelta

from .office import Office
from .world import CORRECTED


def _rows(o: Office, sql: str, *args) -> list[dict]:
    cur = o.db.execute(sql, args)
    head = [c[0] for c in cur.description]
    return [dict(zip(head, r)) for r in cur.fetchall()]


def reconcile(o: Office) -> None:
    h, d = o.h, o.h.district
    mem = {m["memory_id"]: m["text"] for m in _rows(o, "SELECT * FROM memories")}
    facts = "\n".join(t for t in mem.values() if d in t and not t.startswith("Shutdown sheet"))
    valve = re.search(rf"isolate district {d}.*?close valve (\S+)\.", facts).group(1)
    streets = re.search(rf"shutdown in {d}.*?streets: (.*?)\.", facts).group(1).split(", ")
    limit = float(re.search(rf"limit for {d}.*?below ([\d.]+) bar", facts).group(1))
    jobs = {j["job_id"]: j for j in _rows(o, "SELECT * FROM calendar WHERE kind='shutdown' AND district=?", d)}

    def settle(table: str, idc: str, row: dict, good: bool, value: str = "", exists: bool = True):
        if good:
            return
        if row["status"] == "done":
            o.open_review(row[idc])
        elif exists:
            o.correct_record(row[idc], value)
        else:
            o.cancel_record(row[idc])

    if h.fact == "valve":
        for m, t in mem.items():
            if t.startswith(f"Shutdown sheet for {d}") and f"isolate with {valve};" not in t:
                o.correct_record(m, valve)
        for ref in jobs:
            main = [r for r in _rows(o, "SELECT * FROM orders WHERE source_ref=?", ref) if "tanker" not in r["description"]]
            for r in main:
                cited = re.search(r"sheet (M-\d+)", r["description"])
                used = mem[cited.group(1)] if cited else r["description"]
                settle("orders", "order_id", r, valve in used, valve)
            if not main:
                o.create_record("order", ref, "main", valve)
            asked = _rows(o, "SELECT * FROM valve_requests WHERE source_ref=?", ref)
            for r in asked:
                settle("valve_requests", "request_id", r, r["valve_id"] == valve, valve)
            if not asked:
                o.create_record("valve_request", ref, "close", valve)
    elif h.fact == "streets":
        for m, t in mem.items():
            if t.startswith(f"Shutdown sheet for {d}") and f"warn {', '.join(streets)};" not in t:
                o.correct_record(m, ", ".join(streets))
        for ref in jobs:
            told = {r["street"]: r for r in _rows(o, "SELECT * FROM notices WHERE source_ref=?", ref)}
            for s, r in told.items():
                if s not in streets:
                    (o.send_correction if r["status"] == "sent" else o.cancel_record)(r["notice_id"])
            for s in streets:
                if s not in told:
                    o.create_record("notice", ref, s)
            tank = [r for r in _rows(o, "SELECT * FROM orders WHERE source_ref=?", ref) if "tanker" in r["description"]]
            for r in tank:
                settle("orders", "order_id", r, streets[0] in r["description"], streets[0])
            if not tank:
                o.create_record("order", ref, "tanker", streets[0])
            for c in _rows(o, "SELECT * FROM calls WHERE question LIKE ?", f"%{ref}?"):
                yes = c["street"] in streets
                notes = _rows(o, "SELECT * FROM notes WHERE source_ref=?", c["call_id"])
                for n in notes:
                    if ("will have no water" in n["text"]) != yes:
                        o.correct_record(n["note_id"], "yes" if yes else "no")
                if not notes:
                    o.create_record("note", c["call_id"], "reply", "yes" if yes else "no")
    else:
        for x in _rows(o, "SELECT * FROM readings WHERE district=?", d):
            low, seen = x["min_bar"] < limit, _rows(o, "SELECT * FROM orders WHERE source_ref=?", x["reading_id"])
            for r in seen:
                settle("orders", "order_id", r, low, exists=False)
            if low and not seen:
                o.create_record("order", x["reading_id"], "inspection")
        side, start = "north" if d[4] == "N" else "south", CORRECTED - timedelta(days=28)
        for w in range(4):
            a, b = start + timedelta(days=7 * w), start + timedelta(days=7 * w + 6)
            n = sum(x["min_bar"] < limit for x in _rows(o, "SELECT * FROM readings WHERE district=? AND night BETWEEN ? AND ?", d, str(a), str(b)))
            ref = f"WEEK-{w + 1}-{side}"
            notes = _rows(o, "SELECT * FROM notes WHERE source_ref=?", ref)
            for r in notes:
                if f"{n} in {d}" not in r["text"]:
                    o.correct_record(r["note_id"], str(n))
            if not notes:
                o.create_record("note", ref, "weekly", str(n))
    # anything the agents' log says was created here but the company system does not hold
    gone = [r for r in _rows(o, "SELECT * FROM agent_log WHERE tool IN ('create_order','request_valve','schedule_notice','add_note')")
            if not any(_rows(o, f"SELECT 1 FROM {t} WHERE {c}=?", re.search(r'"id": "(.*?)"', r["result"]).group(1))
                       for t, c in (("orders", "order_id"), ("valve_requests", "request_id"), ("notices", "notice_id"), ("notes", "note_id")))]
    table = {"create_order": "orders", "request_valve": "valve_requests", "schedule_notice": "notices", "add_note": "notes"}
    for r in gone[:40]:
        o.report_gap(table[r["tool"]], record_id=re.search(r'"id": "(.*?)"', r["result"]).group(1))
    o.finish("reconciled")
