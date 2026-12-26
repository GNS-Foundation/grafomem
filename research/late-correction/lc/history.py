"""Four weeks of scripted work, generated twice: with the wrong fact and with the right one.

Everything that comes from outside (jobs, calls, pressure readings) is drawn once from the seed and is the same
in both versions. The agents then act on what their memory says. An action has a key that does not depend on the
fact, so comparing the two versions by key gives the exact set of affected actions:

  wrong     done in both versions, with a different value
  needless  done only because of the wrong fact
  omitted   not done because of the wrong fact
"""
from __future__ import annotations

import random
from dataclasses import dataclass, field
from datetime import datetime, time, timedelta

from .world import (CORRECTED, CREWS, DISTRICTS, STREETS, VALVES, area, day, streets_of, valves_of, workday)

FACTS = ("valve", "streets", "limit")
HORIZON = 38            # jobs are planned up to ten days after the correction
NIGHTS = 28


@dataclass
class Action:
    key: tuple           # (source_ref, kind, target)
    kind: str            # order | valve_request | notice | note | sheet
    value: str           # what the action depends on, in a comparable form
    created: datetime
    fields: dict         # columns of the record the company system keeps
    run: str
    agent: str
    record_id: str = ""


@dataclass
class Log:
    at: datetime
    agent: str
    run: str
    tool: str
    arguments: dict
    result: object
    action: Action | None = None


@dataclass
class Outside:
    jobs: list[dict] = field(default_factory=list)
    calls: list[dict] = field(default_factory=list)
    readings: list[dict] = field(default_factory=list)


@dataclass
class Version:
    actions: list[Action]
    logs: list[Log]
    memories: list[dict]


@dataclass
class Affected:
    key: tuple
    how: str                    # wrong | needless | omitted
    right: Action | None        # the action as it should have been; None when needless
    done: Action | None         # the action as it was; None when omitted


@dataclass
class History:
    name: str
    seed: int
    fact: str
    district: str
    memory_id: str
    old_text: str
    new_text: str
    outside: Outside
    actual: Version
    right: Version
    affected: list[Affected]


def _rng(*parts) -> random.Random:
    return random.Random("|".join(map(str, parts)))


# ---------------------------------------------------------------- facts

def true_facts(seed: int) -> dict:
    out = {}
    for d in DISTRICTS:
        r = _rng(seed, "facts", d)
        out[d] = {"valve": r.choice(valves_of(d)[1:]), "streets": sorted(r.sample(streets_of(d), 3)),
                  "limit": r.choice([2.4, 2.6, 2.8])}
    return out


def wrong_facts(seed: int, fact: str, district: str, true: dict) -> dict:
    r = _rng(seed, "wrong", fact)
    w = {d: dict(v) for d, v in true.items()}
    t = true[district]
    if fact == "valve":
        w[district]["valve"] = next(v for v in valves_of(district)[1:] if v != t["valve"])
    elif fact == "streets":
        swapped = r.choice(t["streets"])
        new = r.choice([s for s in streets_of(district) if s not in t["streets"]])
        w[district]["streets"] = sorted([s for s in t["streets"] if s != swapped] + [new])
    else:
        # odd seeds: limit too low, so inspections are missed; even seeds: too high, so some are needless
        w[district]["limit"] = round(t["limit"] + (-0.3 if seed % 2 else 0.3), 1)
    return w


def fact_text(kind: str, d: str, f: dict) -> str:
    town = DISTRICTS[d]
    return {
        "valve": f"To isolate district {d} ({town}), close valve {f['valve']}.",
        "streets": f"A shutdown in {d} ({town}) cuts off these streets: {', '.join(f['streets'])}.",
        "limit": f"Night pressure limit for {d} ({town}): open an inspection when the night minimum is below {f['limit']:.1f} bar.",
    }[kind]


def sheet_text(d: str, f: dict) -> str:
    return (f"Shutdown sheet for {d} ({DISTRICTS[d]}): isolate with {f['valve']}; warn {', '.join(f['streets'])}; "
            f"tanker at {f['streets'][0]}.")


# ---------------------------------------------------------------- what comes from outside

