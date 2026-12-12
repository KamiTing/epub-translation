"""Recalculate the B02 tables from de-identified trials, without a model or a book."""
import json
from pathlib import Path
from statistics import median

def verify(data):
    cases = data["trials"]
    routes = {"sakura", "galtransl", "basalt", "json", "plain"}
    groups = {(m, c) for m in routes for c in ("free", "terms")}
    expected = {(m, c, i) for m, c in groups for i in (1, 2, 3)}
    assert len(cases) == 30 and {(x["mode"], x["condition"], x["index"]) for x in cases} == expected
    assert len(data["checks"]) == 12 and len(data["summary"]) == len(groups)
    assert {(x["mode"], x["condition"]) for x in data["summary"]} == groups
    for x in cases:
        assert x["input_lines_exact"] and x["count"] == sum(x["batches"]) == data["sample"]["paragraphs"]
        assert x["calls"] == len(x["batches"]) and x["saved"] and not x["marker_leaks"]
        assert x["annotations"] == 3 and 0 <= x["source_only"] <= x["annotations"]
        assert x["before_after_sent"] == (x["mode"] in ("basalt", "json")) and not x["readonly_echoes"]
        assert x["exported"] == 2 * int(x["selected"]) and x["selected"] == (x["conflicts"] == 0)
        assert len(x["points"]) == 12 and all(p in (0, 1) for p in x["points"])
        assert x["quality"] == sum(x["points"])
        assert x["consistent"] == x["alias_hits"] + 10 and x["same_name"] == (x["consistent"] == 18)
        if x["condition"] == "terms":
            assert 0 <= x["term_hits"] <= data["sample"]["glossary_positions"]
        else:
            assert x["term_hits"] is None and x["term_extras"] is None
        assert x["seconds"] >= x["elapsed_api"] > 0 and x["input_tokens"] > 0 and x["output_tokens"] > 0
    first = [x for x in cases if x["position"] == "first"]
    assert len(first) == 15
    for x in first:
        pair = [y for y in cases if (y["mode"], y["index"]) == (x["mode"], x["index"])]
        assert {y["position"] for y in pair} == {"first", "second"}
        assert len({y["load_seconds"] for y in pair}) == 1
    for field, measured in data["totals"].items():
        rows = first if field == "load_seconds" else cases
        assert round(sum(x[field] for x in rows), 4) == measured, field
    for item in data["summary"]:
        group = [x for x in cases if (x["mode"], x["condition"]) == (item["mode"], item["condition"])]
        assert len(group) == 3
        for field, reported in item["median"].items():
            assert round(median(x[field] for x in group), 4) == reported, field
        for field, reported in item["totals"].items():
            assert sum(x[field] for x in group) == reported, field
        assert min(x["seconds"] for x in group) == item["min_seconds"]
        assert max(x["seconds"] for x in group) == item["max_seconds"]
    probes = data["truncation_checks"]
    assert len(probes) == 2 and sum(bool(x["paused"]) for x in probes) == 1
    for x in probes:
        assert x["complete"] and x["unchanged_prefix"] and 0 < x["accepted_prefix"] < 22
        assert x["continued_ids"] == list(range(x["accepted_prefix"] + 1, 23))
        if x["paused"]:
            assert x["paused"] == dict(status="paused", revisions=0, receipts=0, calls=1, prefix=x["accepted_prefix"])
    print("B02 OK. 30 trials, 10 groups, 2 truncation probes.")
    print(json.dumps(data["totals"], ensure_ascii=False))

if __name__ == "__main__":
    if not __debug__:
        raise RuntimeError("Do not run this verification with -O.")
    verify(json.loads(Path(__file__).with_name("results.json").read_text(encoding="utf-8")))
