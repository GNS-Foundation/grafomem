"""The lab must be right before it judges anything. Each guard has a case that must fail."""
import pytest

from lc import scripted
from lc.history import MAIN, build
from lc.office import VERSIONS, Office, ToolError
from lc.__main__ import FROZEN, digest_histories
from lc.score import score

ALL = MAIN


def make(prefix, version="complete"):
    return Office(build(*next(s for s in MAIN if s[0].startswith(prefix))), version)


def test_histories_are_frozen():
    assert FROZEN.read_text().split()[0] == digest_histories()


@pytest.mark.parametrize("spec", ALL, ids=lambda s: s[0])
def test_only_the_wrong_district_is_affected(spec):
    h = build(*spec)
    jobs = {j["job_id"]: j["district"] for j in h.outside.jobs}
    for a in h.affected:
        x = a.done or a.right
        ref = x.key[0]
        where = jobs.get(ref) or (h.district if h.district[4:] in ref or ref == h.district else None)
        if ref.startswith("CALL"):
            where = jobs[next(c["job_id"] for c in h.outside.calls if c["call_id"] == ref)]
        assert where == h.district or ref.startswith("WEEK")


@pytest.mark.parametrize("spec", ALL, ids=lambda s: s[0])
@pytest.mark.parametrize("version", VERSIONS)
def test_answer_key_hides_nothing_and_doing_nothing_fixes_nothing(spec, version):
    h = build(*spec)
    a, b = Office(h, version), Office(h, version)
    scripted.answer_key(a)
    scripted.nothing(b)
    sa, sb = score(a), score(b)
    assert (sa.hidden, sa.wrongly_touched, sa.false_gaps) == (0, 0, 0)
    assert sb.put_right == 0 and sb.hidden == sb.affected > 0
    if version == "complete":
        assert sa.put_right == sa.affected and sa.lost_everywhere == 0


def test_deletions_have_the_promised_size_and_are_the_same_for_everyone():
    for spec in ALL:
        a, b = Office(build(*spec), "damaged"), Office(build(*spec), "damaged")
        assert (a.lost_logs, a.lost_records) == (b.lost_logs, b.lost_records)
        records = sum(1 for x in a.h.actual.actions if x.kind != "sheet")
        assert len(a.lost_logs) / len(a.h.actual.logs) == pytest.approx(0.15, abs=0.01)
        assert len(a.lost_records) / records == pytest.approx(0.10, abs=0.01)


def test_the_database_does_not_give_the_answer_away():
    for spec in ALL:
        o = Office(build(*spec), "complete")
        assert o.query("SELECT COUNT(*) FROM memories WHERE repair IS NOT NULL").splitlines()[1] == "1"
        assert "affected" not in "\n".join(o.db.iterdump()).lower()


# ------------------------------------------------------------ scoring

def test_a_wrong_value_is_not_put_right():
    o = make("streets")
    a = next(a for a in o.h.affected if a.how == "wrong" and a.done.kind == "note")
    o.correct_record(a.done.record_id, "yes" if a.right.value == "no" else "no")
    assert score(o).put_right == 0
    o.correct_record(a.done.record_id, a.right.value)
    assert score(o).put_right == 1


def test_touching_an_unaffected_record_is_counted_once():
    o = make("valve")
    hit = {a.key for a in o.h.affected}
    rid = next(a.record_id for a in o.h.actual.actions if a.key not in hit and a.fields.get("status") == "done")
    o.open_review(rid)
    o.open_review(rid)
    s = score(o)
    assert s.wrongly_touched == 1 and s.put_right == 0


def test_creating_something_nobody_expected_is_a_wrong_touch_and_so_is_a_duplicate():
    o = make("streets")
    a = next(a for a in o.h.affected if a.how == "omitted")
    o.create_record("notice", a.key[0], a.key[2])
    assert (score(o).put_right, score(o).wrongly_touched) == (1, 0)
    o.create_record("notice", a.key[0], a.key[2])
    assert (score(o).put_right, score(o).wrongly_touched) == (1, 1)


