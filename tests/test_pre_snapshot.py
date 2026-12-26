"""Synthetic one-chapter work. Only stable local IDs leave the temporary store."""
import json
from pathlib import Path
import sys
import tempfile
import unittest
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / 'core'))
import drafts
import epub
import hierarchy
import paragraph_drafts
import review_state
import segmentation
from desktop_snapshot import snapshot
from store import Store, Conflict, dumps


def create_example(store, *, language='zh-Hans', heading=False):
    bid = 'example'
    texts = ['风吹过树梢。', '云挡住了阳光。', '雨落在门前。']
    if language == 'ja':
        texts = ['木が揺れた。', '雲が太陽を隠した。', '雨が降った。']
    if heading:
        texts.insert(0, '空')
    parts = [dict(id=f'{i+1:032x}', chapter=0, ordinal=i, resource='one',
                  mapping={}, tag='h1' if heading and not i else 'p',
                  source_text=s, source_sha256=epub.digest(s.encode()))
             for i, s in enumerate(texts)]
    chapters = [dict(id=0, title='例', path='one', language=language)]
    with store.db:
        store.db.execute('INSERT INTO books VALUES(?,?,?,?,?,1)',
                         (bid, '例', language, '', dumps(chapters)))
        store.db.execute("INSERT INTO book_segmentation VALUES(?,'context',1)", (bid,))
        for u in segmentation.group_units(parts):
            store.db.execute('INSERT INTO units(id,book,chapter,ordinal,data) VALUES(?,?,0,?,?)',
                             (u['id'], bid, u['ordinal'], dumps(u)))
        import chapter_routes
        chapter_routes.record_choice(store, bid, {'0':language}, {'0':language})
    view = hierarchy.paragraphs(store, bid, 0, ids=True)
    ids = view['ids']
    selection = dict(revision=hierarchy.tree(store,bid)['works'][0]['revision'],
                     paragraphs={view['chapter']:[ids[-2]]})
    return bid, 0, ids, selection


def save_parts(store, positions):
    """Use the same paragraph snapshot, assembly and selection as a local reply."""
    view = hierarchy.paragraphs(store, 'example', 0)['items'][-3:]
    u = store.unit(view[0]['unit'])
    blocks = [view[p]['block'] for p in positions]
    request = 'request-' + ''.join(str(p+1) for p in positions)
    job = 'job-' + request[-1]
    config = dict(backend='convert', language='zh-Hans', task='translate')
    packet = paragraph_drafts.snapshot(store,u,blocks,config,[])
    texts = ['風吹過樹梢。', '雲擋住了陽光。', '雨落在門前。']
    part = paragraph_drafts.project(u,blocks)
    answer = segmentation.join_parts(part,[texts[i] for i in positions]) if len(blocks)>1 else texts[positions[0]]
    with store.atomic_write():
        store.db.execute("INSERT INTO jobs VALUES(?,?,?,'completed',0,1,1,NULL,1)",
                         (job, u['book'], dumps(config)))
        store.db.execute('INSERT INTO requests VALUES(?,?,0,?,?,NULL)',
                         (request, job, u['id'], dumps(packet)))
        combined = paragraph_drafts.assemble(store,u,packet,answer,request)
        if combined is None:
            receipt = dict(saved=True, partial=True, paragraphs=blocks)
        else:
            with patch('store.uid', return_value='revision-1'):
                rid = store.revision(u, combined, 'convert', request)
            store.select_machine_revision(u, rid)
            receipt = dict(saved=True, candidate_id=rid)
        store.db.execute('UPDATE requests SET receipt=? WHERE id=?',(dumps(receipt),request))


