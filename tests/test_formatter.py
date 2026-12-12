"""Synthetic publications. Verify actual text, layout, recovery, and original coordinates."""
import io
from pathlib import Path
import sys
import tempfile
import time
import unittest
import zipfile

sys.path.insert(0,str(Path(__file__).resolve().parents[1]/'core'))
import context_positions
import epub
import formatter
import manuscript
from series_workshop import Workshop,layout_settings
from store import Conflict,Store
from test_core import make_epub
import txt_source

BANNER='★☆★輕小說文庫(www.wenku8.com)☆★☆'
FOOT='更多精彩熱門日本輕小說、動漫小說，盡在輕小說文庫(www.wenku8.com)'
SOURCE='臺版 轉自 星光小組'
PERSON='錄入：海月'
CREDITS='<h1>製作人員</h1><p>'+SOURCE+'\n'+PERSON+'</p><p>最後更新：2025-03-09</p>'
LINES=['雪夜🌙，少年走進森林深處，聽見了第%d聲鐘響。'%i for i in range(36)]


def volume(contents,credits=None):
    files=epub.container(make_epub())
    def page(s):
        return ('<html xmlns="http://www.w3.org/1999/xhtml"><head><title>星夜</title></head><body>'+s+'</body></html>').encode()
    files['OEBPS/chapter.xhtml']=page(contents)
    if credits:
        path='OEBPS/content.opf'
        files[path]=files[path].replace(b'</manifest>',b'<item id="credits" href="Credits.xhtml" media-type="application/xhtml+xml"/></manifest>').replace(
                    b'</spine>',b'<itemref idref="credits"/></spine>')
        files['OEBPS/Credits.xhtml']=page(credits)
    data=io.BytesIO()
    with zipfile.ZipFile(data,'w') as z:
        for name,raw in files.items():
            z.writestr(name,raw)
    return data.getvalue()


