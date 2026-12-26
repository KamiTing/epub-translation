"""Only synthetic text, isolated legacy findings and fixed worker replies."""
import json
from pathlib import Path
import sys
import tempfile
import time
import unittest
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'core'))
import chapter_review
import desktop_contract
import drafts
import native_review
import review_state
import server
from store import Conflict, Store, dumps, uid
import test_resolution_windows as windows
from test_pre_snapshot import create_example


REASON = '稱呼有歧義，需要核對說話人'
OTHER = '請核對問句末尾標點'
BEFORE = windows.LocalWorkflow.pending
AFTER = BEFORE.replace('涼先生搖頭','三原涼搖頭')


def add_findings(store, book, unit, quote):
    """An independent review over a saved selection. Two items share basis and source."""
    review = uid()
    with store.atomic_write():
        snapshot = chapter_review.prepare(store,book,[0],80000,[],'combined')
        store.db.execute('INSERT INTO chapter_reviews VALUES(?,?,NULL,?,?,NULL,?)',
                         (review,book,dumps(snapshot),'{}',time.time()))
        for reason in (REASON,OTHER):
            data = dict(kind='譯文需要人工驗證',instruction=reason,evidence=quote)
            store.db.execute('INSERT INTO review_findings(id,review,unit,data) VALUES(?,?,?,?)',
                             (uid(),review,unit,dumps(data)))