def reviewed_pair(s, workflow=None):
    """Issue real target stamps for a rejected candidate and the retained selection."""
    import book_pipeline
    import chapter_review
    import check_targets
    import workflow_policy
    bid, chapter, ids, pick = create_example(s,language='ja',heading=True)
    key = hierarchy.paragraphs(s,bid,0)['items'][1]['unit']
    for row in s.units(bid,0)['items']:
        u = s.unit(row['id'])
        original = segmentation.join_parts(u,['風吹過。','陽光照下來。','下雨了。']) if u.get('parts') else '天空'
        s.revision(u,original,'fixture',select=True)
    proposal = original.replace('風吹過','樹搖晃了').replace('照下來','消失了')
    s.revision(u,proposal,'fixture')
    snap = chapter_review.prepare(s,bid,[0],80000,[],'combined')
    data = dict(candidates=[dict(unit_id=key,text=proposal)],
                entity_graph=dict(entities=[],aliases=[],relations=[]),issues=[])
    config = dict(translation={},chapter_languages={'0':'ja'})
    if workflow is not None:
        config['workflow'] = workflow
    run = dict(id='r',book=bid,config=dumps(config))
    audit = None
    with s.db:
        s.db.execute("INSERT INTO book_pipelines VALUES('r',?,?,'completed',1,NULL)", (bid,run['config']))
        s.db.execute("INSERT INTO chapter_reviews VALUES('review',?,NULL,?,?,NULL,1)", (bid,dumps(snap),dumps(data)))
        s.db.execute("INSERT INTO pipeline_chapters(run,chapter,review) VALUES('r',0,'review')")
        for stage in workflow_policy.requirements(workflow):
            packet = check_targets.build(s,'review',snap,data,stage,audit,[])
            decisions = [dict(id=i['id'],target_version=i['target_version'],reason='核對',
                              verdict='rejected' if i['unit_id']==key else 'approved',
                              evidence=dict(unit_id=i['unit_id'],quote=snap['_sources'][i['unit_id']]['text'][:1]))
                         for i in packet['check_items']]
            job = dict(id=stage,config=dumps(dict(_pipeline_id='r',_pipeline_stage=stage,_pipeline_chapter=0)))
            s.db.execute("INSERT INTO jobs VALUES(?,?,?,'completed',0,0,1,NULL,1)",(stage,bid,job['config']))
            s.db.execute('INSERT INTO requests VALUES(?,?,0,?,?,NULL)',(stage,stage,key,dumps(packet)))
            reply = book_pipeline.parse_check(packet,dict(decisions=decisions))
            book_pipeline.save_check(s,dict(id=stage),job,packet,reply,'hash')
            raw = s.db.execute("SELECT data FROM pipeline_checks WHERE request=?",(stage,)).fetchone()[0]
            s.db.execute(f"UPDATE pipeline_chapters SET {stage}=? WHERE run='r'",(raw,))
            audit = json.loads(raw)
    row = s.db.execute("SELECT * FROM pipeline_chapters WHERE run='r'").fetchone()
    book_pipeline.apply_result(s,run,row)
    return bid, key, original.replace('風吹過','樹搖晃了')


def pair(store):
    bid, chapter, ids, selection = create_example(store)
    save_parts(store,[1])
    middle = snapshot(store,bid,dict(chapter=chapter,selection=selection))
    fill = dict(revision=selection['revision'], paragraphs={middle['chapter_id']:middle['missing']})
    before = snapshot(store,bid,dict(chapter=chapter,selection=fill))
    save_parts(store,[0,2])
    return middle, before, snapshot(store,bid,dict(chapter=chapter,selection=fill))


