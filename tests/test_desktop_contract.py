"""PRE-03: executable client boundary using an isolated book and the real converter."""
import copy
import json
from pathlib import Path
import sys
import tempfile
import time
import unittest
from unittest.mock import patch

from test_pre_snapshot import create_example, save_parts
from store import Conflict, Store, dumps
import desktop_contract as api
import drafts
import review_state
import server


class Contract(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.path = temp.name
        self.s = Store(self.path)
        self.addCleanup(lambda: self.s.db.close())
        self.bid, chapter, self.ids, self.pick = create_example(self.s)
        self.query = dict(chapter=chapter,selection=self.pick)

    def call(self, operation, **params):
        return api.handle(self.s,self.bid,operation,dict(api_version=1,**params))['data']

    def snap(self):
        return self.call('snapshot',query=self.query)['snapshot']

    def selection(self):
        save_parts(self.s,[0,1,2])
        unit, = self.snap()['units']
        return dict(query=self.query, paragraph_id=self.ids[1],
                    selected=unit['selected'], version=unit['version'], draft_version=unit['draft_version'],
                    range_utf16=[0,1], before='雲', after='𠮷野', viewport=4200, direction='vertical')

    def correction(self, spec, key='example-edit'):
        p = self.call('correction',spec=spec)
        return dict(command_id=key, action=p['action'], spec=spec, preview_revision=p['preview_revision'])

    def text(self):
        return [b.target for _,b in __import__('hierarchy').blocks(self.s,self.bid,0)[2]]

    def test_same_selection_at_visible_offsets_save_reopen_replay_and_undo(self):
        spec = self.selection()
        base = self.text()
        before = self.s.db.total_changes
        command = self.correction(spec)
        self.assertEqual(before, self.s.db.total_changes)
        receipt = self.call('confirm',**command)
        self.assertEqual(self.text(), [base[0], '𠮷野' + base[1][1:], base[2]])
        self.assertEqual(receipt['anchor']['range_utf16'],[0,3])
        self.assertEqual(receipt['anchor']['viewport'],4200)
        self.assertFalse(receipt['whole_unit_finalized'] or receipt['shared'])
        self.s.db.close()
        self.s = Store(self.path)
        self.assertEqual(self.call('receipt',command_id=command['command_id']),receipt)
        self.assertTrue(self.call('confirm',**command)['replayed'])
        self.assertRaises(Conflict,self.call,'confirm',**dict(command,spec=dict(spec,after='新字')))
        self.assertEqual(len(self.s.revisions(receipt['anchor']['unit_id'])),2)
        undo = self.correction(dict(undo_of=command['command_id'],query=self.query),'example-undo')
        saved = self.call('confirm',**undo)
        self.assertEqual(saved['anchor']['range_utf16'],[0,1])
        self.assertEqual(saved['anchor']['viewport'],4200)
        self.assertEqual(saved['anchor']['direction'],'vertical')
        self.assertEqual(saved['selected'],spec['selected'])
        self.assertGreater(saved['version'],receipt['version'])
        self.assertEqual(self.text(),base)
        self.assertTrue(self.call('confirm',**undo)['replayed'])

    def test_only_complete_current_unit_may_be_confirmed_once(self):
        self.selection()
        def confirm(query):
            frame = self.call('snapshot',query=query)
            card, = frame['snapshot']['units']
            spec = dict(query=query,unit_id=card['id'],selected=card['selected'],
                        version=card['version'],verification_basis=card['verification_basis'])
            return dict(command_id='verify-001',action='finalize',spec=spec,
                        preview_revision=frame['cursor']['revision'])
        self.assertRaises(Conflict,self.call,'confirm',**confirm(self.query))
        cmd = confirm(dict(chapter=0))
        self.assertRaises(Conflict,self.call,'confirm',**dict(cmd,preview_revision='outdated'))
        result = self.call('confirm',**cmd)
        self.assertTrue(result['whole_unit_finalized'])
        self.assertFalse(result['shared'])
        self.assertTrue(self.call('confirm',**cmd)['replayed'])
        self.assertEqual(self.s.db.execute('SELECT COUNT(*) FROM human_decisions').fetchone()[0],1)
        self.assertEqual(self.snap()['counts']['finalized_units'],1)

    def test_scope_and_late_confirmation_with_same_version(self):
        spec = self.selection()
        base = self.text()
        self.assertRaises(Conflict,self.correction,dict(spec,paragraph_id=self.ids[0]))
        self.assertRaises(Conflict,self.correction,dict(spec,before='雪'))
        cmd = self.correction(spec)
        unit, = self.snap()['units']
        review_state.verify_unit(self.s,unit['id'],dict(basis=unit['verification_basis']))
        self.assertEqual(self.s.unit(unit['id'])['version'],spec['version'])
        self.assertRaises(Conflict,self.call,'confirm',**cmd)
        self.assertEqual(self.text(),base)
        self.assertEqual(self.snap()['counts']['finalized_units'],1)

    def test_late_draft_prevents_undo_and_does_not_discard_other_edits(self):
        cmd = self.correction(self.selection())
        saved = self.call('confirm',**cmd)
        undo = self.correction(dict(undo_of=cmd['command_id'],query=self.query),'late-undo')
        uid = saved['anchor']['unit_id']
        drafts.save(self.s,uid,dict(version=saved['draft_version'],data=dict(version=saved['version'],text='另一份工作稿')))
        self.assertRaises(Conflict,self.call,'confirm',**undo)
        self.assertEqual(drafts.get(self.s,uid)['data']['text'],'另一份工作稿')
        self.assertEqual(self.s.unit(uid)['selected'],saved['selected'])

    def test_reconnect_and_read_only_event_frames(self):
        before = self.s.db.total_changes
        initial = self.call('snapshot',query=self.query)
        same = self.call('events',query=self.query,cursor=initial['cursor'])
        self.assertEqual(same['kind'],'unchanged')
        self.assertIsNone(same['snapshot'])
        self.assertEqual(before,self.s.db.total_changes)
        save_parts(self.s,[1])
        first = self.call('events',query=self.query,cursor=same['cursor'])
        self.assertTrue(first['snapshot']['scope']['complete'])
        self.assertEqual(first['snapshot']['missing'],self.ids[::2])
        self.assertGreater(first['cursor']['sequence'],same['cursor']['sequence'])
        changed_scope = self.call('events',query={'chapter':0},cursor=first['cursor'])
        self.assertEqual(changed_scope['kind'],'resync')
        with patch.object(api,'STREAM','restart'):
            again = self.call('events',query=self.query,cursor=first['cursor'])
        self.assertEqual(again['kind'],'resync')
        self.assertEqual(again['snapshot'],first['snapshot'])
        save_parts(self.s,[0,2])
        now = self.call('events',query=self.query,cursor=first['cursor'])
        self.assertEqual(now['kind'],'changed')
        self.assertEqual(now['snapshot']['counts']['saved_paragraphs'],3)
        self.assertEqual(now['snapshot']['missing'],[])

    def test_opt_in_timing_and_contract_errors(self):
        body = dict(command_id='example-time',opt_in=False,query=self.query,
                    paragraph_id=self.ids[1],kind='edit',active_ms=400,interruptions=1)
        self.assertRaises(Conflict,self.call,'timing',**body)
        self.assertRaises(ValueError,self.call,'timing',**dict(body,opt_in=True,text='不得記錄'))
        body['opt_in'] = True
        self.call('timing',**body)
        self.assertTrue(self.call('timing',**body)['replayed'])
        self.assertEqual(self.s.db.execute('SELECT COUNT(*) FROM desktop_commands_v1').fetchone()[0],1)
        with patch.object(server,'store',self.s):
            result = server.desktop_command(self.bid,'snapshot',dict(api_version=99))
            self.assertEqual(result.status_code,409)
            self.assertEqual(json.loads(result.body)['error_code'],'incompatible_api')
            self.assertEqual(api.describe(server.BUILD)['library_version'],9)

    def translate(self):
        return dict(mode='translate',scope='hierarchy',selection=self.pick,
                    language_overrides={'0':'zh-Hans'},profiles=dict(translation=dict(backend='convert')))

    def start(self):
        task = self.translate()
        plan = self.call('workflow',spec=task)
        self.assertTrue(plan['actions']['start']['enabled'],plan['actions']['start']['reason'])
        return dict(action='start',spec=task,command_id='start-001',preview_revision=plan['preview_revision'])

    def test_unknown_dispatch_is_not_replayed(self):
        calls = []
        def unknown(args):
            calls.append(args)
            raise ConnectionError('reply not received')
        cmd = self.start()
        with patch.object(server,'store',self.s), patch.object(server,'start_job',unknown):
            response = server.desktop_command(self.bid,'confirm',dict(cmd,api_version=1))
            self.assertEqual(response.status_code,503)
            self.assertEqual(json.loads(response.body)['error_code'],'unknown_result')
            self.assertFalse(json.loads(response.body)['resend'])
            other = server.desktop_command(self.bid,'confirm',dict(cmd,command_id='start-002',api_version=1))
            self.assertEqual(other.status_code,409)
            self.assertEqual(json.loads(other.body)['error_code'],'unknown_result')
        self.s.db.close()
        self.s = Store(self.path)
        retry = self.call('confirm',**cmd)
        self.assertEqual(len(calls),1)
        self.assertEqual(retry['state'],'unknown')
        self.assertFalse(retry['resend'])
        self.assertEqual(self.call('receipt',command_id='start-001')['state'],'unknown')

    def test_exact_translation_scope_real_worker_and_duplicate_click(self):
        def submit(cmd):
            response = server.desktop_command(self.bid,'confirm',dict(cmd,api_version=1))
            if not isinstance(response,dict):
                self.fail(response.body.decode())
            return response['data']
        before = self.s.db.total_changes
        cmd = self.start()
        self.assertEqual(before,self.s.db.total_changes)
        with patch.object(server,'store',self.s):
            first = submit(cmd)
            jid = first['job_id']
            try:
                self.assertEqual(submit(cmd)['job_id'],jid)
                deadline = time.monotonic()+8
                while not server.controls[jid]['finished'] and time.monotonic()<deadline:
                    time.sleep(.025)
                self.assertTrue(server.controls[jid]['finished'])
                state = self.s.db.execute('SELECT state,error FROM jobs WHERE id=?',(jid,)).fetchone()
                self.assertEqual(state[0],'completed',str(state[1]))
                self.assertEqual(self.s.db.execute('SELECT COUNT(*) FROM jobs').fetchone()[0],1)
                self.assertEqual(self.snap()['missing'],self.ids[::2])
                self.assertEqual(self.snap()['counts']['selected_units'],0)
                self.assertEqual(self.s.db.execute('SELECT text FROM paragraph_drafts').fetchone()[0],'雲擋住了陽光。')
            finally:
                server.controls[jid]['cancel'].set()
                server.controls.pop(jid,None)

    def test_pipeline_confirmation_keeps_original_scope_and_resumes_only_once(self):
        from test_core import make_epub
        self.bid = self.s.import_book(make_epub('ja'),'ja')
        settings = dict(translation=dict(backend='chat',model='first'),
                        understanding=dict(backend='chat',model='long'))
        task = dict(mode='pipeline',scope='selected',chapters=[0],profiles=settings,
                    workflow=dict(adoption='manual',manual_scope='all_units'),
                    language_overrides={'0':'ja'})

        def submit(spec, action):
            view = self.call('workflow',spec=spec)
            self.assertTrue(view['actions'][action]['enabled'], view['actions'][action]['reason'])
            cmd = dict(api_version=1,command_id='pipeline-'+action,action=action,spec=spec,
                       preview_revision=view['preview_revision'])
            response = server.desktop_command(self.bid,'confirm',cmd)
            self.assertIsInstance(response,dict,getattr(response,'body',None))
            first = response['data']
            repeat = server.desktop_command(self.bid,'confirm',cmd)['data']
            self.assertTrue(repeat['replayed'])
            self.assertEqual(first['run_id'],repeat['run_id'])
            return first['run_id']

        with patch.object(server,'store',self.s), patch.object(server.book_pipeline,'launch') as start:
            rid = submit(task,'start')
            self.assertEqual(submit(dict(run=rid,review_mode='machine'),'change_policy'),rid)
            start.assert_called_once()
            self.assertEqual(submit(dict(run=rid,profiles={'translation':{'model':'next'}}),'resume'),rid)
            self.assertEqual(start.call_count,2)
            original, resumed = [a.args[2] for a in start.call_args_list]
            self.assertEqual(original['chapter_languages'],resumed['chapter_languages'])
            self.assertEqual(resumed['translation']['model'],'first')
            self.assertEqual(resumed['workflow']['review_mode'],'machine')
            self.assertEqual(resumed['workflow']['human_confirmation']['manual_scope'],'all_units')
            self.assertEqual(self.s.db.execute('SELECT COUNT(*) FROM jobs').fetchone()[0],0)

    def test_preview_cannot_be_reused_for_a_different_scope(self):
        cmd = self.start()
        altered = copy.deepcopy(cmd)
        altered['spec']['selection']['paragraphs'] = {k:[self.ids[0]] for k in self.pick['paragraphs']}
        self.assertRaises(Conflict,self.call,'confirm',**altered)
        self.assertEqual(self.s.db.execute('SELECT COUNT(*) FROM jobs').fetchone()[0],0)
        self.assertEqual(self.call('receipt',command_id='start-001')['state'],'blocked')
