import unittest
from unittest.mock import patch
import tempfile
import test_independent_checks as fx
import editions
import epub
import translation_coverage as tc
import review_state
import local_repair
from store import Store,Conflict


class Delivery(unittest.TestCase):
    def setUp(self):
        t=tempfile.TemporaryDirectory()
        self.addCleanup(t.cleanup)
        self.store=Store(t.name)
        self.addCleanup(self.store.db.close)
        self.bid=self.store.import_book(fx.source(['門はまだ開かない。']),'ja','source')
        self.k=self.store.units(self.bid)['items'][0]['id']
        self.store.revision(self.store.unit(self.k),'門還沒開。','模型',select=True,expected=0)

    def decision(self,action):
        v=tc.detail(self.store,self.k)
        return tc.decide(self.store,self.k,dict(action=action,spot='meaning',basis=v['basis'],
                        authority=v['authority'],reason='逐句對照'))

    def test_confirm_omission_revoke_and_stale_export(self):
        p=editions.preview(self.store,self.bid)
        self.assertEqual(p['publication']['completeness']['unchecked'],1)
        self.decision('omission')
        bad=editions.preview(self.store,self.bid)
        self.assertEqual(bad['publication']['state'],'blocked')
        with self.assertRaises(Conflict):
            editions.verify_preview(bad,dict(preview_revision=p['revision'],acknowledge_saved=True),False)
        with self.assertRaises(ValueError):
            editions.verify_preview(bad,dict(acknowledge_saved=True),False)
        self.decision('verified')
        ok=editions.preview(self.store,self.bid)
        self.assertEqual(ok['publication']['completeness']['verified'],1)
        result=editions.create(self.store,self.bid,dict(request_key='bilingual',preview_revision=ok['revision'],bilingual=True))
        self.assertEqual(result['publication']['state'],'verified')
        self.assertIsNone(self.decision('revoke')['semantic_verified'])

    def test_explicit_unchecked_and_broken_output(self):
        p=editions.preview(self.store,self.bid)
        with self.assertRaises(ValueError):
            editions.verify_preview(p,{},False)
        opts=dict(request_key='publication',preview_revision=p['revision'],acknowledge_saved=True)
        with patch.object(epub,'replace_inner',return_value=None),self.assertRaises(epub.EpubError):
            editions.create(self.store,self.bid,opts)
        self.assertEqual(editions.create(self.store,self.bid,opts)['state'],'ready')

    def test_once_and_only_same_step(self):
        c=dict(current_translation='門關著。',prior_checks={'audit':[dict(omissions=[dict(quote='まだ')])]})
        with self.store.atomic_write():
            for owner in ('job/a','job/a'):
                tc.reserve(self.store,self.store.unit(self.k),c,owner)
            with self.assertRaises(Conflict):tc.reserve(self.store,self.store.unit(self.k),c,'job/b')

    def test_exact_anchor_and_read_only_neighbours(self):
        gap=dict(quote='門はまだ開かない。',at=4,left='鐘響了。',right='兩人等著。')
        text='鐘響了。兩人等著。'
        spans=local_repair.bind(text,[dict(before='',insertion=gap)])
        result,_=local_repair.apply(text,spans,[dict(span_id=spans[0]['span_id'],before='',after='門還沒開。')])
        self.assertEqual(result,'鐘響了。門還沒開。兩人等著。')
        with self.assertRaises(Conflict):tc.anchor(text+text,gap)
        with self.assertRaises(Conflict):tc.anchor(text,dict(gap,at=3))

    def test_reuse_requires_evidence_and_pending_remains_blocked(self):
        row=tc.detail(self.store,self.k)
        summary,units=tc.rollup({self.k:row},{self.k:dict(passed=True,application='沿用')})
        self.assertEqual(summary['verified'],1)
        self.assertEqual(units[self.k]['application'],'沿用')
        summary,_=tc.rollup({self.k:row},{self.k:dict(passed=None,application='等待套用',pending=True)})
        self.assertEqual((summary['verified'],summary['blocked']),(0,1))

    def test_finalization_preserved_when_new_gap_reported(self):
        view=review_state.projection(self.store,self.bid)
        review_state.verify_unit(self.store,self.k,dict(basis=view['_unit_basis'][self.k]))
        r=self.decision('omission')
        self.assertTrue(r['human_finalized'])
        self.assertFalse(r['translation_complete'])
        self.assertTrue(r['protected'])
        self.assertEqual(r['target'],'門還沒開。')
