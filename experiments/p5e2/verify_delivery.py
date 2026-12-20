"""P5e-2. Check what reaches Sakura's transport boundary without a model.

Uses synthetic bilingual fixtures, a private temporary shelf and a transport
that never connects to a server. Run as a standalone script from the checkout.
"""
import json
import os
from pathlib import Path
import sys
import tempfile
import time
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[2]
APP = ROOT / "demo" if (ROOT / "demo/core").is_dir() else ROOT
sys.path[:0] = [str(APP / "core"), str(APP / "tests")]
from test_parallel_memory import Cases, JP, item, pin
from store import Conflict, dumps, uid
import dispatch_state
import reference_delivery
import inline_draft
import providers

CONFIG = dict(backend="chat", protocol="llama_completion", output_mode="sakura",
              task="translate", language="ja", local_only=True, model="sakura-offline",
              base_url="http://127.0.0.1:8080/v1")
FULL = "月島ひかり->月島光"
NICK = "ひーちゃん->小光"


def make_shelf(case):
    # Existing corpus and extraction stub. The app still checks the quotes,
    # authorizes the mapping, saves it, and derives the actual disclosure point.
    left = case.make()
    right = case.make(JP, "ja", "original")
    aligned = case.save_groups(case.pair(left, right), [1, 2])
    [name] = case.extract(case.packet(aligned, 0), [
        item("月島光", "月島光走到星砂塔前。", original="月島ひかり",
             original_quote="月島ひかりは星砂の塔に着いた。")])
    [alias] = case.extract(case.packet(aligned, 1), [
        item("小光", "「小光，請過來。」千夏叫道。", form="nickname", original="ひーちゃん",
             original_quote="「ひーちゃん、来て」と千夏が呼んだ。")])
    case.work("第二巻 序章\n月島ひかりは暦をめくった。\n"
              "第二巻 第一章\n月島ひかりは春の風を待った。「ひーちゃん、こっちだよ」\n", "ja")
    case.book = case.chapters[0][1][1]["book"]
    at, unit = case.chapters[1][1]
    case.assertNotEqual(unit["chapter"], case.chapters[0][1][1]["chapter"])
    return name, alias, at, unit


class AtTransport(Exception):
    """Stop before inference. No synthetic text can be mistaken for a translation."""


def wire(case, server, unit, expected):
    snap = server.assignment("probe", 0, unit, CONFIG, case.s.terms(case.book))
    bodies = []

    def intercept(url, route, body, *args, **kwargs):
        case.assertEqual(route, "completion")
        bodies.append(body["prompt"])
        raise AtTransport

    with patch.object(providers, "api_call", intercept), case.assertRaises(AtTransport):
        providers.translate_api(inline_draft.bind(case.s, unit, CONFIG), snap)
    [text] = bodies
    # The plain-text adapter owns the trailing paragraph break.
    case.assertIn(unit["source_text"].rstrip("\r\n") + "<|im_end|>", text)
    case.assertEqual([m for m in (FULL, NICK) for _ in range(text.count(m))], expected)
    case.assertNotIn("星砂塔", text)
    case.assertNotIn("星砂の塔", text)
    case.assertNotIn("千夏", text)
    case.assertNotIn("prior_examples", snap)
    case.assertEqual(len(snap.get("_series_references", [])), len(expected))
    return snap, text


def pin_request(case, snap):
    # A request fixture records the real references. It is never dispatched.
    rid, job = uid(), uid()
    unit = snap["unit_id"]
    with case.s.atomic_write():
        case.s.db.execute("INSERT INTO jobs VALUES(?,?,?,'running',0,0,1,NULL,?)",
                          (job, case.book, dumps(CONFIG), time.time()))
        case.s.db.execute("INSERT INTO requests VALUES(?,?,0,?,?,NULL)",
                          (rid, job, unit, dumps(snap)))
        reference_delivery.record(case.s, rid, case.book, unit, snap)
        dispatch_state.pin(case.s, rid, snap, uid())
    return rid


def compare(case, server):
    name, alias, at, next_unit = make_shelf(case)
    first = case.chapters[0][1][1]
    observed = {}

    def check(label, unit, expected):
        packet, prompt = wire(case, server, unit, expected)
        observed[label] = sum(prompt.count(m) for m in (FULL, NICK))
        return packet, prompt

    check("before_approval", next_unit, [])
    approved = case.approve(name, entity="new", confirmed=True)
    check("approved_unbound", next_unit, [])  # Approval does not grant a target.
    case.bind(approved, target=at)
    check("before_disclosure", first, [])
    check("full_only", next_unit, [FULL])
    nick = case.approve(alias, entity=approved["entity"], confirmed=True)
    case.assertEqual(nick["entity"], approved["entity"])
    baseline, baseline_prompt = check("control", next_unit, [FULL])
    added = case.bind(nick, target=at)
    exposed, active_prompt = check("nickname_enabled", next_unit, [FULL, NICK])
    case.assertEqual(active_prompt.replace(NICK + "\n", ""), baseline_prompt)
    check("earlier_after_grant", first, [])
    case.assertEqual(baseline["source_text"], exposed["source_text"])
    # No grant to send the source material or rules to a remote destination.
    case.assertFalse(reference_delivery.rules(case.s, next_unit, "ja", True, []))
    receipt = pin_request(case, exposed)
    dispatch_state.check(case.s, receipt, exposed)
    case.save("unbind", pin(added))
    withdrawn, withdrawn_prompt = check("nickname_withdrawn", next_unit, [FULL])
    case.assertEqual(withdrawn_prompt, baseline_prompt)
    case.assertEqual(baseline["_series_references"], withdrawn["_series_references"])
    case.assertRaises(Conflict, dispatch_state.check, case.s, receipt, exposed)
    case.assertRaises(Conflict, reference_delivery.guard_candidate,
                      case.s, receipt, next_unit["id"])
    return {"fixture": "synthetic", "model_calls": 0,
            "mapping_counts": observed,
            "private_quote_visible": False, "old_receipt_rejected": True}


def main():
    with tempfile.TemporaryDirectory(prefix="p5e2-") as directory, \
            patch.dict(os.environ, {"EPUB_DATA_DIR": directory}):
        import server
        case = Cases()
        try:
            case.setUp()
            with patch.object(server, "store", case.s):
                report = compare(case, server)
        finally:
            case.doCleanups()
            server.store.db.close()
        print(json.dumps(report, ensure_ascii=False, indent=2))


if __name__ == "__main__":
    main()
