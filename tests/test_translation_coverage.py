"""TC01–03. Original examples only, no provider traffic."""
import unittest
import tempfile
import test_independent_checks as fx
import test_txt_source
import translation_coverage as tc
import segmentation
import sakura_wire
import galtransl_wire
import person_context
import review_state
from store import Conflict,Store


def item(source,key='abcd0000'):
    return dict(source_text=source,id=key,version=1,selected='saved',mapping={},
                resource='r',tag='p',chapter=0)


class Coverage(unittest.TestCase):
    def test_grouped_repetition_missing_tail_and_empty(self):
        u=segmentation.group_units([item('鐘だ。'),item('鐘だ。','abcd0001')])[0]
        self.assertEqual(tc.inspect(u,'鐘。')['missing'],2)
        self.assertEqual(tc.inspect(u,segmentation.join_parts(u,['鐘。','']))['missing'],1)
        ok=tc.inspect(u,segmentation.join_parts(u,['鐘。','鐘。']))
        self.assertEqual(len(ok['blocks']),2)
        self.assertEqual(ok['missing'],0)
        self.assertIsNone(ok['semantic_verified'])

    def test_fragment_positions(self):
        self.assertEqual(list(tc.kana('😀花ｶ[[abcdef01:2]]ナ白')) ,[(2,18)])
        self.assertEqual(list(tc.kana('文な，月')) ,[(1,2)])
        self.assertTrue(tc.inspect(item('火山'),'火山')['translation_complete'])
        self.assertTrue(tc.inspect(item('2時間だ。'),'120 分鐘。')['advisory'])
        self.assertTrue(tc.inspect(item('閉じない。'),'關上了。')['advisory'])

    def test_scoped_draft_guidance(self):
        u=item('ソラさんは来た。')
        packet=dict(unit_id=u['id'],source_text=u['source_text'],terms=[],person_context={})
        tc.name_policy.attach(packet,[packet],[],'translate')
        for value in (sakura_wire.prompt(packet,[u['source_text']]),
                      str(galtransl_wire.context_for(packet,[u['source_text']]))):
            self.assertIn('索拉桑',value)
        r=tc.inspect(u,'索拉桑來了。')
        self.assertTrue(r['translation_complete'])
        self.assertFalse(r['terminology_resolved'])
        self.assertNotIn('暫譯',str(packet['terms']))

    def test_book_inputs_and_scoped_exception(self):
        src='ソラさんが来た。'
        for data in (fx.source([src,src]),test_txt_source.TxtProjectionTests().project(
                ('第一話 測試\n'+src+'\n'+src).encode('utf8'))[0]):
            with tempfile.TemporaryDirectory() as tmp:
                s=Store(tmp)
                try:
                    bid=s.import_book(data,'ja','source')
                    keys=[r['id'] for r in s.units(bid)['items'] if src in r['source_text']]
                    self.assertTrue(keys)
                    key=keys[0]
                    s.edit(key,'ソラさん到場。',0)
                    r=tc.detail(s,key)
                    self.assertEqual(r['missing'],1)
                    f=next(i for i in r['findings'] if i['kind']=='kana')
                    def decide(rec,action):
                        return tc.decide(s,key,dict(basis=rec['basis'],authority=rec['authority'],
                            action=action,spot=f['key'],reason='本處保留引文'))
                    a=decide(r,'allow')
                    self.assertEqual(a['missing'],0)
                    self.assertFalse(a['terminology_resolved'])
                    with self.assertRaises(Conflict):decide(r,'allow')
                    self.assertEqual(decide(a,'revoke')['missing'],1)
                    self.assertNotIn('_coverage',review_state.overview(s,bid))
                finally:
                    s.db.close()