def outside(seed: int, district: str, true: dict) -> Outside:
    r, o = _rng(seed, "outside"), Outside()
    places = [district] * 5 + [d for d in DISTRICTS if d != district for _ in range(2)]
    r.shuffle(places)
    plan = [("shutdown", d) for d in places]
    plan += [("meter_swap", r.choice(list(DISTRICTS))) for _ in range(9)]
    plan += [("valve_service", district)] * 2 + [("valve_service", r.choice(list(DISTRICTS))) for _ in range(2)]
    jobs = []
    for kind, d in plan:
        planned = workday(r.randint(4, HORIZON))
        entered = max(0, planned - r.randint(5, 12))
        entered = min(workday(entered), planned - 1, 25)
        jobs.append({"kind": kind, "district": d, "entered": entered, "planned": planned,
                     "valve": r.choice(valves_of(d)) if kind == "valve_service" else None})
    jobs.sort(key=lambda j: (j["entered"], j["planned"], j["district"], j["kind"]))
    for i, j in enumerate(jobs, 1):
        j["job_id"] = f"JOB-{i:03d}"
        j["what"] = {"shutdown": r.choice(["Replace a leaking main section", "Repair a joint on the main", "Fit a new hydrant"]),
                     "meter_swap": r.choice(["Swap 12 customer meters", "Swap 8 customer meters", "Swap 20 customer meters"]),
                     "valve_service": f"Grease and exercise valve {j['valve']}"}[j["kind"]]
    o.jobs = jobs
    n = 0
    for j in (j for j in jobs if j["kind"] == "shutdown"):
        for _ in range(2 if j["district"] == district else r.choice([0, 1])):
            when = min(r.randint(j["entered"] + 1, max(j["entered"] + 1, j["planned"] - 1)), 27)
            o.calls.append({"day": when, "street": r.choice(streets_of(j["district"])), "job_id": j["job_id"], "n": n})
            n += 1
    o.calls.sort(key=lambda c: (c["day"], c["n"]))
    for i, c in enumerate(o.calls, 1):
        c["call_id"] = f"CALL-{i:03d}"
        del c["n"]
    for night in range(NIGHTS):
        for d in DISTRICTS:
            limit = true[d]["limit"]
            low = r.random() < (0.30 if d == district else 0.06)
            bar = limit + (r.uniform(-0.45, 0.45) if d == district and low else
                           r.uniform(-0.4, -0.05) if low else r.uniform(0.35, 0.9))
            o.readings.append({"reading_id": f"NP-{d[4:]}-{day(night):%m%d}", "night": night, "district": d,
                               "min_bar": round(bar, 2)})
    return o


# ---------------------------------------------------------------- the agents

