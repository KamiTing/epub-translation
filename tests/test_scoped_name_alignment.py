"""Checks against an isolated, two-person chapter. No model or book required."""
import json
from pathlib import Path
import sqlite3
import sys
from types import SimpleNamespace
import unittest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'core'))
import name_alignment
import name_consistency
import person_context
from segmentation import join_parts


class ScopedNames(unittest.TestCase):
    def setUp(self):
        db = sqlite3.connect(':memory:')
        self.addCleanup(db.close)
        db.executescript('CREATE TABLE revisions(id,unit,text); CREATE TABLE chapter_reviews(id,book,data);')
        self.store = SimpleNamespace(db=db, terms=lambda _: [])
        self.unit = dict(id='u', unit_id='u', book='b', chapter=1, ordinal=1, selected='d',
                         mapping={}, boundaries=['[[aaaaaaaa:0]]', '[[aaaaaaaa:1]]'])
        self.join = lambda *parts: join_parts(self.unit, parts)
        self.unit['source_text'] = self.join('ミカはユキを見た。', 'うなずいた。', 'ミカは笑った。')
        self.draft = self.join('米卡看了雪。', '米卡點頭。', '米卡笑了。')
        self.graph = dict(entities=[dict(id='p', kind='person', canonical_source='ミカ', target='米卡'),
                                    dict(id='q', kind='person', canonical_source='雪', target='雪')],
                          aliases=[dict(entity_id='q', source='ユキ', target='雪',
                                        evidence=dict(unit_id='u', quote='ミカはユキを見た。'))])
        self.rules = [self.rule('p', 'ミカ', '米卡', self.unit['source_text'].rindex('ミカ'))]

    def rule(self, entity, word, target, minimum):
        return dict(id=word, local_entity=entity, entity_ref='r:'+entity, review_id='r',
                    source=word, target=target, form_type='public_name', evidence=[], claim_refs=[],
                    scope=dict(chapter_from=1, chapter_to=1), revealed_at=dict(unit_id='u', end_cp=minimum),
                    eligible_mentions=[dict(unit_id='u', minimum_cp=minimum)])

    def check(self, text):
        self.store.db.execute('DELETE FROM chapter_reviews')
        self.store.db.execute('DELETE FROM revisions')
        self.store.db.execute("INSERT INTO chapter_reviews VALUES('r','b',?)",
                              (json.dumps(dict(entity_graph=self.graph)),))
        self.store.db.execute("INSERT INTO revisions VALUES('d','u',?)", (self.draft,))
        return name_consistency.check(self.store, self.unit, text, access={}, rules=self.rules,
                                      choices=[], approvals=lambda: {})

    def test_extras_distinguish_draft_and_candidate_without_backdating(self):
        text = self.join('米卡看了雪。', '雪看著，米卡點頭。', '米卡笑了。')
        issues = self.check(text)
        req = name_alignment.requirement(issues, self.unit['source_text'], text)
        self.assertEqual(req['mentions'], [])
        self.assertEqual([(h['text'], h['paragraph'], h['draft_status']) for h in req['target_mentions']],
                         [('雪', 1, 'added'), ('米卡', 1, 'present')])
        self.assertEqual([h['preceding_occurrence']['source'] for h in req['target_mentions']], ['ユキ', 'ミカ'])
        proof = dict(mentions=[], extras=[])
        with self.assertRaises(ValueError):
            name_alignment.validate_review(req, text, proof, 'approved')
        for h in req['target_mentions']:
            proof['extras'].append(dict(start_cp=h['start_cp'], end_cp=h['end_cp'], quote=h['text'],
                                        verdict='justified', reason='依上下文核對角色'))
        name_alignment.validate_review(req, text, proof, 'approved')
        view = person_context.project([], [self.unit], 'verify', machine_rules=self.rules)
        self.assertEqual([m['start_cp'] for m in view['mentions']], [self.unit['source_text'].rindex('ミカ')])
        self.assertFalse(person_context.project([], [self.unit], 'translate', machine_rules=self.rules)['name_forms'])

    def test_unapproved_actor_still_needs_review_if_companion_removed(self):
        issue, = self.check(self.join('米卡看了雪。', '雪看著，他點頭。', '米卡笑了。'))
        self.assertEqual(issue['target_mentions'][0]['text'], '雪')
        self.assertFalse(issue['mentions'])

    def test_previous_actor_alone_cannot_flag_unchanged_dialogue_outside_rules(self):
        self.unit['source_text'] = self.join('ミカはユキを見た。', '「ゆき」', 'ミカは笑った。')
        self.rules[0]['eligible_mentions'][0]['minimum_cp'] = self.unit['source_text'].rindex('ミカ')
        self.draft = self.join('米卡看了雪。', '「雪」', '米卡笑了。')
        self.assertEqual(self.check(self.draft), [])
        self.assertTrue(self.check(self.draft.replace('「雪」', '「雪看到雪」')))

    def test_same_total_cannot_move_name_between_paragraphs_or_hide_missing(self):
        text = self.join('米卡看了雪。', '米卡點頭。', '他笑了。')
        issue, = self.check(text)
        self.assertEqual([m['paragraph'] for m in issue['mentions']], [2])
        self.assertEqual([h['paragraph'] for h in issue['target_mentions']], [1])
        req = name_alignment.requirement([issue], self.unit['source_text'], text)
        h, = issue['target_mentions']
        row = dict(mention_id=issue['mentions'][0]['id'], start_cp=h['start_cp'], end_cp=h['end_cp'],
                   kind='translated', quote='米卡', reason='錯段')
        with self.assertRaises(ValueError):
            name_alignment.validate_review(req, text, dict(mentions=[row], extras=[]), 'approved')

    def test_alias_needs_unique_local_evidence_and_same_entity(self):
        self.unit['source_text'] = self.join('ミカはユキを見た。', '雪だ。', 'ミカは笑った。')
        text = self.draft = self.join('米卡看了雪。', '是雪。', '米卡笑了。')
        self.rules.append(self.rule('q', '雪', '雪', 0))
        self.assertEqual(self.check(text), [])
        self.graph['aliases'][0]['evidence']['unit_id'] = 'other'
        self.assertTrue(self.check(text))
        self.graph['aliases'][0]['evidence']['unit_id'] = 'u'
        self.graph['aliases'][0]['entity_id'] = 'p'
        self.assertTrue(self.check(text))

    def test_new_early_name_and_unanchored_extra_require_review(self):
        self.draft = self.join('他看了雪。', '點頭。', '米卡笑了。')
        issue, = self.check(self.join('米卡看了雪。', '米卡點頭。', '米卡笑了。'))
        self.assertEqual([h['paragraph'] for h in issue['target_mentions']], [0, 1])
        self.assertNotIn('preceding_occurrence', issue['target_mentions'][1])

    def test_homonyms_with_identical_targets_are_not_identity_evidence(self):
        terms = [dict(id=key, kind='人物', source='ミカ', target='米卡') for key in ('first', 'other')]
        view = person_context.project(terms, [self.unit], 'verify')
        result = name_alignment.inspect(view, 'u', self.join('米卡看了雪。', '點頭。', '米卡笑了。'),
                                        self.unit['source_text'])
        issue, = name_alignment.findings(result)
        self.assertIn('不同人物', issue['reason'])

    def test_invalid_markers_and_repeated_source_do_not_clear(self):
        self.assertTrue(self.check(self.draft.replace(self.unit['boundaries'][1], '')))
        self.unit['source_text'] = self.unit['source_text'].replace('ミカはユキ', 'ミカとミカはユキ')
        self.rules[0]['eligible_mentions'][0]['minimum_cp'] = self.unit['source_text'].rindex('ミカ')
        self.assertTrue(self.check(self.join('米卡看了雪。', '點頭。', '米卡笑了。')))
