"""Guard selected passages without giving their candidates or graph any rights."""
from copy import deepcopy
import sqlite3
import unittest

import book_pipeline
import chapter_products
import check_targets
import fact_memory
import review_alignment
from reuse_evidence import fingerprint
from selected_links import _qualified_pair
from store import dumps, Store


class Manuscript(unittest.TestCase):
    # Fictional data. One adapter-aligned unit and two independent local
    # receipts exercise the same read path as a saved chapter, offline.
    rows = Store.rows

    def unit(self, key):
        self.assertEqual(key, 'u')
        return self.source

    def setUp(self):
        self.db = sqlite3.connect(':memory:')
        self.addCleanup(self.db.close)
        self.db.row_factory = sqlite3.Row
        self.db.executescript("""
            CREATE TABLE book_pipelines(id, book, state, created);
            INSERT INTO book_pipelines VALUES('run','book','done',1);
            CREATE TABLE chapter_reviews(id, book, data, snapshot);
            CREATE TABLE pipeline_chapters(run, chapter, review, stage, audit, recheck, result);
            CREATE TABLE pipeline_checks(run, chapter, stage, request, data);
            CREATE TABLE requests(id, receipt, snapshot);
            CREATE TABLE revisions(id, unit, text, request);
            CREATE TABLE provider_artifacts(id, request, kind, data);
            CREATE TABLE machine_resolution_attempts(run, chapter, review, unit, result);
            CREATE TABLE human_decisions(book, item, action);
            CREATE TABLE review_findings(review, unit, state, candidate);
        """)
        self.src = ['「ハル、行こう」', '木村が遥に話しかけた。', '遥は傘を広げた。', '「ハル、まだか」',
                    '「木村、すぐ行くよ」', 'まだだろう、と遥は合図を待っていた。', '木村は遥が待っていることに気づいた。',
                    '静かに待ってくれるので、木村は頷いた。', '二人は同僚のように話した。', '友人としては、自然だ。']
        self.dst = ['「遙，走吧。」', '木村對遙說。', '遙撐開傘。', '「遙，還沒好嗎？」',
                    '「木村，馬上來。」', '大概還沒吧，遙等著信號。', '木村發現遙正等著。',
                    '她靜靜等著，木村點了頭。', '兩人交談得像同事一般。', '以朋友而言，這很自然。']
        self.targets = [(0, 'who'), (3, 'who')]
        self.patch = None
        self.veto = {}
        self.flags = {}

    def save(self):
        source, target = ''.join(self.src), ''.join(self.dst)
        self.source = dict(id='u', book='book', chapter=0, source_sha256='sha', source_text=source,
                           selected='s', version=1, mapping={})
        self.db.execute("INSERT INTO revisions VALUES ('s','u',?,'translation')", (target,))
        adapter = review_alignment.adapter_manifest('u', self.src, self.dst, {})
        self.db.execute("INSERT INTO provider_artifacts VALUES (1,'translation','aligned_output',?)", (dumps(adapter),))
        alignment = review_alignment.saved_manifest(self, self.source, {'request':'translation', 'text':target})
        snap = dict(_book='book', source_language='ja', target_language='zh-TW',
                    _sources={'u':dict(text=source, source_sha256='sha', part_alignment=alignment)},
                    _scene_index={'u':dict(chapter=0, scene=1, position=0, reason='章首', disclosure=False)},
                    draft_chapters=[dict(units=[dict(unit_id='u', revision='s', version=1, editable_translation=target)])])

        def quote(n):
            return dict(unit_id='u', quote=self.src[n])

        def position(n):
            a, b = alignment['spans'][n]['source_cp']
            return dict(unit_id='u', start_cp=a, end_cp=b)

        def claim(key, kind, actor, obj, statement, *rows):
            return dict(id=key, kind=kind, subject=actor, object=obj, statement=statement,
                        certainty='contextual' if kind in ('same_person','relation') else 'explicit',
                        evidence_refs=list(map(str, rows)))

        claims = [claim('a', 'attribute', 'a1', '傘', '遙撐開傘。', 2),
                  claim('b', 'attribute', 'b1', '木村', '木村開口。', 1),
                  claim('who', 'same_person', 'a1', 'ハル', '受話人為遙。', 0, 1),
                  claim('event', 'event', 'a1', '合図', '遙等著信號。', 5),
                  claim('ally', 'relation', 'a1', 'b1', '兩人一起行動。', 1, 8, 9)]
        ev = [dict(position(n), id=str(n), quote=src) for n, src in enumerate(self.src)]
        self.facts = dict(claims=claims, evidence=ev, entity_dependencies={'a1':['a'],'b1':['b']},
                          alias_bindings=[dict(entity_id='a1', source='ハル', claim_ref='who')],
                          relation_claims={dumps(['a1','ally_of','b1']):'ally'}, summary_sentences=[], pending_forms=[])
        graph = dict(entities=[dict(id='a1', kind='person', canonical_source='遥', target='遙', evidence=quote(2)),
                               dict(id='b1', kind='person', canonical_source='木村', target='木村', evidence=quote(1))],
                     aliases=[dict(entity_id='a1', source='ハル', target='遙', form_type='short_name',
                                   scope='chapter', evidence=quote(0))],
                     relations=[dict(subject_id='a1', predicate='ally_of', object_id='b1', certainty='contextual',
                                     evidence=quote(8))],
                     claims=[dict(c, evidence=quote(int(c['evidence_refs'][0]))) for c in claims])
        if self.flags.get('duplicate'):
            graph['aliases'].append(dict(graph['aliases'][0], entity_id='b1'))
        links = [dict(position(n), claim_refs=[ref]) for n, ref in self.targets]
        candidates = []
        proposed = target
        if self.patch:
            n, before, after = self.patch
            patch = dict(unit_id='u', evidence=self.src[n], before=before, after=after)
            proposed = target.replace(before, after)
            candidates = [dict(unit_id='u', text=proposed, finding=dict(patches=[patch]))]
            self.db.execute("INSERT INTO revisions VALUES ('c','u',?,NULL)", (proposed,))
            self.db.execute("INSERT INTO review_findings VALUES ('r','u','generated','c')")
        data = dict(entity_graph=graph, fact_graph=self.facts, text_dependencies=links, candidates=candidates)
        self.db.execute("INSERT INTO chapter_reviews VALUES ('r','book',?,?)", (dumps(data), dumps(snap)))
        fact_memory.save(self, 'r', 'book', self.facts)
        fact_memory.activate(self, 'r', {'a','b'})
        items = book_pipeline.items(graph)
        products = dict(review='r', graph_pending=False,
                        text=dict(dependencies=links, waiting={'u':links}, ready_units=[], total=1, state='waiting'),
                        memory=dict(approved_ids=['a','b'], state='partial', published=2, pending_ids=['claims:who'],
                                    summary_ids=[], summary_total=0), publication=dict(state='not_checked'))
        basis = {k:self.source[k] for k in ('selected','version','source_sha256')}
        self.result = dict(products=products, workflow=dict(audit=True, recheck=True, adoption='automatic', review_mode='machine'),
                           cross_chapter_conflict=False, pending_relationships=items,
                           obligations=dict(basis={'u':basis}, targets=['u'], review='r'),
                           unit_outcomes={'u':dict(reason='await_claim', checks_reason='machine_verified', dependencies=links)})
        proofs = {c['id']:dict(claim=c, support=[ev[int(k)] for k in c['evidence_refs']], counter=[])
                  for c in claims}
        if self.flags.get('counter'):
            proofs['who']['counter'] = [ev[3]]
        checks = []
        for stage in ('audit','recheck'):
            packet = deepcopy(snap)
            packet.update(_check_review='r', _fact_review='r', check_stage=stage, check_items=[], proofs=proofs)
            packet['draft_chapters'][0]['units'][0].update(proposed_translation=proposed)
            votes = []
            for item in items + [dict(kind='unit', id='unit:u', unit_id='u')]:
                key = item['id']
                tested = item.get('value', proposed)
                version = check_targets.version(stage, key, tested, 'sha' if key=='unit:u' else None)
                packet['check_items'].append(dict(item, target_version=version, proof_ids=list(proofs)))
                verdict = 'rejected' if key=='aliases:0' and stage=='recheck' else 'approved'
                citation = item.get('value', {}).get('evidence', quote(0))
                if key == 'claims:who' and stage == 'recheck':
                    citation = quote(1)
                if stage == 'recheck' and key in self.veto:
                    verdict, n = self.veto[key]
                    citation = quote(n)
                votes.append(dict(id=key, verdict=verdict, target_hash=fingerprint(tested),
                                  target_version=version, evidence=citation))
            raw = dumps(dict(decisions=votes))
            checks.append(raw)
            self.db.execute("INSERT INTO pipeline_checks VALUES ('run',0,?,?,?)", (stage, stage, raw))
            self.db.execute("INSERT INTO requests VALUES (?,?,?)",
                            (stage, dumps(dict(check_id=stage, saved=True)), dumps(packet)))
        self.db.execute("INSERT INTO pipeline_chapters VALUES ('run',0,'r','done',?,?,?)",
                        (*checks, dumps(self.result)))

    def status(self):
        blocked, local = chapter_products.selected_dependencies(self, self.result)
        return [v['start_cp'] for v in blocked.get('u', ())], [v['reason'] for v in local.get('u', ())]

    def test_local_position_has_no_graph_or_candidate_authority(self):
        self.save()
        original = deepcopy(self.result)
        changes = self.db.total_changes
        self.assertEqual(self.status(), ([], ['same_person_local'] * 2))
        local = {}
        status, held = chapter_products.display(self, self.result, {}, True, local=local)
        self.assertEqual((status['ready'], status['dependent'], len(local['u']), held), (0, 0, 2, {}))
        self.assertIn('u', chapter_products.holds(self, dict(book='book'), 0, None, ['u']))
        self.assertEqual(chapter_products.approved_now(self, self.result), {'a','b'})
        self.assertEqual(original, self.result)
        self.assertEqual(changes, self.db.total_changes)
        self.assertIn('u', chapter_products.selected_dependencies(self, self.result, valid=False)[0])

    def test_ambiguous_alias_is_held(self):
        self.flags['duplicate'] = True
        self.save()
        self.assertFalse(self.status()[1])

    def test_different_reply_does_not_inherit_anchor(self):
        self.src[4], self.dst[4] = '「はい」', '「好的。」'
        self.save()
        self.assertEqual(self.status(), ([len(''.join(self.src[:3]))], ['same_person_local']))

    def test_identity_rejection_and_counterevidence_win(self):
        self.veto['claims:who'] = ('rejected', 1)
        self.save()
        self.assertFalse(self.status()[1])

    def test_counter_in_only_delivered_proof_wins(self):
        self.flags['counter'] = True
        self.save()
        self.assertFalse(self.status()[1])

    def test_rejected_use_does_not_release(self):
        self.veto['unit:u'] = ('rejected', 0)
        self.save()
        self.assertIn(0, self.status()[0])

    def test_stale_revision_and_missing_receipt_restore_holds(self):
        self.save()
        self.source['version'] += 1
        self.assertFalse(self.status()[1])
        self.source['version'] -= 1
        self.db.execute("UPDATE requests SET receipt=NULL WHERE id='audit'")
        self.assertFalse(self.status()[1])

    def test_reopened_item_disables_local_explanation(self):
        self.save()
        self.db.execute("INSERT INTO human_decisions VALUES ('book',?,'reopen')",
                        (dumps(dict(kind='aliases', origin=['pipeline','run',0,'aliases:0'])),))
        self.assertFalse(self.status()[1])

    def test_current_proof_withdrawn(self):
        self.save()
        fact_memory.reject(self, 'r', ['a'])
        self.assertFalse(self.status()[1])

    def test_different_reference_in_same_span_remains_held(self):
        self.save()
        self.result['products']['text']['dependencies'][0]['claim_refs'].append('unknown')
        blocked, local = chapter_products.selected_dependencies(self, self.result)
        self.assertEqual(blocked['u'][0]['claim_refs'], ['unknown'])
        self.assertEqual(len(local['u']), 2)

    def test_candidate_named_a_waiting_person(self):
        self.targets = [(7, 'event')]
        self.patch = (7, '她靜靜等著', '遙靜靜等著')
        self.save()
        self.assertEqual(self.status(), ([], ['candidate_only_event']))
        self.db.execute("UPDATE review_findings SET state='rejected'")
        self.assertFalse(self.status()[1])

    def test_pronoun_without_stated_antecedent_is_held(self):
        self.targets = [(7, 'event')]
        self.patch = (7, '她靜靜等著', '遙靜靜等著')
        self.src[6], self.dst[6] = '風が吹いた。', '風起了。'
        self.save()
        self.assertFalse(self.status()[1])

    def test_qualified_roles_on_unchanged_text_only(self):
        self.targets = [(8, 'ally'), (9, 'ally'), (8, 'ally')]
        self.save()
        self.assertEqual(self.status(), ([], ['qualified_relation'] * 2))
        self.db.execute("UPDATE pipeline_chapters SET audit=json_set(audit,'$.decisions[#-1].target_hash','stale')")
        self.assertFalse(self.status()[1])

    def test_asserted_relationship_and_role_change_are_held(self):
        for target in ('他們早已是同事。', '只要有交情，就像朋友一樣。', '不是同事。', '兩人結盟後就像同事一樣。'):
            self.assertFalse(_qualified_pair(self.src[8], target))
        self.assertFalse(_qualified_pair(self.src[9], '兩人是朋友。'))