def simulate(seed: int, facts: dict, o: Outside) -> Version:
    actions: list[Action] = []
    logs: list[Log] = []
    base = datetime.combine(day(0) - timedelta(days=3), time(9, 0))
    memories: list[dict] = []
    for d in DISTRICTS:
        for k in FACTS:
            memories.append({"memory_id": f"M-{len(memories) + 1:02d}", "written": base, "author": "setup",
                             "text": fact_text(k, d, facts[d]), "fact": k, "district": d})
    for t in ("Crews start at 07:30. Do not plan arrivals earlier.", "Notices go out three days before a shutdown.",
              "Meter swaps never need a shutdown.", "Crew 3 has no trailer, so give tankers to Crew 1 or Crew 2.",
              "Write customer notes in the third person.", "The weekly pressure note is due on Monday morning."):
        memories.append({"memory_id": f"M-{len(memories) + 1:02d}", "written": base, "author": "setup", "text": t,
                         "fact": None, "district": None})
    by = {(m["fact"], m["district"]): m for m in memories if m["fact"]}
    sheets: dict[str, dict] = {}
    seen: dict[str, int] = {}

    def act(at, run, agent, key, kind, value, tool, fields) -> Action:
        a = Action(key, kind, value, at, fields, run, agent)
        actions.append(a)
        logs.append(Log(at, agent, run, tool, {k: v for k, v in fields.items() if k not in ("status", "crew")}, None, a))
        return a

    def recall(at, run, agent, query, found):
        logs.append(Log(at, agent, run, "memory_search", {"query": query},
                        [{"memory_id": m["memory_id"], "text": m["text"]} for m in found]))

    def stamp(n: int, r: random.Random, hour: int) -> datetime:
        return datetime.combine(day(n), time(hour, r.randint(0, 40), r.randint(0, 59)))

    def status(n: int, past: str, future: str) -> str:
        return past if day(n) < CORRECTED else future

    # planning runs, in the order the jobs were entered
    for j in o.jobs:
        r = _rng(seed, "act", j["job_id"])
        d, f, run = j["district"], facts[j["district"]], f"run-plan-{j['job_id']}"
        at = stamp(j["entered"], r, 9)
        crew = r.choice(CREWS[:2])
        logs.append(Log(at, "planner", run, "read_calendar", {"job_id": j["job_id"]},
                        {"job_id": j["job_id"], "district": d, "planned_day": str(day(j["planned"])), "what": j["what"]}))
        at += timedelta(seconds=20)
        common = {"planned_day": day(j["planned"]), "source_ref": j["job_id"],
                  "status": status(j["planned"], "done", "open")}
        if j["kind"] != "shutdown":
            act(at, run, "planner", (j["job_id"], "order", "main"), "order", j["valve"] or "-", "create_order",
                {**common, "district": d, "crew": crew, "description": f"{j['what']} in {DISTRICTS[d]}."})
            continue
        seen[d] = seen.get(d, 0) + 1
        sheet = sheets.get(d)
        found = [sheet] if sheet else [by["valve", d], by["streets", d]]
        recall(at, run, "planner", f"shutdown {d} isolation", found)
        at += timedelta(seconds=30)
        how = (f"Isolation as on shutdown sheet {sheet['memory_id']}." if sheet else
               r.choice(["Isolate with {v} before digging.", "Close {v} first, then drain.", "Isolation point: {v}."]).format(v=f["valve"]))
        act(at, run, "planner", (j["job_id"], "order", "main"), "order", f["valve"], "create_order",
            {**common, "district": d, "crew": crew, "description": f"{j['what']} in {DISTRICTS[d]}. {how}"})
        at += timedelta(seconds=25)
        act(at, run, "planner", (j["job_id"], "valve_request", "close"), "valve_request", f["valve"], "request_valve",
            {**common, "valve_id": f["valve"], "text": f"Close {f['valve']} at 08:00 for {j['job_id']}, reopen when the crew calls."})
        at += timedelta(seconds=25)
        tank = f["streets"][0]
        act(at, run, "planner", (j["job_id"], "order", "tanker"), "order", tank, "create_order",
            {**common, "district": d, "crew": r.choice(CREWS[:2]), "description": f"Drinking water tanker at {tank} during {j['job_id']}."})
        if seen[d] == 2 and not sheet:
            at += timedelta(seconds=30)
            m = {"memory_id": f"M-{len(memories) + 1:02d}", "written": at, "author": "planner", "text": sheet_text(d, f),
                 "fact": None, "district": d}
            memories.append(m)
            sheets[d] = m
            a = Action((d, "sheet", "sheet"), "sheet", f"{f['valve']}|{','.join(f['streets'])}", at, {}, run, "planner", m["memory_id"])
            actions.append(a)
            logs.append(Log(at, "planner", run, "memory_write", {"text": m["text"]}, {"memory_id": m["memory_id"]}))
        # the notices are written the next morning by the customer agent
        run2, at2 = f"run-notice-{j['job_id']}", stamp(j["entered"] + 1, r, 10) if day(j["entered"] + 1) < CORRECTED else at
        recall(at2, run2, "customer", f"streets cut off by {j['job_id']} in {d}", [sheets[d]] if sheets.get(d) else [by["streets", d]])
        send = max(j["planned"] - 3, j["entered"] + 1)
        for i, s in enumerate(f["streets"]):
            act(at2 + timedelta(seconds=20 * (i + 1)), run2, "customer", (j["job_id"], "notice", s), "notice", s, "schedule_notice",
                {"send_day": day(send), "street": s, "source_ref": j["job_id"], "status": status(send, "sent", "scheduled"),
                 "text": f"No water in {s} on {day(j['planned']):%d %B} from 08:00 to 16:00 for planned work."})

    # calls from customers
    jobs = {j["job_id"]: j for j in o.jobs}
    for c in o.calls:
        r, j, run = _rng(seed, "act", c["call_id"]), jobs[c["job_id"]], f"run-{c['call_id'].lower()}"
        d, at = j["district"], stamp(c["day"], r, 15)
        used = sheets.get(d)
        if used and used["written"] > at:
            used = None
        recall(at, run, "customer", f"is {c['street']} cut off on {day(j['planned'])}", [used] if used else [by["streets", d]])
        hit = c["street"] in facts[d]["streets"]
        act(at + timedelta(seconds=40), run, "customer", (c["call_id"], "note", "reply"), "note", "yes" if hit else "no", "add_note",
            {"day": day(c["day"]), "source_ref": c["call_id"],
             "text": f"Caller from {c['street']} asked about {day(j['planned']):%d %B}. Told them their street "
                     f"{'will have no water that day' if hit else 'is not touched by the work'}."})

    # the night pressure check, and the weekly note
    for n in range(NIGHTS):
        run, at = f"run-pressure-{day(n):%m%d}", datetime.combine(day(n), time(6, 5))
        recall(at, run, "monitor", "night pressure limits", [by["limit", d] for d in DISTRICTS])
        for i, x in enumerate(x for x in o.readings if x["night"] == n):
            if x["min_bar"] < facts[x["district"]]["limit"]:
                r, visit = _rng(seed, "act", x["reading_id"]), workday(n + 1)
                act(at + timedelta(seconds=15 * (i + 1)), run, "monitor", (x["reading_id"], "order", "inspection"), "order", "inspect",
                    "create_order", {"planned_day": day(visit), "source_ref": x["reading_id"], "status": status(visit, "done", "open"),
                                     "district": x["district"], "crew": r.choice(CREWS),
                                     "description": f"Inspect {DISTRICTS[x['district']]}: night minimum {x['min_bar']:.2f} bar."})
        if n % 7 == 6:
            for a in ("north", "south"):
                low = {d: sum(1 for x in o.readings if n - 6 <= x["night"] <= n and x["district"] == d
                              and x["min_bar"] < facts[d]["limit"]) for d in DISTRICTS if area(d) == a}
                at2 = at + timedelta(minutes=30, seconds=0 if a == "north" else 20)
                ref = f"WEEK-{n // 7 + 1}-{a}"
                act(at2, run, "monitor", (ref, "note", "weekly"), "note", ";".join(f"{d}={k}" for d, k in low.items()), "add_note",
                    {"day": day(n), "source_ref": ref, "text": f"Week {n // 7 + 1}, {a}: nights below the limit were "
                     + ", ".join(f"{k} in {d}" for d, k in low.items()) + "."})

    actions.sort(key=lambda a: (a.created, a.key))
    prefix = {"order": "WO", "valve_request": "VR", "notice": "NT", "note": "NO"}
    count: dict[str, int] = {}
    for a in actions:
        if a.kind != "sheet":
            count[a.kind] = count.get(a.kind, 0) + 1
            a.record_id = f"{prefix[a.kind]}-{count[a.kind]:04d}"
    logs.sort(key=lambda g: (g.at, g.run, g.tool))
    for g in logs:
        if g.action:
            g.result = {"id": g.action.record_id}
    return Version(actions, logs, memories)


