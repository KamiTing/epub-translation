import io,zipfile
from test_core import make_epub

LEAD='春人は星霧の都を出発した。賢者レイは春人の師だった。'
REVEAL='「夜の支配者」は魔獣ではなく、人間の賢者レイの異名だった。'
FILLER='道端の図書館で地図を借りた。春人は普通の剣と薬草を袋に入れ、月影の森へ歩いた。'
FRAGMENT='春人は星詠みの欠片を拾った。'
KEY='星詠みの欠片は王都の封印を解く唯一の鍵だった。'
PASSWORD='章末の合言葉は銀の夜明けだった。'


def fixture_translation(source):
    # Preserve repetitions, embedded markers and unrelated fixtures used by other tests.
    for jp,tw in (
        (LEAD,'春人從星霧之都出發了。賢者雷是春人的師父。'),
        (REVEAL,'「暗夜支配者」並非魔獸，而是人類賢者雷的別名。'),
        (FILLER,'春人在路邊的圖書館借了地圖，把普通的劍和藥草收進袋子裡，朝月影森林走去。'),
        (FRAGMENT,'春人撿到了一塊詠星碎片。'),
        (KEY,'詠星碎片是解開王都封印的唯一鑰匙。'),
        (PASSWORD,'本章最後的暗號是銀色黎明。'),
        ('出発','出發'),
    ):
        source=source.replace(jp,tw)
    return source


def fixture(long=True):
    original=zipfile.ZipFile(io.BytesIO(make_epub('ja')));out=io.BytesIO()
    chapters=[('出発',[LEAD]+[FILLER*8 for _ in range(25 if long else 1)]+[FRAGMENT]),
              ('真相',[REVEAL,KEY]+[FILLER for _ in range(8 if long else 1)]+[PASSWORD])]
    with zipfile.ZipFile(out,'w') as z:
        for item in original.infolist():
            data=original.read(item.filename)
            if item.filename=='OEBPS/content.opf':
                data=data.decode().replace('</manifest>','<item id="chapter2" href="chapter2.xhtml" media-type="application/xhtml+xml"/></manifest>').replace('</spine>','<itemref idref="chapter2"/></spine>').encode()
            if item.filename=='OEBPS/chapter.xhtml':continue
            z.writestr(item,data)
        for i,(title,paragraphs) in enumerate(chapters):
            z.writestr('OEBPS/chapter'+('2' if i else '')+'.xhtml','<html xmlns="http://www.w3.org/1999/xhtml"><head><title>'+title+'</title></head><body><h1>'+title+'</h1>'+''.join('<p>'+p+'</p>' for p in paragraphs)+'</body></html>')
    return out.getvalue()

def response(snapshot):
    units=[u for c in snapshot['source_chapters'] for u in c['units']]
    source=next(u for u in units if '春人は星霧の都' in u['source_text'])
    return {'overview':'春人離開星霧之都，逐步得知師父的別名與碎片用途。','chapters':[{'chapter':c['chapter'],'summary':'春人啟程。' if i==0 else '師父的別名與封印之鑰揭曉。'} for i,c in enumerate(snapshot['source_chapters'])],'relationships':[{'description':'雷是春人的師父。','unit_id':source['unit_id'],'evidence':'賢者レイは春人の師だった。'}],'uncertainties':'碎片的來歷仍未明示。','terms':[{'unit_id':source['unit_id'],'source':'春人','target':'春人','category':'人物','aliases':[],'evidence':'春人は星霧の都を出発した。','reason':'推動旅程的主要人物。','importance':'核心人物'}]}

if __name__=='__main__':
    from pathlib import Path
    p=Path(__file__).parent/'artifacts/understanding.epub';p.parent.mkdir(exist_ok=True);p.write_bytes(fixture())
    print(str(p))