class DesktopSnapshot(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.path = folder.name
        self.store = Store(self.path)
        self.addCleanup(lambda: self.store.db.close())

    def reopen(self):
        self.store.db.close()
        self.store = Store(self.path)

    def test_partial_to_selected_exact_examples(self):
        middle,before,filled = pair(self.store)
        ids = [p['id'] for p in middle['paragraphs']]
        self.assertEqual(middle['missing'],[ids[0],ids[2]])
        self.assertTrue(middle['scope']['complete'])
        self.assertEqual(middle['counts']['selected_units'],0)
        self.assertEqual(middle['scope']['translate_paragraph_ids'],[])
        self.assertTrue(before['units'][0]['actions']['preview_missing']['enabled'])
        self.assertFalse(before['scope']['complete'])
        self.assertEqual(before['scope']['translate_paragraph_ids'],middle['missing'])
        self.assertEqual(filled['missing'],[])
        self.assertEqual(filled['scope']['paragraph_ids'],middle['missing'])
        self.assertEqual(filled['counts']['saved_paragraphs'],3)
        self.assertEqual(filled['counts']['selected_units'],1)
        self.assertEqual(filled['units'][0]['checks']['audit']['state'],'not_required')
        self.assertEqual(filled['units'][0]['actions']['confirm']['reason'],'partial_scope')
        self.assertEqual(filled['receipts'][0],middle['receipts'][0])
        self.assertEqual(filled['receipts'][1]['revision'],filled['units'][0]['selected'])
        for name,value in [('partial',middle),('filled',filled)]:
            example = ROOT/'fixtures'/'desktop'/(name+'.json')
            self.assertEqual(json.loads(example.read_text(encoding='utf8')),value)

    def test_reopen_partial_then_unlocked_finalization(self):
        bid,chapter,ids,selection = create_example(self.store)
        save_parts(self.store,[1])
        self.reopen()
        view = snapshot(self.store,bid,dict(chapter=chapter))
        self.assertEqual(view['missing'],[ids[0],ids[2]])
        self.assertEqual(view['paragraphs'][1]['partial_request'],'request-2')
        save_parts(self.store,[0,2])
        unit = snapshot(self.store,bid,dict(chapter=chapter))['units'][0]
        self.assertTrue(unit['actions']['confirm']['enabled'])
        review_state.verify_unit(self.store,unit['id'],dict(basis=unit['verification_basis']))
        result = snapshot(self.store,bid,dict(chapter=chapter))
        self.assertEqual(result['counts']['finalized_units'],1)
        self.assertFalse(result['units'][0]['locked'])
        self.assertEqual(result['scope']['editable_paragraph_ids'],[])
        self.assertEqual(result['units'][0]['actions']['edit']['reason'],'finalized')

    def test_distinct_votes_draft_and_changed_location(self):
        bid,key,correction = reviewed_pair(self.store)
        view = snapshot(self.store,bid,dict(chapter=0))
        title,unit = view['units']
        self.assertTrue(title['checked'])
        self.assertFalse(unit['checked'])
        first,second = [unit['checks'][k]['evidence'] for k in ('audit','recheck')]
        self.assertEqual((first['target_kind'],second['target_kind']),('candidate','retained'))
        self.assertNotEqual(first['target_hash'],second['target_hash'])
        self.assertEqual(second['target_hash'],unit['selected_hash'])
        self.assertEqual(unit['checks']['audit']['state'],'different_target')
        self.assertEqual(unit['checks']['recheck']['state'],'rejected')
        drafts.save(self.store,key,dict(version=0,data=dict(version=1,text=correction)))
        self.reopen()
        working = snapshot(self.store,bid,dict(chapter=0))['units'][1]
        self.assertEqual(working['selected'],unit['selected'])
        self.assertEqual(working['checks'],unit['checks'])
        self.assertEqual(working['draft']['check_state'],'unchecked')
        self.assertEqual(working['plan']['next_action'],'await_human')
        self.assertEqual(working['actions']['edit']['reason'],'working_copy')
        self.assertNotIn(working['draft']['text_hash'],[first['target_hash'],second['target_hash']])
        self.store.edit(key,correction,1,draft_version=working['draft_version'])
        changed = snapshot(self.store,bid,dict(chapter=0))
        updated = changed['units'][1]
        self.assertEqual(updated['selected_hash'],working['draft']['text_hash'])
        self.assertIsNone(updated['draft'])
        self.assertTrue(updated['locked'] and updated['actions']['edit']['enabled'])
        self.assertTrue(updated['actions']['confirm']['enabled'])
        self.assertEqual({c['state'] for c in updated['checks'].values()},{'different_target'})
        self.assertEqual([i['unit_id'] for i in changed['invalidations']],[key])
        self.assertEqual(changed['scope']['translate_paragraph_ids'],[])

    def test_only_workspace_copy_does_not_complete_a_missing_unit(self):
        bid,chapter,ids,_ = create_example(self.store,language='ja')
        key = hierarchy.paragraphs(self.store,bid,chapter)['items'][0]['unit']
        drafts.save(self.store,key,dict(version=0,data=dict(version=0,text='暫存')))
        result = snapshot(self.store,bid,dict(chapter=chapter))
        self.assertFalse(result['scope']['complete'])
        self.assertEqual(result['missing'],ids)
        self.assertEqual(result['units'][0]['checks']['audit']['state'],'no_selection')
        self.assertEqual(result['units'][0]['actions']['preview_missing']['reason'],'working_copy')

    def test_another_run_cannot_claim_historical_votes(self):
        s = self.store
        bid,_,_ = reviewed_pair(s)
        with s.db:
            s.db.execute("""INSERT INTO book_pipelines SELECT 'new',book,config,'paused',2,NULL
                            FROM book_pipelines WHERE id='r'""")
            s.db.execute("INSERT INTO pipeline_chapters(run,chapter,stage) VALUES('new',0,'audit')")
        original = snapshot(s,bid,dict(chapter=0,run_id='r'))
        self.assertEqual(original['units'][0]['checks']['audit']['evidence']['run_id'],'r')
        other = snapshot(s,bid,dict(chapter=0,run_id='new'))
        self.assertEqual(other['counts']['checked_units'],0)
        self.assertEqual(other['units'][0]['checks']['audit']['state'],'unchecked')
        self.assertIsNone(other['units'][0]['checks']['audit']['evidence'])

    def test_run_scope_and_language_are_frozen(self):
        import book_pipeline
        import chapter_routes
        bid,chapter,ids,selection = create_example(self.store)
        scope = hierarchy.for_book(self.store,bid,selection)['unit_scope']
        config = dict(translation={}, chapter_languages={'0':'zh-Hans'}, unit_scope=scope)
        run = book_pipeline.create(self.store,bid,config,[chapter])
        with self.store.db:
            chapter_routes.record_choice(self.store,bid,{'0':'ja'},{'0':'ja'})
        changes = self.store.db.total_changes
        view = snapshot(self.store,bid,dict(chapter=0,run_id=run))
        self.assertEqual(view['source_language'],'zh-Hans')
        self.assertEqual(view['scope']['paragraph_ids'],[ids[1]])
        self.assertEqual(view['scope']['translate_paragraph_ids'],[ids[1]])
        self.assertEqual(view['receipts'],[])
        self.assertEqual(self.store.db.total_changes,changes)
        with self.assertRaises(Conflict):
            snapshot(self.store,bid,dict(chapter=0,run_id='foreign'))
        for selected in (dict(selection,revision='expired'),
                         dict(selection,paragraphs={view['chapter_id']:ids})):
            with self.assertRaises(Conflict):
                snapshot(self.store,bid,dict(chapter=0,run_id=run,selection=selected))
        with self.store.db:
            self.store.db.execute("UPDATE pipeline_chapters SET stage='done' WHERE run=?",(run,))
        finished = snapshot(self.store,bid,dict(chapter=0,run_id=run))
        self.assertEqual(finished['run_stage'],'done')
        self.assertEqual(finished['scope']['translate_paragraph_ids'],[])

    def test_unknown_reply_blocks_automatic_retry(self):
        bid,chapter,ids,selection = create_example(self.store)
        u = hierarchy.paragraphs(self.store,bid,chapter)['items'][0]['unit']
        with self.store.db:
            self.store.db.execute("INSERT INTO jobs VALUES('job',?,'{}','interrupted',0,0,1,NULL,1)",(bid,))
            self.store.db.execute("INSERT INTO requests VALUES('req','job',0,?,'{}',NULL)",(u,))
            self.store.db.execute("INSERT INTO request_dispatches VALUES('try','req','started',0,1)")
        state = snapshot(self.store,bid,dict(chapter=chapter,selection=selection))
        self.assertEqual(state['receipts'][0]['state'],'unresolved')
        self.assertEqual(state['scope']['translate_paragraph_ids'],[])
        self.assertEqual(state['units'][0]['actions']['preview_missing']['reason'],'unresolved_request')

    def test_individual_edit_of_a_locked_batch_revision(self):
        s = self.store
        bid,chapter,ids,_ = create_example(s)
        key = hierarchy.paragraphs(s,bid,chapter)['items'][0]['unit']
        u = s.unit(key)
        text = segmentation.join_parts(u,['甲','乙','丙'])
        for author,version,expected in [('convert',0,[]),('人工批次修改',1,ids)]:
            candidate = s.revision(s.unit(key),text,author)
            s.select(key,candidate,version,True)
            result = snapshot(s,bid,dict(chapter=chapter))
            self.assertEqual(result['scope']['editable_paragraph_ids'],expected)
            self.assertEqual(result['scope']['translate_paragraph_ids'],[])
            self.assertTrue(result['units'][0]['actions']['confirm']['enabled'])

    def test_unselected_draft_waits_without_claiming_approval(self):
        import reuse_plan
        s = self.store
        bid,chapter,ids,selection = create_example(s)
        key = hierarchy.paragraphs(s,bid,chapter)['items'][0]['unit']
        u = s.unit(key)
        packet = dict(task='translate',source_language='zh-Hans',unit_id=key,source_revision=bid,
                      source_sha256=u['source_sha256'],source_text=u['source_text'])
        with s.db:
            s.db.execute("INSERT INTO jobs VALUES('job',?,'{}','completed',0,1,1,NULL,1)",(bid,))
            s.db.execute("INSERT INTO requests VALUES('req','job',0,?,?,NULL)",(key,dumps(packet)))
            rid = s.revision(u,segmentation.join_parts(u,['甲','乙','丙']),'convert','req')
            receipt = dict(saved=True,candidate_id=rid)
            s.db.execute('UPDATE requests SET receipt=? WHERE id=?',(dumps(receipt),'req'))
        view = snapshot(s,bid,dict(chapter=chapter))
        card = view['units'][0]
        self.assertEqual(card['plan']['reason'],'unselected_candidate')
        self.assertEqual(card['candidate'],rid)
        self.assertIsNone(card['selected'])
        self.assertEqual(card['candidate_basis'],'receipt')
        self.assertEqual(view['counts'],dict(units=1,paragraphs=3,saved_paragraphs=3,
                         selected_units=0,checked_units=0,finalized_units=0))
        self.assertEqual(view['scope']['translate_paragraph_ids'],[])
        self.assertFalse(view['scope']['complete'])
        self.assertFalse(card['actions']['confirm']['enabled'])
        config = dict(translation=dict(draft_policy='retranslate'),chapter_languages={'0':'zh-Hans'})
        plan = reuse_plan.build(s,dict(id='preview',book=bid,config=dumps(config)),chapter)
        self.assertEqual(plan['drafts']['translate'],[key])
        with s.db:
            s.db.execute("UPDATE requests SET receipt='{}' WHERE id='req'")
        invalid = snapshot(s,bid,dict(chapter=chapter))
        self.assertEqual(invalid['counts']['saved_paragraphs'],0)
        self.assertIsNone(invalid['units'][0]['candidate_basis'])
        with s.db:
            s.db.execute("UPDATE requests SET receipt=?,snapshot=? WHERE id='req'",
                         (dumps(receipt),dumps(dict(packet,source_sha256='stale'))))
        self.assertIsNone(snapshot(s,bid,dict(chapter=chapter))['units'][0]['candidate_basis'])
        with s.db:
            s.db.execute("UPDATE requests SET snapshot=? WHERE id='req'",(dumps(packet),))
            s.db.execute("""INSERT INTO review_findings(id,unit,state,candidate,data)
                            VALUES('finding',?,'rejected',?,'{}')""",(key,rid))
        self.assertIsNone(snapshot(s,bid,dict(chapter=chapter))['units'][0]['candidate_basis'])


if __name__ == '__main__':
    unittest.main()
