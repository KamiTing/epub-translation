"""Synthetic EPUBs in a disposable shelf. No service, model or live library."""
from pathlib import Path
import sys
import tempfile
import unittest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]/'core'))
import editions
import hierarchy
import native_publication
import publication_gate
import selection_evidence
import epub
import paragraph_drafts
import volume_plan
from store import Store, Conflict, dumps
from test_source_coverage import book


class SelectedPublication(unittest.TestCase):
    def test_local_reading_does_not_hide_another_hold_or_pending_graph(self):
        known = dict(start_cp=0, end_cp=2, reason='same_person_local')
        waiting = dict(start_cp=6, end_cp=9)
        payload = dict(dependencies=[known, waiting], local_dependencies=[known],
                       selected_dependencies=[waiting])
        item = dict(kind='translation', state='warning', unit_id='both', payload=payload)
        view = dict(chapters=[dict(dependent_units=['graph'])], issues=[item])
        held, local = publication_gate.dependency_positions(view)
        self.assertEqual(held, {'graph': [], 'both': [waiting]})
        self.assertEqual(local, {'both': [known]})
        check = dict(selected='saved', blocked=False, semantic_verified=None,
                     blocks=[dict(source_cp=[0, 2]), dict(source_cp=[6, 9])])
        index, explanation = native_publication._guidance(
            check, 21, held['both'], local['both'], None, 0, '待判')
        self.assertEqual(index, 1)
        self.assertIn('第22段', explanation)
        check['blocked'] = True
        self.assertEqual(native_publication._guidance(
            check, 21, held['both'], local['both'], None, 0, '缺稿')[0], 0)
        del payload['selected_dependencies']
        self.assertEqual(publication_gate.dependency_positions(view)[0]['both'], [known, waiting])

    def test_candidate_name_message_is_bound_to_a_different_checked_version(self):
        review = dict(snap={'_sources': {'u': dict(text='原文')}},
                      data=dict(candidates=[dict(unit_id='u', text='候選')]))
        check = dict(selected='s', target_digest=epub.digest('現稿'.encode()))
        outcome = dict(changed=True, reason='name_conflict', coverage_target=epub.digest('候選'.encode()))
        def pointer():
            return selection_evidence.other_draft(review, 'u', outcome, check, [])
        self.assertEqual(pointer(), dict(kind='candidate_name'))
        outcome['coverage_target'] = 'stale'
        self.assertIsNone(pointer())
        outcome['coverage_target'] = check['target_digest']
        review['data']['candidates'][0]['text'] = '現稿'
        self.assertIsNone(pointer())


class NativePublication(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.store = Store(folder.name)
        self.addCleanup(self.store.db.close)
        self.bid = self.store.import_book(book(
            '<h1>第一章</h1><p>风吹过树梢。</p><p>云挡住阳光。</p><p>雨落在门前。</p>'
            '<h1>第二章</h1><p>旅人离开了村庄。</p>'), 'zh-Hans')
        p = volume_plan.view(self.store,self.bid)
        volume_plan.save(self.store,self.bid,dict(revision=p['revision'],starts=[
            dict(at=p['anchors'][0],title='上卷'),dict(at=p['anchors'][1],title='下卷')]))

    def preview(self, **body):
        return native_publication.handle(self.store,self.bid,body)

    def create(self, preview, **options):
        return editions.create(self.store,self.bid,dict(volume=preview['volume'],
            preview_revision=preview['revision'],request_key='a'*32,acknowledge_saved=True,**options))

    def test_partial_returns_exact_gap_and_draft_uses_only_saved_selection(self):
        items = hierarchy.paragraphs(self.store,self.bid,0)['items']
        u = self.store.unit(items[1]['unit'])
        self.assertEqual(len(u['parts']),3)
        block = items[1]['block']
        spec = dict(backend='convert',language='zh-Hans',task='translate')
        packet = paragraph_drafts.snapshot(self.store,u,[block],spec,[])
        with self.store.atomic_write():
            self.store.db.execute("INSERT INTO jobs VALUES('j',?,?,'completed',0,1,1,NULL,1)",
                                  (self.bid,dumps(spec)))
            self.store.db.execute("INSERT INTO requests VALUES('r','j',0,?,?,NULL)", (u['id'],dumps(packet)))
            paragraph_drafts.assemble(self.store,u,packet,'局部譯稿。','r')
        preview = self.preview(chapter=0)
        row = preview['rows'][1]
        self.assertEqual((row['order'],row['saved'],row['total'],row['reason']),(3,1,3,'缺稿 2 段'))
        self.assertEqual(row['paragraph'],items[2]['id'])
        self.assertEqual(preview['publication']['state'],'blocked')
        with self.assertRaises(ValueError):
            self.create(preview)
        result = self.create(preview,draft=True)
        self.assertEqual(result['publication']['state'],'draft')
        self.assertEqual(self.preview(request_key='a'*32)['id'],result['id'])
        self.assertEqual(self.preview(request_key='b'*32)['state'],'unknown')
        self.assertNotIn('局部譯稿',dumps(editions.read(self.store,result['id'])))

    def test_volume_stale_preview_and_immutable_edition(self):
        preview = self.preview(chapter=1)
        self.assertEqual([r['chapter'] for r in preview['rows']],[1,1])
        self.assertEqual(len(self.preview(volume=None)['rows']),4)
        for u in self.store.units(self.bid,chapter=1)['items']:
            self.store.edit(u['id'],u['source_text'].replace('离开','離開'),u['version'])
        with self.assertRaises(Conflict):
            self.create(preview)
        current = self.preview(volume=preview['volume'])
        self.assertEqual(current['publication']['selected'],2)
        self.assertEqual(current['rows'][1]['paragraph'],hierarchy.paragraphs(
            self.store,self.bid,1)['items'][1]['id'])
        result = self.create(current,bilingual=True)
        self.assertEqual(result['publication']['state'],'verified')
        data = editions.file_bytes(self.store,result['id'])
        row = current['rows'][1]
        self.store.edit(row['unit'],'旅人已經出發。',row['version'])
        self.assertEqual(editions.file_bytes(self.store,result['id']),data)

    def test_selected_group_points_to_finding_not_first_paragraph(self):
        import segmentation
        with self.assertRaises(ValueError):
            self.preview(chapter=99)
        items = hierarchy.paragraphs(self.store,self.bid,0)['items']
        u = self.store.unit(items[1]['unit'])
        text = segmentation.join_parts(u,['風吹過樹梢。','雲が擋住陽光。','雨落在門前。'])
        self.store.edit(u['id'],text,u['version'])
        row = self.preview(chapter=0)['rows'][1]
        self.assertTrue(row['selected'] and row['blocked'])
        self.assertIn('仍有日文',row['reason'])
        self.assertEqual(row['paragraph'],items[2]['id'])


if __name__ == '__main__':
    unittest.main()
