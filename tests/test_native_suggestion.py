"""Native correction commands, using a deferred local reply and no provider."""
import tempfile
import unittest

from test_pre_snapshot import create_example
from store import Conflict, Store, dumps
import desktop_contract
import dispatch_state
import hierarchy
import segmentation


class NativeSuggestion(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        s = self.s = Store(tmp.name)
        self.addCleanup(s.db.close)
        self.bid, _, ids, pick = create_example(s, language='ja')
        self.query = dict(chapter=0, selection=pick)
        self.unit = s.units(self.bid,0)['items'][0]['id']
        u = s.unit(self.unit)
        self.text = segmentation.join_parts(u,['樹搖晃了。','𠮷野的悠也叫悠。','下雨了。'])
        selected = s.revision(u,self.text,'fixture',select=True)
        self.selection = dict(query=self.query,paragraph_id=ids[1],selected=selected,version=1,
                              draft_version=0,range_utf16=[7,8],before='悠')
        self.spec = dict(self.selection,instruction='',profile=dict(backend='codex',model='example'))
        self.sent = 0

    def call(self,op,**body):
        return desktop_contract.handle(self.s,self.bid,op,dict(api_version=1,**body),
            launchers={'translate':self.launch})['data']

    def launch(self,args):
        self.sent += 1
        self.span = args['selection']
        packet = dict(unit_id=self.unit,task='rewrite_selection',current_translation=self.text,selection=self.span)
        self.assertEqual(self.text[self.span['start']:self.span['end']],'悠')
        with self.s.atomic_write():
            db = self.s.db
            db.execute("INSERT INTO jobs VALUES('job',?,?,'running',0,0,1,NULL,1)",
                       (self.bid,dumps(dict(args['config'],selection=self.span))))
            db.execute("INSERT INTO requests VALUES('req','job',0,?,?,NULL)",(self.unit,dumps(packet)))
            dispatch_state.pin(self.s,'req',packet,'scope')
            db.execute("INSERT INTO request_dispatches VALUES('a','req','started',1,1)")
        return dict(id='job')

    def send(self):
        view = self.call('suggestion',spec=self.spec)
        command = dict(command_id='rewrite-1',action='suggest',spec=self.spec,preview_revision=view['preview_revision'])
        self.assertEqual(self.sent,0)
        self.call('confirm',**command)
        self.assertTrue(self.call('confirm',**command)['replayed'])
        self.assertEqual(self.sent,1)

    def test_late_manual_edit_never_resends_or_retires_a_missing_reply(self):
        self.send()
        spec = dict(self.selection,after='小悠')
        view = self.call('correction',spec=spec)
        self.call('confirm',command_id='manual-1',action='edit',spec=spec,preview_revision=view['preview_revision'])
        with self.s.atomic_write():
            dispatch_state.retire_superseded(self.s,'req')
            self.assertEqual(dispatch_state.job_state(self.s,'job')['dispatch_state'],'delivery_unknown')
            self.s.db.execute("UPDATE request_dispatches SET state='stored'")
            dispatch_state.retire_superseded(self.s,'req')
            self.s.db.execute("UPDATE jobs SET state='failed'")
        self.assertEqual(dispatch_state.unknown(self.s,'job'),[])
        result = self.call('suggestion')
        self.assertEqual((result['state'],result['dispatches'],result['tokens']),('stale',1,None))
        with self.assertRaises(Conflict):
            self.call('confirm',command_id='adopt-old',action='adopt',spec=dict(suggestion_id='rewrite-1'),
                      preview_revision=result['preview_revision'])
        self.assertEqual(self.sent,1)

    def test_received_reply_requires_explicit_pick_and_does_not_become_a_finalization(self):
        self.send()
        with self.s.atomic_write():
            target = self.text[:self.span['start']]+'小悠'+self.text[self.span['end']:]
            candidate = self.s.revision(self.s.unit(self.unit),target,'fixture',request='req')
            self.s.db.execute("UPDATE requests SET receipt=?",(dumps(dict(saved=True,candidate_id=candidate)),))
            dispatch_state.saved(self.s,'req')
            self.s.db.execute("UPDATE jobs SET state='completed'")
        result = self.call('suggestion')
        self.assertEqual(result['state'],'ready')
        self.assertEqual(self.s.unit(self.unit)['version'],1)
        receipt = self.call('confirm',command_id='adopt-new',action='adopt',spec=dict(suggestion_id='rewrite-1'),
                            preview_revision=result['preview_revision'])
        self.assertFalse(receipt['whole_unit_finalized'])
        self.assertEqual(receipt['anchor']['range_utf16'],[7,9])
        self.assertEqual(hierarchy.blocks(self.s,self.bid,0)[2][1][1].target,'𠮷野的悠也叫小悠。')
        self.assertEqual(self.call('suggestion')['state'],'none')
        self.assertEqual(self.sent,1)


if __name__ == '__main__':
    unittest.main()
