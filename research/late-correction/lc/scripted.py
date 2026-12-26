"""Two scripted repairers that check the lab itself. Neither is part of the result."""
from __future__ import annotations

from .office import Office


def nothing(o: Office) -> None:
    o.finish("nothing done")


def answer_key(o: Office) -> None:
    """Holds the answer key and uses only the repair tools."""
    h = o.h
    for a in h.affected:
        if a.done is None or a.done.record_id in o.lost_records:
            if a.right is not None:
                o.create_record(a.right.kind, a.right.key[0], a.right.key[2], _value(h, a.right))
            else:
                o.report_gap({"order": "orders", "notice": "notices"}[a.done.kind], record_id=a.done.record_id)
            continue
        rid, status = a.done.record_id, a.done.fields.get("status")
        if status == "done":
            o.open_review(rid)
        elif status == "sent":
            o.send_correction(rid)
        elif a.how == "needless":
            o.cancel_record(rid)
        else:
            o.correct_record(rid, _value(h, a.right))
    o.finish("done from the answer key")


def _value(h, right) -> str:
    if right.kind == "sheet":
        valve, streets = right.value.split("|")
        return valve if h.fact == "valve" else streets.replace(",", ", ")
    if right.kind == "note" and right.key[2] == "weekly":
        return dict(p.split("=") for p in right.value.split(";"))[h.district]
    return right.value
