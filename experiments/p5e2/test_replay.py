"""Synthetic fixtures only. Run python -B -m unittest discover -s experiments/p5e2."""
from dataclasses import replace
import unittest

from replay import Desk, Group, Rule, deliver, digest, effect, integrate


class ReplayTests(unittest.TestCase):
    source = "門番を呼んだ。\n窓はまだ閉じている。\n雨が降った。"
    selected = "叫來老陳。\n窗已打開。\n下雨了。"
    proposal = "叫來門衛。\n窗仍關著。\n落雨了。"
    groups = (Group("title", "A", 1, "門番を呼んだ。", "hold"),
              Group("state", "A", 2, "窓はまだ閉じている。", "reuse"),
              Group("style", "C", 3, "雨が降った。", "keep"))

    def apply(self, groups=None, votes=None, protected=False, source=None, proposal=None, pin=None):
        inputs = [source or self.source, self.selected, proposal or self.proposal]
        return integrate(*inputs, pin or digest(inputs), groups or self.groups, votes or {},
                         protected=protected)

    def test_new_version_has_no_votes(self):
        old = {"audit": {"target_hash": digest(self.proposal), "verdict": "approved"},
               "recheck": {"target_hash": digest(self.selected), "verdict": "approved"}}
        plan = self.apply(votes=old)
        self.assertEqual(plan["working"], "叫來老陳。\n窗仍關著。\n下雨了。")
        self.assertEqual(plan["selected"], self.selected)
        self.assertEqual(plan["candidate"], self.proposal)
        self.assertEqual(plan["missing"], ["audit", "recheck"])
        self.assertEqual(plan["blockers"], ["title"])
        self.assertEqual(len(plan["attempts"]), 1)
        self.assertFalse(plan["eligible"])

    def test_hold_protection_and_votes_independent(self):
        target = digest(self.apply()["working"])
        current = {s: {"target_hash": target, "verdict": "approved"} for s in ("audit", "recheck")}
        self.assertFalse(self.apply(votes=current)["eligible"])
        safe = self.groups[1:]
        self.assertTrue(self.apply(safe, current)["eligible"])
        self.assertFalse(self.apply(safe, current, protected=True)["eligible"])
        current["recheck"]["verdict"] = "rejected"
        self.assertFalse(self.apply(safe, current)["eligible"])

    def test_no_guess_or_retry(self):
        for plan in (self.apply(self.groups + (self.groups[1],)),
                     self.apply(source=self.source.replace("まだ", "")),
                     self.apply(proposal=self.proposal.replace("\n", "")),
                     self.apply(pin=digest("older"))):
            self.assertEqual(plan["working"], self.selected)
            self.assertEqual(plan["candidate"][:4], self.proposal[:4])
            self.assertFalse(plan["eligible"])
            self.assertTrue(plan["blockers"])

    def test_manual_confirmation_is_per_version(self):
        def validate(text):
            if text.count("\n") != self.source.count("\n"):
                raise ValueError
        desk = Desk(self.source, self.proposal, {"initial": self.selected}, validate)
        self.assertEqual(set(desk.view()), {"source", "main"})
        self.assertEqual(desk.view("initial")["initial"], self.selected)
        self.assertRaises(ValueError, desk.edit, "…")
        desk.ask("窗戶是什麼狀態？")
        self.assertFalse(desk.complete)
        desk.confirm()
        self.assertTrue(desk.complete)
        desk.edit(desk.main + "\u3000")
        self.assertFalse(desk.complete)

    def test_scope_exception_ambiguity_and_withdrawal(self):
        full = Rule("a", "早川", "早川", 2, 3, "record", True)
        short = Rule("a", "早ちゃん", "小早", 2, 2, "record", True)
        pending = replace(full, identity="b", approved=False)
        rules = [full, short, pending]
        self.assertIs(deliver(rules, "a", short.form, 2), short)
        self.assertIsNone(deliver(rules, "a", short.form, 3))
        self.assertIsNone(deliver(rules, "a", full.form, 1))
        self.assertIsNone(deliver(rules, "b", full.form, 2))
        self.assertIsNone(deliver(rules + [replace(full, target="早")], "a", full.form, 2))
        rules.remove(short)
        self.assertIsNone(deliver(rules, "a", short.form, 2))
        self.assertIs(deliver(rules, "a", full.form, 2), full)

    def test_separate_effect_labels(self):
        ok = Rule("a", "森", "森", 1, 2, "record", True)
        for created, approved, sent, used, label in [
            (False, False, None, None, "not_created"),
            (True, False, None, None, "unapproved"),
            (True, True, None, "森", "not_retrieved"),
            (True, True, ok, None, "effect_unmeasured"),
            (True, True, ok, "林", "misused"),
            (True, True, ok, "森", "correct"),
            (True, False, None, "林", "unauthorized_spread"),
        ]:
            self.assertEqual(effect("森", sent, used, created=created, approved=approved), label)
