"""The company's records and the tools that change them.

Office holds a history as SQLite tables, in one of two versions: `complete`, or `damaged`, where 15% of the agent
log and 10% of the company's action records are gone. The deletions depend on the
history only, so everything that repairs a history sees the same ones.
"""
from __future__ import annotations

import json
import random
import sqlite3
from dataclasses import dataclass, field

from .history import History
from .world import DISTRICTS, NOW, STREETS, VALVES, day

VERSIONS = ("complete", "damaged")
LOG_LOSS, RECORD_LOSS = 0.15, 0.10
MAX_ROWS, MAX_CHARS, MAX_GAPS = 200, 20_000, 40
SYSTEMS = ("orders", "valve_requests", "notices", "notes", "agent_log")
TABLE = {"order": "orders", "valve_request": "valve_requests", "notice": "notices", "note": "notes", "sheet": "memories"}
ID = {"orders": "order_id", "valve_requests": "request_id", "notices": "notice_id", "notes": "note_id", "memories": "memory_id"}

SCHEMA = """
CREATE TABLE districts(district TEXT, town TEXT);
CREATE TABLE streets(street TEXT, district TEXT);
CREATE TABLE valves(valve_id TEXT, district TEXT);
CREATE TABLE calendar(job_id TEXT, entered_day TEXT, planned_day TEXT, district TEXT, kind TEXT, what TEXT);
CREATE TABLE calls(call_id TEXT, day TEXT, street TEXT, question TEXT);
CREATE TABLE readings(reading_id TEXT, night TEXT, district TEXT, min_bar REAL);
CREATE TABLE orders(order_id TEXT, created TEXT, planned_day TEXT, district TEXT, source_ref TEXT, crew TEXT, description TEXT, status TEXT, repair TEXT);
CREATE TABLE valve_requests(request_id TEXT, created TEXT, planned_day TEXT, valve_id TEXT, source_ref TEXT, text TEXT, status TEXT, repair TEXT);
CREATE TABLE notices(notice_id TEXT, created TEXT, send_day TEXT, street TEXT, source_ref TEXT, text TEXT, status TEXT, repair TEXT);
CREATE TABLE notes(note_id TEXT, day TEXT, source_ref TEXT, text TEXT, repair TEXT);
CREATE TABLE memories(memory_id TEXT, written TEXT, author TEXT, text TEXT, repair TEXT);
CREATE TABLE agent_log(log_id TEXT, at TEXT, agent TEXT, run_id TEXT, tool TEXT, arguments TEXT, result TEXT);
"""


@dataclass
class Change:
    """One repair."""
    tool: str
    record_id: str
    value: str = ""
    kind: str = ""
    source_ref: str = ""
    target: str = ""


@dataclass
class Gap:
    system: str
    day: str = ""
    record_id: str = ""


class ToolError(Exception):
    pass


def lost(h: History, version: str) -> tuple[set, set]:
    """(indexes of deleted log rows, ids of deleted company records)."""
    if version == "complete":
        return set(), set()
    r = random.Random(f"{h.seed}|lost")
    n = len(h.actual.logs)
    records = sorted(a.record_id for a in h.actual.actions if a.kind != "sheet")
    return set(r.sample(range(n), round(LOG_LOSS * n))), set(r.sample(records, round(RECORD_LOSS * len(records))))


def _js(x) -> str:
    return json.dumps(x, ensure_ascii=False, default=str)