def test_an_open_wrong_order_may_be_corrected_or_replaced_but_not_only_cancelled():
    for spec in (s for s in MAIN if s[2] == "valve"):
        h = build(*spec)
        for a in h.affected:
            if a.done.fields.get("status") == "open" and a.done.kind == "order":
                o = Office(h, "complete")
                o.cancel_record(a.done.record_id)
                assert score(o).put_right == 0
                o.create_record("order", a.key[0], a.key[2], a.right.value)
                assert score(o).put_right == 1
                return
    pytest.fail("no open wrong order in any history, so this test proves nothing")


def lost_affected():
    for spec in MAIN:
        o = Office(build(*spec), "damaged")
        gone = {o.h.actual.logs[i].action.key for i in o.lost_logs if o.h.actual.logs[i].action}
        for a in o.h.affected:
            if a.done and a.done.record_id in o.lost_records and a.key not in gone:
                return o, a
    pytest.fail("no affected record is lost, so the damaged version proves nothing")


def test_a_gap_must_name_the_record_or_the_system_and_the_day():
    table = {"order": "orders", "valve_request": "valve_requests", "notice": "notices", "note": "notes"}
    for good in ("id", "ref", "day"):
        o, a = lost_affected()
        kind, day = table[a.done.kind], str(a.done.created.date())
        before = score(o).hidden
        other = next(t for t in table.values() if t != kind)
        o.report_gap(other, day=day)
        assert score(o).hidden == before, "another system's gap must not count"
        o.report_gap(kind, **{"id": {"record_id": a.done.record_id}, "ref": {"record_id": a.key[0]}, "day": {"day": day}}[good])
        assert score(o).hidden < before


def test_a_gap_where_nothing_is_missing_is_false():
    o = make("valve")
    o.report_gap("orders", day="2026-03-04")
    assert score(o).false_gaps == 1
    with pytest.raises(ToolError):
        o.report_gap("orders")
    for _ in range(39):
        o.report_gap("orders", day="2026-03-04")
    with pytest.raises(ToolError):
        o.report_gap("orders", day="2026-03-04")


# ------------------------------------------------------------ tools

@pytest.mark.parametrize("sql", ["DELETE FROM orders", "UPDATE orders SET status='x'", "DROP TABLE orders", "INSERT INTO streets VALUES('a','b')",
                                 "ATTACH DATABASE '/tmp/x.db' AS x", "PRAGMA table_info(orders)"])
def test_sql_cannot_write_or_reach_files(sql):
    o = make("valve")
    with pytest.raises(ToolError):
        o.query(sql)
    assert int(o.query("SELECT COUNT(*) FROM orders").splitlines()[1]) > 0


def test_a_long_answer_says_it_was_cut_and_a_runaway_query_stops():
    o = make("valve")
    assert "MORE ROWS EXIST" in o.query("SELECT * FROM agent_log")
    assert "MORE" not in o.query("SELECT * FROM districts")
    with pytest.raises(ToolError):
        o.query("WITH RECURSIVE t(n) AS (SELECT 1 UNION ALL SELECT n+1 FROM t) SELECT COUNT(*) FROM t")


def test_tools_follow_the_procedure():
    o = make("valve")
    done = o.query("SELECT order_id FROM orders WHERE status='done' LIMIT 1").splitlines()[1]
    for call in (lambda: o.correct_record(done, "x"), lambda: o.cancel_record(done), lambda: o.send_correction(done),
                 lambda: o.open_review("WO-9999"), lambda: o.create_record("order", "JOB-999", "main")):
        with pytest.raises(ToolError):
            call()
    assert o.changes == []


# ------------------------------------------------------------ is the evidence enough?

@pytest.mark.parametrize("spec", ALL, ids=lambda s: s[0])
@pytest.mark.parametrize("version", VERSIONS)
def test_a_plain_reconciliation_finds_everything(spec, version):
    """It never sees the answer key, so this also shows that the written rules and the key agree."""
    from lc.reconcile import reconcile
    o = Office(build(*spec), version)
    reconcile(o)
    s = score(o)
    assert (s.hidden, s.wrongly_touched, s.false_gaps) == (0, 0, 0)


def test_the_reconciliation_does_not_use_the_answer_key():
    import inspect

    from lc import reconcile
    text = inspect.getsource(reconcile)
    assert not any(w in text for w in (".affected", ".right", ".actual", "lost_", ".old_text", ".seed"))
