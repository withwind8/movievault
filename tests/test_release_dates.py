"""Wikidata 最早上映日期校正器测试（不访问网络）。"""
from __future__ import annotations

from app.release_dates import WikidataReleaseLookup


def _bindings(rows):
    return {"results": {"bindings": rows}}


def _val(value):
    return {"type": "literal", "value": value}


def test_lookup_picks_earliest_country_release_and_skips_premiere():
    queries = []

    def fake_fetch(query):
        queries.append(query)
        if "P4529" in query:
            return _bindings([
                # 首映礼（希腊剧院，非国家）应被排除
                {"sid": _val("2131459"), "date": _val("2008-06-21T00:00:00Z"),
                 "prec": _val("11"), "place": {"type": "uri", "value": "http://www.wikidata.org/entity/Q5601897"}},
                {"sid": _val("2131459"), "date": _val("2008-06-27T00:00:00Z"),
                 "prec": _val("11"), "place": {"type": "uri", "value": "http://www.wikidata.org/entity/Q30"}},
                {"sid": _val("2131459"), "date": _val("2008-07-03T00:00:00Z"),
                 "prec": _val("11"), "place": {"type": "uri", "value": "http://www.wikidata.org/entity/Q159"}},
                # 仅精确到年（precision=9）不采用
                {"sid": _val("1297223"), "date": _val("1992-01-01T00:00:00Z"),
                 "prec": _val("9"), "place": {"type": "uri", "value": "http://www.wikidata.org/entity/Q148"}},
            ])
        return _bindings([
            {"place": {"type": "uri", "value": "http://www.wikidata.org/entity/Q30"}},
            {"place": {"type": "uri", "value": "http://www.wikidata.org/entity/Q159"}},
        ])

    lookup = WikidataReleaseLookup(fetch=fake_fetch, sleep=lambda _: None)
    result = lookup.lookup(["2131459", "1297223", "1297223"])
    assert result == {"2131459": "2008-06-27"}
    assert any("P4529" in q for q in queries)
    assert any("Q30" in q and "Q159" in q for q in queries)
    # 重复 ID 去重
    assert queries[0].count('"1297223"') == 1


def test_lookup_keeps_dates_without_place_and_returns_none_on_failure():
    def fake_fetch(query):
        if "P4529" in query:
            return _bindings([
                {"sid": _val("1"), "date": _val("1994-09-23T00:00:00Z"),
                 "prec": _val("11")},
            ])
        return _bindings([])

    lookup = WikidataReleaseLookup(fetch=fake_fetch, sleep=lambda _: None)
    assert lookup.lookup(["1"]) == {"1": "1994-09-23"}

    def failing(query):
        raise RuntimeError("network down")

    failing_lookup = WikidataReleaseLookup(fetch=failing, retries=0, sleep=lambda _: None)
    assert failing_lookup.lookup(["1"]) is None
    assert failing_lookup.lookup([]) == {}


def test_lookup_rejects_invalid_dates_and_batches():
    calls = []

    def fake_fetch(query):
        calls.append(query)
        # 第二批（ID "2"）返回空
        if '"2"' in query:
            return _bindings([])
        return _bindings([
            {"sid": _val("1"), "date": _val("2001-02-30T00:00:00Z"), "prec": _val("11")},
        ])

    lookup = WikidataReleaseLookup(fetch=fake_fetch, batch_size=1, sleep=lambda _: None)
    assert lookup.lookup(["1", "2"]) == {}
    assert len(calls) == 2
