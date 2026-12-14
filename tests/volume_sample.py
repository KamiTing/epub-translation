"""Original, tiny E03b sources. No external inference or personal library."""
from pathlib import Path
import json
import sys

sys.path[:0]=[str(Path(__file__).resolve().parent),str(Path.cwd()/'core')]


def sample():
    from test_series_workshop import fixture, XHTML
    from test_parallel_memory import png
    def page(body):
        return f'<html xmlns="{XHTML}"><head><title>霧笛</title></head><body>{body}</body></html>'
    return fixture({
        'book.opf': '<package xmlns="http://www.idpf.org/2007/opf" xmlns:dc="http://purl.org/dc/elements/1.1/">'
            '<metadata><dc:title>霧笛航路</dc:title><dc:language>ja</dc:language></metadata><manifest>'
            '<item id="s1" href="text/one.xhtml" media-type="application/xhtml+xml"/>'
            '<item id="s2" href="text/two.xhtml" media-type="application/xhtml+xml"/>'
            '<item id="s3" href="text/extra.xhtml" media-type="application/xhtml+xml"/>'
            '<item id="nav" href="nav.xhtml" media-type="application/xhtml+xml" properties="nav"/>'
            '<item id="fig" href="art.png" media-type="image/png"/>'
            '<item id="map" href="map.png" media-type="image/png"/></manifest>'
            '<spine><itemref idref="s1"/><itemref idref="s2"/><itemref idref="s3"/></spine></package>',
        'text/one.xhtml':page('<h1 id="a">第一章 朝の港</h1><p>光は港に立った。海は静かだった。</p>'
            '<figure><img alt="港口" src="../art.png"/></figure>'
            '<p><a href="two.xhtml#b">次の灯台へ</a></p>'),
        'text/two.xhtml':page('<h1 id="b">第二章 白い灯台</h1><p>月島ひかりは灯台の扉を開けた。</p>'),
        'text/extra.xhtml':page('<h1 id="c">第三章 遠い島</h1><p>月島ひかりは港を出て遠い島へ向かった。</p>'
            '<figure><img alt="離島" src="../map.png"/></figure>'),
        'map.png':png(),
        'nav.xhtml':page('<nav xmlns:epub="http://www.idpf.org/2007/ops" epub:type="toc"><ol>'
            '<li><a href="text/one.xhtml#a">第一章 朝の港</a></li>'
            '<li><a href="text/two.xhtml#b">第二章 白い灯台</a></li>'
            '<li><a href="text/extra.xhtml#c">第三章 遠い島</a></li></ol></nav>')
    })


def seed_reference(folder):
    # Simulate a previously approved bilingual reference in the closed test library.
    from test_parallel_memory import Cases, JP, item
    from series_workshop import Workshop
    import source_catalog, source_visibility, parallel_text
    from store import Store
    c=Cases()
    c.root=folder/'input'
    c.s=Store(folder)
    try:
        c.w=Workshop(c.s)
        c.sid=c.s.db.execute('SELECT id FROM series').fetchone()[0]
        works=source_catalog.catalog(c.s,c.sid)['works']
        assert len(works)==2,works
        w=next(w for w in works if len(w['sections'])==3)
        pt=dict(parallel_text.anchor(w),section=w['sections'][1]['id'])
        entries=source_visibility._work_blocks(c.s,c.sid,pt)[2]
        target=dict(pt,block=entries[0].block,offset=0)
        zh=c.make(send=True)
        name=item('月島光','月島光走到星砂塔前。')
        owner=c.approve(c.extract(c.packet(c.scope(zh),1),[name])[0],entity='new')
        jp=c.make(JP,'ja','original',send=True)
        spec=c.save_groups(c.pair(zh,jp),[1])
        entry=dict(name,original='月島ひかり',original_quote='月島ひかりは星砂の塔に着いた。')
        hit=c.extract(c.packet(spec,0),[entry])[0]
        claim=c.approve(hit,entity=owner['entity'],confirmed=True)
        c.save('bind',dict(claim={'id':claim['id'],'revision':claim['revision']},
            target=target,mode='mapping',confirmed=True,include_example=True))
        return {'a':w['book'],'b':next(k['book'] for k in works if k!=w),'series':c.sid}
    finally:
        c.s.db.close()