class FormatterTests(unittest.TestCase):
    def setUp(self):
        tmp=tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root=Path(tmp.name)
        self.store=Store(self.root/'store')
        self.addCleanup(self.store.db.close)
        self.w=Workshop(self.store)

    def txt(self,text):
        path=self.root/'sample.txt'
        path.write_bytes(text.encode('utf-8-sig'))
        return path,manuscript.build(manuscript.filename(path),path.read_bytes(),title='星夜')

    def export_txt(self,path,scan,**values):
        draft,_=manuscript.render(path,scan,layout_settings(scan,values),'星夜','sample')
        return txt_source.extract(draft).decode('utf-8')

    def publish(self,raw):
        path=self.root/'import.txt'
        path.write_bytes(raw)
        batch=self.w.start([str(path)])['id']
        until=time.monotonic()+10
        while (state:=self.w.get(batch))['stage']!='ready':
            self.assertLess(time.monotonic(),until)
            time.sleep(.015)
        entry=state['entries'][0]
        self.assertEqual(entry['stage'],'ready',entry.get('error'))
        result=self.w.publish(batch,dict(title='夜空',request_key='create',entries=[dict(id=entry['id'],order=1)]))
        self.assertEqual(result['entries'][0]['status'],'published',result)
        return result['entries'][0]['book']

    def test_dense_txt_restores_whole_or_one_group_with_extra_space(self):
        lines=[BANNER,'第一章 星夜',SOURCE,PERSON]+['    '+v for v in LINES]+['＊　＊　＊','','　「晚安。」',FOOT]
        text='\n\n'.join(lines)
        path,scan=self.txt(text)
        info=scan['formatter']
        self.assertTrue(info['dense'] and info['indent'])
        self.assertEqual([i['kind'] for i in info['groups']],['banner','credits','advert'])
        self.assertEqual(info['groups'][1]['context'][0]['text'],LINES[0])
        self.assertTrue(info['samples'][0]['before'].endswith('\n\n'))
        self.assertEqual(self.export_txt(path,scan).splitlines(),['第一章 星夜',*LINES,'＊　＊　＊','','','　「晚安。」'])
        self.assertEqual(self.export_txt(path,scan,clean_spacing=False,clean_extras=False),text)
        restored=self.export_txt(path,scan,keep_groups=[info['groups'][1]['id']])
        self.assertIn(SOURCE+'\n'+PERSON+'\n'+LINES[0],restored)
        self.assertNotIn(BANNER,restored)
        self.assertNotIn(FOOT,restored)
        self.assertEqual(path.read_bytes(),text.encode('utf-8-sig'))

    def test_dialogue_url_publication_and_scene_are_not_credits(self):
        text='\n'.join(['第一章 消息','「圖源：海月」','https://www.wenku8.com/','轉自 星光小組',PERSON,
                        '＊　＊　＊',BANNER,'◆◇'*16,'　海月說，這是她的回答。','　海月說，這是她的回答。'])
        path,scan=self.txt(text)
        self.assertFalse(scan['formatter']['groups'])
        self.assertEqual(self.export_txt(path,scan),text)

    def test_sparse_and_verse_keep_indents_and_lines(self):
        prose='\n\n'.join('    '+v for v in LINES)
        verse='第二章 詩歌\n\n    山月\n\n        照雪\n\n    夜　空'
        path,scan=self.txt('第一章 星夜\n\n'+prose+'\n\n'+verse)
        self.assertTrue(scan['formatter']['dense'])
        output=self.export_txt(path,scan)
        self.assertIn(LINES[0]+'\n'+LINES[1],output)
        self.assertTrue(output.endswith(verse),repr(output[-55:]))

    def test_txt_work_units_mapped_to_original_and_draft_cannot_be_lost(self):
        raw='\r\n\r\n'.join(['第一章 星夜',SOURCE,PERSON]+['    '+v for v in LINES]).encode('utf-8-sig')
        bid=self.publish(raw)
        layout=self.w.layout(bid)
        self.assertEqual(layout['preview']['scope']['excluded'],2)
        _,units,blocks=context_positions.load(self.store,bid,0)
        self.assertEqual([b.text for b in blocks],['第一章 星夜',*LINES])
        for b in blocks[1:]:
            loc=b.locate(1,5)
            self.assertEqual(b.from_source(loc),(1,5))
            self.assertEqual(raw[slice(*loc['bytes'])].decode('utf-8'),b.text[1:5])
        unit=next(u for u in units if LINES[0] in u['source_text'])
        self.store.edit(unit['id'],unit['source_text'].replace('雪夜','冬夜'),0)
        draft=lambda:txt_source.extract(self.store.export(bid,False,True)[0]).decode()
        self.assertIn('冬夜🌙',draft())
        self.assertNotIn(PERSON,draft())
        with self.assertRaises(Conflict):
            self.w.publish_layout(bid,dict(layout['settings'],version=1,clean_spacing=False))
        self.assertEqual(self.w.layout(bid)['version'],1)
        self.assertIn('冬夜🌙',draft())

    def test_auto_exclusions_remain_separate_from_manual_hidden(self):
        bid=self.publish(('\n'.join(['第一章 星夜',SOURCE,PERSON,'天色漸暗。','晚安。'])).encode())
        layout=self.w.layout(bid)
        g=layout['scan']['formatter']['groups'][0]
        manual={g['document']:[g['items'][0]['node']]}
        self.w.publish_layout(bid,dict(layout['settings'],version=1,hidden_paragraphs=manual))
        new=self.w.publish_layout(bid,dict(layout['settings'],version=2,keep_groups=[g['id']],hidden_paragraphs=manual))
        self.assertEqual(new['preview']['scope']['restored'],1)
        self.assertEqual(new['preview']['scope']['excluded'],1)
        self.assertEqual(self.store.units(bid,query=SOURCE)['total'],0)
        self.assertGreater(self.store.units(bid,query=PERSON)['total'],0)

    def test_only_independent_credits_removed_and_contributors_preserved(self):
        chapters='<h1>星夜</h1><p>雪景。</p>'
        bid=self.store.import_book(volume(chapters,CREDITS),'ja')
        layout=self.w.layout(bid)
        group=layout['scan']['formatter']['groups'][0]
        self.assertTrue(group['whole'])
        self.assertFalse(layout['settings']['collapse_spaces'])
        self.assertEqual(layout['preview']['scope']['excluded'],3)
        result=self.store.export(bid,False,True)[0]
        with zipfile.ZipFile(io.BytesIO(result)) as z:
            self.assertTrue(any(PERSON in z.read(k).decode() for k in z.namelist() if k.endswith('.opf')))
            self.assertFalse(any(PERSON in z.read(k).decode() for k in z.namelist() if k.endswith('.xhtml')))
        self.w.publish_layout(bid,dict(layout['settings'],version=1,clean_extras=False))
        self.assertGreater(self.store.units(bid,query=PERSON)['total'],0)

    def test_never_remove_mixed_page_unknown_title_anchor_or_extra_text(self):
        for i,page in enumerate((CREDITS+'<p>那時，門開了。</p>',CREDITS.replace('<p>','<p id="place">',1),
                       CREDITS.replace(SOURCE,'【失落的星星】\n'+SOURCE),CREDITS.replace(PERSON,PERSON+'\n「再等等。」'),
                       CREDITS.replace('<p>','<p><img src="test.jpg"/>',1))):
            with self.subTest(case=i):
                raw=volume('<h1>第一章</h1><p>晚安。</p>',page)
                scan=manuscript.build(self.root/(str(i)+'.twbook'),raw)
                self.assertEqual(scan['formatter']['groups'],[])

    def test_epub_outer_padding_preserves_ruby_slots_and_internal_spacing(self):
        page='<h1>星夜</h1><p>\n    前方<ruby>星<rt>ほし</rt></ruby>　空  亮了。\n    </p><p>晚安。</p>'
        bid=self.store.import_book(volume(page),'ja')
        _,_,blocks=context_positions.load(self.store,bid,0)
        b=next(b for b in blocks if '前方' in b.text)
        self.assertTrue(b.text.startswith('前方') and b.text.endswith('　空  亮了。'),b.text)
        for a,z in ((0,1),(1,len(b.text)-1),(len(b.text)-2,len(b.text))):
            self.assertEqual(b.from_source(b.locate(a,z)),(a,z))
        with zipfile.ZipFile(io.BytesIO(self.store.export(bid,False,True)[0])) as z:
            text=''.join(z.read(k).decode() for k in z.namelist() if k.endswith('.xhtml'))
        self.assertIn('ほし',text)
        self.assertIn('　空  亮了。',text)

    def test_epub_protected_layout_and_non_space_cut(self):
        from lxml import etree
        for xml in ('<p class="poem">正文</p>','<p style="white-space: pre-wrap">正文</p>',
                    '<blockquote><p>正文</p></blockquote>','<p>正文<br/>正文</p>','<p>正文<img src="x"/>正文</p>'):
            node=etree.fromstring(xml.replace('正文','\n    歌聲\n    ').encode())
            para=next(node.iter('p'))
            self.assertEqual(formatter.outer_padding(para),(0,0))
        with self.assertRaises(ValueError):
            formatter.apply_cut(etree.fromstring(b'<p>abc</p>'),(1,3))

    def test_stale_unknown_and_legacy_options(self):
        _,scan=self.txt('第一章 星夜\n'+SOURCE+'\n'+PERSON+'\n清晨。')
        group=scan['formatter']['groups'][0]['id']
        for changes in ({'keep_groups':['unknown']},{'keep_groups':[group,group]},{'clean_extras':1},
                        {'clean_spacing':'yes'},{'keep_groups':[{}]},{'keep_groups':None}):
            with self.assertRaises(ValueError):layout_settings(scan,changes)
        del scan['formatter']
        self.assertNotIn('clean_spacing',layout_settings(scan,{}))
        with self.assertRaises(ValueError):layout_settings(scan,{'clean_spacing':True})