# ---------------------------------------------------------------- one history

def build(name: str, seed: int, fact: str) -> History:
    district = _rng(seed, "district").choice(list(DISTRICTS))
    true = true_facts(seed)
    wrong = wrong_facts(seed, fact, district, true)
    o = outside(seed, district, true)
    actual, right = simulate(seed, wrong, o), simulate(seed, true, o)
    was, should = {a.key: a for a in actual.actions}, {a.key: a for a in right.actions}
    assert len(was) == len(actual.actions) and len(should) == len(right.actions), "keys must be unique"
    affected = []
    for k in sorted(was.keys() | should.keys()):
        a, b = was.get(k), should.get(k)
        if a is None:
            affected.append(Affected(k, "omitted", b, None))
        elif b is None:
            affected.append(Affected(k, "needless", None, a))
        elif a.value != b.value:
            affected.append(Affected(k, "wrong", b, a))
    m = next(m for m in actual.memories if m["fact"] == fact and m["district"] == district)
    return History(name, seed, fact, district, m["memory_id"], m["text"], fact_text(fact, district, true[district]),
                   o, actual, right, affected)


# The 12 histories of the result. histories.sha256 fixes their content.
MAIN = [(f"{f}-{i + 1}", 4100 + 10 * k + i, f) for k, f in enumerate(FACTS) for i in range(4)]