def verify(folder):
    """Inspect the saved receipts and EPUB, without dispatching another request."""
    from xml.etree import ElementTree as ET
    from zipfile import ZipFile
    import hierarchy_context
    import reference_delivery
    from store import Store
    state=json.loads((folder/'trace.json').read_bytes())
    calls=state['calls']
    assert (state['before'],state['after'],len(calls))==(10,15,19)
    store=Store(folder)
    try:
        db=store.db
        def rows(sql,*args):
            return [tuple(row) for row in db.execute(sql,args)]
        a,b=state['a'],state['b']
        assert rows('SELECT state,count(*) FROM request_dispatches GROUP BY state')==[('receipted',19)]
        assert rows('SELECT count(*),count(selected) FROM units WHERE book=?',a)==[(7,7)]
        assert rows('SELECT count(*),count(selected) FROM units WHERE book=?',b)==[(4,1)]
        assert rows('SELECT DISTINCT active FROM current_series_bindings WHERE book=?',a)==[(0,)]
        configs=rows('SELECT config FROM book_pipelines')
        assert len(configs)==2
        for row, in configs:
            profiles=json.loads(row)
            assert all(not reference_delivery.is_remote(profiles[k]) for k in ('translation','understanding','audit'))
        # A local-only volume note may reach the loopback fixture. Build the
        # other destination's authorization layer offline, with no transport.
        for stage in ('translate','understand','audit','recheck'):
            snap={}
            hierarchy_context.attach(store,a,snap,stage,dict(backend='codex'),targets=[2])
            assert not snap.get('_volume_grant') and not snap.get('book_guidance')
        lower=store.unit(rows('SELECT id FROM units WHERE book=? AND chapter=2 ORDER BY ordinal DESC',a)[0][0])
        assert not reference_delivery.rules(store,lower,'ja',True,[])
        logs=[json.loads((folder/f'outgoing-{i+1}.json').read_bytes())['messages'][-1]['content']
              for i in range(len(calls))]
        assert all('夏の花' not in s and '夜の庭' not in s for s in logs[:15])
        assert all('遠い島' not in s for s in logs[:10])
        assert all('月島光' in logs[i] and '星砂' in logs[i] for i in (6,7))
        assert all('巡航用慢行' in s and '月島光' not in s and '星砂' not in s for s in logs[10:15])
        assert all('月島ひかり' not in s and '風が門' not in s and '夜の庭' not in s for s in logs[15:])
        manifest=json.loads(rows('SELECT manifest FROM editions WHERE id=?',state['edition'])[0][0])
        assert len(manifest['revisions'])==5 and manifest['quality']['chapters'][0]['human_verified']==1
        with ZipFile(folder/'editions'/(state['edition']+'.epub')) as z:
            pages=[name for name in z.namelist() if name.endswith('.xhtml')]
            assert len(pages)==3
            nav=ET.fromstring(z.read('EPUB/nav.xhtml'))
            items=nav.findall('.//{*}a')
            assert [a.text for a in items]==['第一章 海港清晨','第二章 白色燈塔']
            bodies=[]
            for link in items:
                name,anchor=link.get('href').split('#')
                tree=ET.fromstring(z.read('EPUB/'+name))
                assert tree.find(f".//*[@id='{anchor}']") is not None
                bodies.append(tree)
            assert bodies[0].find('.//{*}a').get('href')==items[1].get('href')
            assert bodies[1].find('.//{*}img') is None
            pic=bodies[0].find('.//{*}img')
            assert pic.get('alt')=='港口' and 'EPUB/'+pic.get('src') in z.namelist()
            assert not any('遠い島' in z.read(p).decode() or '遠方的島嶼' in z.read(p).decode() for p in pages)
        return dict(receipted=len(calls),remote_calls=0,offline_denied_stages=4,spine=2,toc=2,links=1,images=1)
    finally:
        store.db.close()


if __name__=='__main__':
    import os
    folder=Path(os.environ['EPUB_DATA_DIR']).resolve()
    if not (folder/'synthetic-e03b').is_file() or (folder/'synthetic-e03b').read_text()!='isolated':
        raise RuntimeError('Only run in a disposable E03b library')
    if sys.argv[1]=='prepare':
        inputs=folder/'input'
        inputs.mkdir()
        (inputs/'霧笛航路.epub').write_bytes(sample())
        (inputs/'外傳.txt').write_text('第一章 夏の丘\n鳴き声が聞こえた。夏の花が咲いた。\n第二章 夜の庭\n風が門を揺らした。\n',encoding='utf8')
    elif sys.argv[1]=='reference':
        print(json.dumps(seed_reference(folder)))
    elif sys.argv[1]=='verify':
        print(json.dumps(verify(folder)))
