"""Coverage must be proven from prose in the original, not translated language."""
from pathlib import Path
import io
import json
import sqlite3
import sys
import tempfile
import unittest
import zipfile
import zlib

sys.path.insert(0,str(Path(__file__).resolve().parents[1]/'core'))
import editions
import epub
import manuscript
import series_source
import source_coverage
from series_workshop import Workshop
from store import Store,dumps
from test_segmentation import fixture,legacy_import


MIXED = '<div>雨が降り出した。<p>傘を開いた。</p>駅へ走った。</div><aside>挿話の注釈。</aside>'
PATH = 'OEBPS/chapter.xhtml'


def book(body):
    files=epub.container(fixture())
    files[PATH]=('<html xmlns="http://www.w3.org/1999/xhtml" xmlns:epub="http://www.idpf.org/2007/ops">'
                 '<head><title>位置</title></head><body>'+body+'</body></html>').encode()
    out=io.BytesIO()
    with zipfile.ZipFile(out,'w') as archive:
        for f,data in files.items():
            archive.writestr(f,data)
    return out.getvalue()


def read(raw):
    resources=epub.container(raw)
    documents=series_source.package(resources)[3]
    return series_source.content(resources,documents[0]['path'])[1]


class CoverageTests(unittest.TestCase):
    def setUp(self):
        tmp=tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.store=Store(Path(tmp.name)/'lib')
        self.addCleanup(self.store.db.close)

    def fill(self,bid):
        for u in self.store.units(bid)['items']:
            self.store.edit(u['id'],'譯'+u['source_text'],u['version'])

    def stats(self,bid):
        return editions.preview(self.store,bid)['coverage']

    def test_physical_coordinates_against_original_epub_not_the_work_tree(self):
        import context_positions
        from store import Conflict
        raw=book('<div>前文<p>中段</p>後文</div><aside>直接註釋</aside>')
        for mode in ('context','source'):
            bid=self.store.import_book(raw,'ja',mode)
            _,_,blocks=context_positions.load(self.store,bid,0)
            expected=['前文','中段','後文','直接註釋']
            self.assertEqual([b.text for b in blocks],expected)
            with zipfile.ZipFile(self.store.path/(bid+'.epub')) as z:
                original=epub.xml(z.read(PATH))
            for block,text,slot in zip(blocks,expected,['text','text','tail','text'],strict=True):
                loc=block.locate(0,len(text))
                self.assertTrue(loc['evidence_eligible'])
                self.assertIn('working',loc)
                self.assertEqual(loc['slots'][0]['slot'],slot)
                source,=original.xpath(loc['xpath'])
                self.assertEqual(getattr(source,slot),text)
                self.assertEqual(block.from_source(block.source_evidence(0,len(text))),(0,len(text)))
            after=blocks[2]
            self.assertEqual(after.locate(0,2)['working']['slots'][0]['slot'],'text')
            bad=after.locate(0,2)
            bad['slots'][0]['slot']='text'
            with self.assertRaises(Conflict):
                after.from_source(bad)
            after.origin.pop('source_slots')
            legacy=after.locate(0,2)
            self.assertNotIn('xpath',legacy)
            self.assertFalse(legacy['evidence_eligible'])
            with self.assertRaises(Conflict):
                after.source_evidence(0,2)

    def test_original_span_includes_inline_slots_without_ruby_readings(self):
        import context_positions
        raw=book('<div>前<em>星🌠</em> <ruby>都<rt>みやこ</rt></ruby>へ<!--note-->走<p>中</p>尾</div>')
        bid=self.store.import_book(raw,'ja')
        _,_,blocks=context_positions.load(self.store,bid,0)
        b=blocks[0]
        self.assertEqual(b.text,'前星🌠 都へ走')
        original=epub.xml(epub.container(raw)[PATH])
        for a,end in ((0,len(b.text)),(2,len(b.text)-1),(3,4),(4,5)):
            loc=b.source_evidence(a,end)
            parts=[]
            for row in loc['slots']:
                source,=original.xpath(row['xpath'])
                start,stop=row['cp']
                parts.append(getattr(source,row['slot'])[start:stop])
            self.assertEqual(''.join(parts),b.text[a:end])
            self.assertEqual(b.from_source(loc),(a,end))

    def test_full_body_and_tail_single_assignment_and_order(self):
        raw=book(MIXED)
        bid=self.store.import_book(raw,'ja','source')
        info=manuscript.current(self.store,bid)
        self.assertEqual(info[0]['coverage']['recovered'],3)
        self.assertEqual(self.stats(bid)['assigned'],4)
        with manuscript.open_book(self.store.path/(bid+'.epub'),info[0]) as db:
            ledger=json.loads(zlib.decompress(db.execute('SELECT ranges FROM source_ranges').fetchone()[0]))
        self.assertEqual([r[:2] for r in ledger],[[1,'text'],[2,'text'],[2,'tail'],[3,'text']])
        self.assertEqual(ledger[-1][5],'note')
        self.assertEqual(len({r[4] for r in ledger}),4)
        self.assertEqual(ledger[2][2:4],[0,6])
        self.assertTrue(editions.preview(self.store,bid)['chapters'][0]['first_missing'])
        with self.assertRaisesRegex(epub.EpubError,'未選稿'):
            self.store.export(bid,False,False)
        self.fill(bid)
        original=['雨が降り出した。','傘を開いた。','駅へ走った。','挿話の注釈。']
        for both in (False,True):
            result,missing=self.store.export(bid,both,False)
            self.assertFalse(missing)
            expected=[s for line in original for s in ([line,'譯'+line] if both else ['譯'+line])]
            self.assertEqual([series_source.text(e) for e in read(result).iter() if epub.local(e)=='p'],expected)
        self.assertEqual((self.store.path/(bid+'.epub')).read_bytes(),raw)

    def test_inline_link_ruby_caption_note_and_table(self):
        raw=book('前<em>半</em>行<a href="#f">註</a><p>中<ruby>星<rp>（</rp><rt>ほし</rt><rp>）</rp></ruby>段</p>'
                 '下半行<aside id="f" epub:type="footnote">註文</aside><figure><figcaption>圖說</figcaption></figure>'
                 '<table><caption>表題</caption><tr><td>格一<p>格二</p>格三</td><th>列名</th></tr></table>')
        bid=self.store.import_book(raw,'ja','source')
        self.assertEqual(self.stats(bid)['retained'],3)
        self.assertEqual(self.stats(bid)['unresolved'],0)
        self.assertEqual(len(self.store.units(bid)['items']),10)
        self.assertNotIn('（',self.store.units(bid)['items'][1]['source_text'])
        self.fill(bid)
        body=read(self.store.export(bid,True,False)[0])
        self.assertEqual(len(body.xpath('.//*[local-name()="rt"]')),1)
        self.assertEqual(len(body.xpath('.//*[local-name()="em"]')),2)
        self.assertEqual(len(body.xpath('.//*[local-name()="a"]')),2)
        self.assertEqual(len(body.xpath('.//*[local-name()="figcaption"]')),2)
        self.assertIn('格一譯格一格二譯格二格三譯格三',series_source.text(body))

    def test_empty_ruby_reading_cannot_consume_the_following_prose(self):
        import context_positions
        raw=book('<p><ruby>一<rt/></ruby>から<ruby>二<rp>（</rp><rt>に</rt><rp>）</rp></ruby>まで。</p>')
        bid=self.store.import_book(raw,'ja','source')
        unit=self.store.unit(self.store.units(bid)['items'][0]['id'])
        visible,_=context_positions.inline_text(unit['source_text'],unit['mapping'])
        self.assertEqual(visible,'一から二まで。')
        marks,_=context_positions.inline_layout(unit['source_text'],unit['mapping'],visible)
        self.assertEqual([m['reading'] for m in marks if m['kind']=='ruby'],['','に'])
        self.fill(bid)
        self.assertEqual(series_source.text(read(self.store.export(bid,False,False)[0])),'譯一から二まで。')

    def test_readonly_reader_includes_captions_quotes_and_verbatim_prose(self):
        bid=self.store.import_book(book('<blockquote>引文</blockquote><pre>刻印</pre><address>王都</address>'
                 '<table><caption>清單</caption><tr><td>水晶</td></tr></table>'),'ja','source')
        self.fill(bid)
        edition=editions.create(self.store,bid,dict(request_key='caption-reading-test'))
        values=[json.loads(row[0])['source'] for row in self.store.db.execute(
             'SELECT data FROM edition_units WHERE edition=? ORDER BY ordinal',(edition['id'],))]
        self.assertEqual(values,[[text] for text in ('譯引文','譯刻印','譯王都','譯清單','譯水晶')])

    def test_exclusion_and_restore_working_copy(self):
        bid=self.store.import_book(book(MIXED),'ja','source')
        tool=Workshop(self.store)
        doc=manuscript.current(self.store,bid)[0]['documents'][0]['id']
        u=self.store.units(bid)['items'][0]
        key=self.store.unit(u['id'])['node']
        tool.publish_layout(bid,{'version':1,'hidden_paragraphs':{doc:[key]}})
        self.assertEqual(self.stats(bid)['manual'],1)
        self.assertEqual(self.stats(bid)['assigned'],3)
        self.assertNotIn('雨が',series_source.text(read(self.store.export(bid,False,True)[0])))
        tool.publish_layout(bid,{'version':2,'hidden_paragraphs':{}})
        self.assertEqual(self.stats(bid)['assigned'],4)
        self.assertEqual(self.stats(bid)['manual'],0)
        self.assertEqual(self.store.units(bid)['items'][0]['id'],u['id'])

    def test_unowned_unsupported_and_repeated_targets_fail_closed(self):
        bid=self.store.import_book(book('<table>不可直接置於表格<tr><td>格子</td></tr></table>'),'ja')
        self.fill(bid)
        stats=self.stats(bid)
        self.assertEqual(stats['unresolved'],1)
        self.assertEqual(stats['issues'][0]['source_node'],1)
        self.assertEqual(stats['issues'][0]['sample'],'不可直接置於表格')
        options=dict(draft=True,request_key='incomplete-edition-confirm')
        with self.assertRaisesRegex(ValueError,'請確認來源'):
            editions.create(self.store,bid,options)
        edition=editions.create(self.store,bid,dict(options,acknowledge_saved=True))
        self.assertEqual(edition['source_issues'],1)
        for both in (False,True):
            with self.assertRaisesRegex(epub.EpubError,'來源覆蓋'):
                self.store.export(bid,both,False)
        data,missing=self.store.export(bid,False,True)
        self.assertEqual(len(missing),1)
        self.assertIn('不可直接置於表格',series_source.text(read(data)))
        bid=self.store.import_book(book(MIXED),'ja','source')
        self.fill(bid)
        a,b,*_=self.store.units(bid)['items']
        with self.store.db:
            self.store.db.execute("""UPDATE units SET data=json_set(data,'$.node',?) WHERE id=?""",
                                  (self.store.unit(a['id'])['node'],b['id']))
        self.assertEqual(self.stats(bid)['duplicate'],1)
        self.assertEqual(self.stats(bid)['unresolved'],2)
        with self.assertRaisesRegex(epub.EpubError,'重複分配'):
            self.store.export(bid,False,False)
        body=read(self.store.export(bid,False,True)[0])
        self.assertIn('雨が降り出した。傘を開いた。',series_source.text(body))

    def test_legacy_and_v1_without_inventory_read_only(self):
        raw=book(MIXED)
        legacy=legacy_import(self.store,raw)
        self.fill(legacy)
        self.assertEqual(self.stats(legacy)['unresolved'],3)
        self.assertEqual(self.stats(legacy)['issues'][1]['sample'],'駅へ走った。')
        with self.assertRaisesRegex(epub.EpubError,'來源覆蓋'):
            self.store.export(legacy,True,False)
        data,missing=self.store.export(legacy,True,True)
        self.assertTrue(missing)
        self.assertEqual(series_source.text(read(data)).count('駅へ'),1)
        bid=self.store.import_book(raw,'ja','source')
        self.fill(bid)
        scan,settings,_=manuscript.current(self.store,bid)
        doc=scan['documents'][0]
        path=self.store.path/(bid+'.epub')
        db=sqlite3.connect(manuscript.filename(path))
        with db:
            db.execute('DROP TABLE source_ranges')
            db.execute("DELETE FROM blocks WHERE node=?", (2,))
        db.close()
        scan.pop('coverage')
        scan['manuscript']['sha256']=manuscript.checksum(manuscript.filename(path))
        with self.store.db:
            self.store.db.execute('UPDATE workshop_sources SET scan=? WHERE book=?',(dumps(scan),bid))
        before=self.store.db.total_changes
        self.assertGreater(self.stats(bid)['unresolved'],0)
        with self.assertRaisesRegex(epub.EpubError,'來源覆蓋'):
            self.store.export(bid,False,False)
        self.assertEqual(before,self.store.db.total_changes)
        self.assertTrue(all(u['locked'] for u in self.store.units(bid)['items']))

    def test_combined_navigation_document_does_not_swallow_prose(self):
        bid=self.store.import_book(book('<nav epub:type="toc"><ol><li>目錄</li></ol></nav><aside>後記。</aside>'),'ja')
        stats=self.stats(bid)
        self.assertEqual((stats['assigned'],stats['retained'],stats['unresolved']),(1,1,0))
        self.fill(bid)
        body=read(self.store.export(bid,False,False)[0])
        self.assertEqual(series_source.text(body),'目錄譯後記。')