class NativeIssues(unittest.TestCase):
    def setUp(self):
        root = tempfile.TemporaryDirectory()
        self.addCleanup(root.cleanup)
        self.root = root.name
        self.s = Store(self.root)
        self.addCleanup(lambda: self.s.db.close())
        self.book, _, self.ids, self.scope = create_example(self.s,language='ja')
        self.key = self.s.units(self.book,0)['items'][0]['id']
        import segmentation
        unit = self.s.unit(self.key)
        self.text = segmentation.join_parts(unit,['樹搖晃了。',BEFORE,'下雨了。'])
        self.s.revision(unit,self.text,'fixture',select=True)
        add_findings(self.s,self.book,self.key,'雲が太陽を隠した。')
        self.first, self.second = self.list()

    def read(self, **body):
        return native_review.handle(self.s,self.book,dict(chapter=0,**body))

    def list(self, state='all'):
        rows = self.read(view='issues',state=state,offset=0)['items']
        return [r['pin'] for r in sorted(rows,key=lambda r:r['reason']!=REASON) if r['unit']==self.key]

    def decision(self,pin,action='resolve'):
        return dict(action='issue',command_id=uid(),issue=pin,decision=action,note='只處理這一條')

    def call(self,op,**body):
        return desktop_contract.handle(self.s,self.book,op,dict(api_version=1,**body),
                                       launchers={'translate':server.start_job})['data']

    def spec(self,pin):
        detail = self.read(view='detail',issue=pin)
        pos = len(BEFORE[:BEFORE.index('涼先生搖頭')].encode('utf-16-le'))//2
        return dict(issue=pin,query=dict(chapter=0,selection=self.scope),paragraph_id=self.ids[1],
                    selected=detail['selected'],version=detail['version'],draft_version=detail['draft_version'],
                    before='涼先生',range_utf16=[pos,pos+3],instruction='',
                    profile=dict(backend='chat',model='fixture',local_only=True,base_url='http://127.0.0.1:1234/v1'))

    def test_history_persists_across_restart_and_edit_reopens_only_prior_decision(self):
        self.assertEqual(self.first['basis'],self.second['basis'])
        request = self.decision(self.second)
        with patch.object(desktop_contract,'_record',side_effect=RuntimeError('rollback')):
            with self.assertRaises(RuntimeError):
                self.read(**request)
        self.assertEqual(self.read(view='archive',offset=0)['total'],0)
        receipt = self.read(**request)
        self.assertFalse(receipt['whole_unit_finalized'])
        self.s.db.close()
        self.s = Store(self.root)
        self.assertEqual(receipt,self.call('receipt',command_id=request['command_id']))
        self.assertTrue(self.read(**request)['replayed'])
        self.assertEqual(self.list('pending'),[self.first])
        self.assertEqual(self.list('resolved')[0]['id'],self.second['id'])
        archive = self.read(view='archive',offset=0)
        self.assertEqual(archive['total'],1)
        self.assertTrue(archive['items'][0]['still_valid'])
        self.assertEqual(self.read(view='detail',issue=self.list('resolved')[0])['history'][0]['note'],request['note'])
        with self.assertRaises(Conflict):
            self.read(**dict(request,issue=self.first))
        with self.assertRaises(Conflict):
            self.read(**self.decision(self.second,'dismiss'))
        self.s.edit(self.key,self.text.replace('下雨了','雨停了'),1,draft_version=0)
        stale = self.read(view='issues',offset=0,state='pending')['items']
        self.assertIn(self.second['id'],[i['pin']['id'] for i in stale if i['state']=='stale'])
        self.assertFalse(self.read(view='archive',offset=0)['items'][0]['still_valid'])

    def test_forged_target_draft_and_whole_unit_approval_cannot_be_bypassed(self):
        spec = self.spec(self.first)
        for change in (dict(issue=dict(self.first,basis='wrong')),dict(issue=dict(self.first,decision_version='wrong')),
                       dict(issue=dict(self.first,id=self.second['id'])),dict(version=2),dict(selected='wrong'),
                       dict(range_utf16=[0,3]),dict(instruction=OTHER),dict(paragraph_id=self.ids[0])):
            with self.assertRaises(ValueError):
                self.call('suggestion',spec=dict(spec,**change))
        self.assertIn('repair',self.read(view='detail',issue=self.first)['actions'])
        with self.assertRaises(Conflict):
            self.read(**self.decision(self.first,'confirm'))
        drafts.save(self.s,self.key,dict(version=0,data=dict(text=self.text,version=1)))
        for attempt in (lambda:self.read(**self.decision(self.first)),lambda:self.call('suggestion',spec=spec)):
            with self.assertRaises(Conflict):
                attempt()
        self.assertEqual(self.read(view='archive',offset=0)['total'],0)

    def test_new_decision_blocks_old_preview_and_preserves_existing_finalization(self):
        spec = self.spec(self.first)
        plan = self.call('suggestion',spec=spec)
        self.read(**self.decision(self.first,'dismiss'))
        self.read(**self.decision(self.list('resolved')[0],'reopen'))
        with self.assertRaises(Conflict):
            self.call('confirm',spec=spec,action='suggest',command_id=uid(),preview_revision=plan['preview_revision'])
        self.assertFalse(self.s.rows('SELECT id FROM jobs'))
        pin = self.list()[0]
        self.assertIsNotNone(pin['decision_version'])
        detail = self.read(view='detail',issue=pin)
        self.assertEqual([h['action'] for h in detail['history']],['reopen','dismiss'])
        row, = self.read()['rows']
        self.read(action='finalize',command_id=uid(),revision=row['revision'],note='',unit=self.key,paragraphs=self.ids)
        with self.assertRaises(Conflict):
            self.read(**self.decision(pin,'reopen'))
        with self.assertRaises(Conflict):
            self.call('suggestion',spec=dict(spec,issue=pin))
        self.assertEqual(self.read()['rows'][0]['finalization'],'finalized')

    def send(self):
        self.read(**self.decision(self.first,'dismiss'))
        self.read(**self.decision(self.list('resolved')[0],'reopen'))
        pin = self.list()[0]
        spec = self.spec(pin)
        plan = self.call('suggestion',spec=spec)
        request = dict(action='suggest',command_id=uid(),spec=spec,preview_revision=plan['preview_revision'])
        self.assertEqual(plan['issue']['pin'],pin)
        self.assertIsNotNone(pin['decision_version'])
        with patch.object(server,'store',self.s),patch.object(server.threading,'Thread') as worker:
            receipt = self.call('confirm',**request)
            self.assertTrue(self.call('confirm',**request)['replayed'])
            worker.assert_called_once()
            with patch.object(server,'translate_api',return_value='三原涼') as model:
                server.worker(*worker.call_args.kwargs['args'])
                model.assert_called_once()
        self.assertEqual(receipt['issue']['pin'],pin)
        packet = json.loads(self.s.db.execute('SELECT snapshot FROM requests WHERE job=?',(receipt['job_id'],)).fetchone()[0])
        span = packet['selection']
        self.assertEqual(span['start'],self.text.index('涼先生搖頭'))
        self.assertEqual(span['text'],'涼先生')
        self.assertIn(REASON,span['instruction'])
        self.assertNotIn(OTHER,dumps(packet))
        self.assertNotIn(pin['id'],dumps(packet))
        status = self.call('suggestion')
        self.assertEqual(status['state'],'ready')
        self.assertEqual(self.s.unit(self.key)['selected'],spec['selected'])
        return dict(action='adopt',command_id=uid(),spec=dict(suggestion_id=receipt['command_id']),
                    preview_revision=status['preview_revision'])

    def test_supplementary_character_and_second_occurrence_survive_adoption_and_replay(self):
        accept = self.send()
        receipt = self.call('confirm',**accept)
        self.assertEqual(receipt['issue']['id'],self.first['id'])
        self.assertFalse(receipt['whole_unit_finalized'])
        self.assertTrue(self.call('confirm',**accept)['replayed'])
        self.assertEqual(self.read()['rows'][0]['parts'][1]['target'],AFTER)
        self.assertEqual(self.read()['rows'][0]['finalization'],'none')
        self.assertEqual(self.list('resolved'),[])
        self.assertEqual(len(self.s.rows('SELECT id FROM requests')),1)

    def test_decision_after_receipt_invalidates_suggestion_before_adoption(self):
        accept = self.send()
        self.read(**self.decision(self.list()[0]))
        self.assertEqual(self.call('suggestion')['state'],'stale')
        with self.assertRaises(Conflict):
            self.call('confirm',**accept)
        self.assertEqual(self.s.unit(self.key)['version'],1)


class NativeGraphBatches(unittest.TestCase):
    def test_graph_quotes_are_scoped_to_one_run_and_do_not_serialize_context(self):
        fixture = windows.LocalWorkflow()
        self.addCleanup(fixture.doCleanups)
        fixture.setUp()
        result = fixture.run_queue()
        self.assertEqual(result['state'],'completed_with_warnings')
        def read(**body):
            return native_review.handle(fixture.store,fixture.bid,dict(chapter=0,offset=0,**body))
        self.assertEqual(len(read(view='issues',state='warnings')['items']),2)
        graph = read(view='graphs')
        self.assertEqual([b['stage'] for b in graph['batches'] if b['sealed']],['audit','recheck'])
        claim = next(i for i in graph['items'] if i['label']=='是否是守門人')
        self.assertIn('門の番',claim['support'][0]['quote'])
        self.assertIn('別人だった',claim['counter'][0]['quote'])
        self.assertNotIn('snapshot',dumps(graph))
        self.assertNotIn('提案者',dumps(graph))
        self.assertNotIn('顛倒了原意',dumps(read(view='issues',state='warnings')))
        self.assertEqual(native_review.handle(fixture.store,'other',dict(chapter=0,view='graphs',offset=0))['items'],[])


if __name__ == '__main__':
    unittest.main()
