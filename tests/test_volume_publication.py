"""E03b publication gates. Synthetic TWBooks only."""
import io
import sys
import zipfile
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]/'core'))
import editions
from store import Conflict
from test_series_sources import SourceFixture, book
from test_volume_handoff import split
from test_hierarchy import publish
from volume_sample import sample


def contents(store, edition):
    with zipfile.ZipFile(io.BytesIO(editions.file_bytes(store,edition['id']))) as z:
        return '\n'.join(z.read(p).decode() for p in z.namelist() if p.endswith('.xhtml'))


class VolumePublication(SourceFixture):
    def request(self, bid, volume, key='volume-test-001'):
        preview = editions.preview(self.s,bid,volume)
        return dict(request_key=key,volume=volume,preview_revision=preview['revision'],acknowledge_saved=True)

    def select(self, bid, chapters):
        for u in self.s.units(bid)['items']:
            if u['chapter'] in chapters:
                text=u['source_text']
                for src,dst in [('森の中へ歩いた','走進森林'),('港に着いた','抵達港口'),('朝の港','清晨的港口'),
                                ('光は港に立った。海は静かだった','光站在港口。海面很平靜'),
                                ('次の灯台へ','前往下一座燈塔'),('白い灯台','白色燈塔'),
                                ('月島ひかりは灯台の扉を開けた','月島光打開燈塔的門')]:
                    text=text.replace(src,dst)
                self.s.edit(u['id'],text,u['version'])

    def test_copy_is_not_a_translation(self):
        bid=self.s.import_book(sample(),'ja','source')
        split(self.s,bid,2)
        for u in self.s.units(bid)['items']:
            self.s.edit(u['id'],u['source_text'],u['version'])
        first=editions.preview(self.s,bid)['volumes'][0]['id']
        with self.assertRaises(ValueError):
            editions.create(self.s,bid,self.request(bid,first))

    def test_volume_preview_bound_to_membership_and_not_unrelated_text(self):
        bid = self.s.import_book(sample(),'ja','source')
        split(self.s,bid,2)
        upper,lower = editions.preview(self.s,bid)['volumes']
        self.select(bid,[0,1])
        request = self.request(bid,upper['id'])
        self.assertEqual(editions.preview(self.s,bid)['missing'],2)
        self.select(bid,[2])
        result = editions.create(self.s,bid,request)
        self.assertEqual(result['publication']['total'],5)
        self.assertEqual(result['publication']['state'],'verified')
        self.assertNotIn('遠い島',contents(self.s,result))
        with self.assertRaises(Conflict):
            editions.create(self.s,bid,dict(request,volume=lower['id']))
        request = self.request(bid,upper['id'],'changed-plan')
        split(self.s,bid,1)
        with self.assertRaises(Conflict):
            editions.create(self.s,bid,request)
        current = editions.preview(self.s,bid)['volumes'][0]
        report = editions.preview(self.s,bid,current['id'])
        self.assertEqual(len(report['unresolved_links']),1)
        self.assertEqual(report['publication']['state'],'blocked')

    def test_shared_xhtml_keeps_original_coordinates_and_omits_other_volumes(self):
        bid = self.body(book('<div><h1>第一章</h1><p>朝日が昇った。</p><h1>第二章</h1>'
                             '<p>森の中へ歩いた。</p><h1>第三章</h1><p>港に着いた。</p></div>'))['book']
        split(self.s,bid,1)
        self.select(bid,[1,2])
        lower = editions.preview(self.s,bid)['volumes'][1]
        edition = editions.create(self.s,bid,self.request(bid,lower['id']))
        text = contents(self.s,edition)
        self.assertNotIn('朝日が',text)
        self.assertNotIn('第一章',text)
        self.assertIn('走進森林',text)
        self.assertIn('抵達港口',text)
        self.assertEqual(edition['publication']['toc'],2)

    def test_txt_single_volume_leaves_the_rest_untranslated(self):
        bid = publish(self)
        split(self.s,bid,1)
        self.select(bid,[0])
        first = editions.preview(self.s,bid)['volumes'][0]
        result = editions.create(self.s,bid,self.request(bid,first['id']))
        self.assertEqual(result['missing'],0)
        self.assertIn('风铃',contents(self.s,result))
        self.assertNotIn('他的帮手',contents(self.s,result))
        self.assertGreater(editions.preview(self.s,bid)['missing'],0)