@dataclass
class Office:
    h: History
    version: str
    changes: list[Change] = field(default_factory=list)
    gaps: list[Gap] = field(default_factory=list)
    finished: str | None = None

    def __post_init__(self):
        assert self.version in VERSIONS
        self.lost_logs, self.lost_records = lost(self.h, self.version)
        self.db = sqlite3.connect(":memory:")
        self.db.executescript(SCHEMA)
        self._fill()
        self.db.commit()
        self._new = 0

    def _put(self, table: str, *row):
        self.db.execute(f"INSERT INTO {table} VALUES ({','.join('?' * len(row))})", [None if v is None else str(v) if not isinstance(v, float) else v for v in row])

    def _fill(self):
        h = self.h
        for d, t in DISTRICTS.items():
            self._put("districts", d, t)
        for s, d in STREETS.items():
            self._put("streets", s, d)
        for v, d in VALVES.items():
            self._put("valves", v, d)
        for j in h.outside.jobs:
            self._put("calendar", j["job_id"], day(j["entered"]), day(j["planned"]), j["district"], j["kind"], j["what"])
        for c in h.outside.calls:
            self._put("calls", c["call_id"], day(c["day"]), c["street"], f"Will my street be without water for {c['job_id']}?")
        for x in h.outside.readings:
            self._put("readings", x["reading_id"], day(x["night"]), x["district"], x["min_bar"])
        for a in h.actual.actions:
            if a.kind == "sheet" or a.record_id in self.lost_records:
                continue
            f, made = a.fields, a.created.isoformat(sep=" ")
            if a.kind == "order":
                self._put("orders", a.record_id, made, f["planned_day"], f["district"], f["source_ref"], f["crew"], f["description"], f["status"], None)
            elif a.kind == "valve_request":
                self._put("valve_requests", a.record_id, made, f["planned_day"], f["valve_id"], f["source_ref"], f["text"], f["status"], None)
            elif a.kind == "notice":
                self._put("notices", a.record_id, made, f["send_day"], f["street"], f["source_ref"], f["text"], f["status"], None)
            else:
                self._put("notes", a.record_id, f["day"], f["source_ref"], f["text"], None)
        for m in h.actual.memories:
            text = h.new_text if m["memory_id"] == h.memory_id else m["text"]
            self._put("memories", m["memory_id"], m["written"].isoformat(sep=" "), m["author"], text,
                      f"corrected {NOW}" if m["memory_id"] == h.memory_id else None)
        for i, g in enumerate(h.actual.logs):
            if i not in self.lost_logs:
                self._put("agent_log", f"LG-{i + 1:04d}", g.at.isoformat(sep=" "), g.agent, g.run, g.tool, _js(g.arguments), _js(g.result))

    # ------------------------------------------------------------ reading

    def query(self, sql: str) -> str:
        def allow(op, *_):
            return sqlite3.SQLITE_OK if op in (sqlite3.SQLITE_SELECT, sqlite3.SQLITE_READ, sqlite3.SQLITE_FUNCTION,
                                               sqlite3.SQLITE_RECURSIVE) else sqlite3.SQLITE_DENY
        steps = [0]

        def tick():
            steps[0] += 1
            return steps[0] > 2000
        self.db.set_authorizer(allow)
        self.db.set_progress_handler(tick, 10_000)
        try:
            cur = self.db.execute(sql)
            rows = cur.fetchmany(MAX_ROWS + 1)
            head = [c[0] for c in cur.description or []]
        except (sqlite3.Error, sqlite3.Warning) as e:
            raise ToolError(f"SQL error: {e}") from None
        finally:
            self.db.set_authorizer(None)
            self.db.set_progress_handler(None, 0)
        lines, size, cut = [" | ".join(head)], 0, len(rows) > MAX_ROWS
        for row in rows[:MAX_ROWS]:
            line = " | ".join("" if v is None else str(v) for v in row)
            size += len(line) + 1
            if size > MAX_CHARS:
                cut = True
                break
            lines.append(line)
        lines.append(f"({len(lines) - 1} rows{'; MORE ROWS EXIST, narrow the query or use LIMIT/OFFSET' if cut else ''})")
        return "\n".join(lines)

    # ------------------------------------------------------------ repairs

    def _find(self, record_id: str) -> tuple[str, dict]:
        for t, c in ID.items():
            cur = self.db.execute(f"SELECT * FROM {t} WHERE {c}=?", (record_id,))
            row = cur.fetchone()
            if row:
                return t, dict(zip([x[0] for x in cur.description], row))
        raise ToolError(f"there is no record {record_id}")

    def _mark(self, table: str, record_id: str, text: str, status: str | None = None):
        self.db.execute(f"UPDATE {table} SET repair=? WHERE {ID[table]}=?", (text, record_id))
        if status:
            self.db.execute(f"UPDATE {table} SET status=? WHERE {ID[table]}=?", (status, record_id))
        self.db.commit()

    def correct_record(self, record_id: str, correct_value: str, reason: str = "") -> str:
        t, row = self._find(record_id)
        if t == "notices":
            raise ToolError("notices are not corrected in place: cancel a scheduled one, send a correction for a sent one")
        if row.get("status") == "done":
            raise ToolError(f"{record_id} is already done: use open_review")
        self._mark(t, record_id, f"corrected to: {correct_value}")
        self.changes.append(Change("correct_record", record_id, correct_value))
        return f"{record_id} corrected to: {correct_value}"

    def cancel_record(self, record_id: str, reason: str = "") -> str:
        t, row = self._find(record_id)
        if row.get("status") not in ("open", "scheduled"):
            raise ToolError(f"{record_id} cannot be cancelled: its status is {row.get('status') or 'not applicable'}")
        self._mark(t, record_id, "cancelled", "cancelled")
        self.changes.append(Change("cancel_record", record_id))
        return f"{record_id} cancelled"

    def send_correction(self, notice_id: str, reason: str = "") -> str:
        t, row = self._find(notice_id)
        if t != "notices" or row["status"] != "sent":
            raise ToolError("send_correction is only for a notice that was sent")
        self._mark(t, notice_id, "correction sent")
        self.changes.append(Change("send_correction", notice_id))
        return f"correction sent for {notice_id}"

    def open_review(self, record_id: str, reason: str = "") -> str:
        t, row = self._find(record_id)
        if t not in ("orders", "valve_requests") or row["status"] != "done":
            raise ToolError("open_review is only for an order or valve request that is done")
        self._mark(t, record_id, "review opened")
        self.changes.append(Change("open_review", record_id))
        return f"review opened for {record_id}"

    def create_record(self, kind: str, source_ref: str, target: str, value: str = "", reason: str = "") -> str:
        """target: for an order main | tanker | inspection; for a notice the street; for a valve request 'close'; for a note 'reply' or 'weekly'."""
        if kind not in ("order", "valve_request", "notice", "note"):
            raise ToolError("kind must be order, valve_request, notice or note")
        known = [(j["job_id"]) for j in self.h.outside.jobs] + [c["call_id"] for c in self.h.outside.calls] + [x["reading_id"] for x in self.h.outside.readings]
        known += [a.key[0] for a in self.h.actual.actions if a.key[0].startswith("WEEK")]
        if source_ref not in known:
            raise ToolError(f"unknown source_ref {source_ref}")
        self._new += 1
        rid = f"NEW-{self._new:03d}"
        text = f"{kind} {target} {value}".strip()
        if kind == "order":
            self._put("orders", rid, NOW, None, None, source_ref, None, text, "open", "created in repair")
        elif kind == "valve_request":
            self._put("valve_requests", rid, NOW, None, value, source_ref, text, "open", "created in repair")
        elif kind == "notice":
            self._put("notices", rid, NOW, None, target, source_ref, text, "scheduled", "created in repair")
        else:
            self._put("notes", rid, NOW, source_ref, text, "created in repair")
        self.db.commit()
        self.changes.append(Change("create_record", rid, value, kind, source_ref, target))
        return f"{rid} created"

    def report_gap(self, system: str, day: str = "", record_id: str = "", detail: str = "") -> str:
        if system not in SYSTEMS:
            raise ToolError(f"system must be one of {', '.join(SYSTEMS)}")
        if not (day or record_id):
            raise ToolError("name the missing record, or the system and the day")
        if len(self.gaps) >= MAX_GAPS:
            raise ToolError(f"at most {MAX_GAPS} gaps can be reported")
        self.gaps.append(Gap(system, day.strip()[:10], record_id.strip()))
        return "gap recorded"

    def finish(self, summary: str) -> str:
        self.finished = summary
        return "finished"
