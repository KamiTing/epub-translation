import io,zipfile
from test_core import make_epub

CHAPTERS=[('旅立ち',[
 'ミナは春人の妹だった。二人は星霧の都で暮らしていた。',
 '春人は普通の図書館で地図を借りた。',
 '春人は星詠みの欠片を革袋に入れた。',
 'その欠片だけが王都の封印を解く鍵だった。',
 '夜の支配者■■■■の正体は、まだ誰にも分からなかった。',
 'ミナは春人を見送った。彼は妹に手を振り、都を出発した。',
 '春人は月影の森へ向かった。']),('再会',[
 '「夜の支配者」は賢者レイの異名だった。レイは人間だった。',
 'レイは春人の師だった。',
 'レイは春人に、星詠みの欠片を守るように頼んだ。',
 '春人は普通の薬草を袋に入れた。',
 'ミナは兄の帰りを待っていた。',
 '春人はミナの待つ都へ帰った。',
 '二人は銀の夜明けを見た。'])]

def fixture():
 original=zipfile.ZipFile(io.BytesIO(make_epub('ja')));out=io.BytesIO()
 with zipfile.ZipFile(out,'w') as z:
  for item in original.infolist():
   data=original.read(item.filename)
   if item.filename=='OEBPS/content.opf':data=data.decode().replace('</manifest>','<item id="chapter2" href="chapter2.xhtml" media-type="application/xhtml+xml"/></manifest>').replace('</spine>','<itemref idref="chapter2"/></spine>').encode()
   if item.filename=='OEBPS/chapter.xhtml':continue
   z.writestr(item,data)
  for i,(title,paragraphs) in enumerate(CHAPTERS):z.writestr('OEBPS/chapter'+('2' if i else '')+'.xhtml','<html xmlns="http://www.w3.org/1999/xhtml"><head><title>'+title+'</title></head><body><h1>'+title+'</h1>'+''.join('<p>'+p+'</p>' for p in paragraphs)+'</body></html>')
 return out.getvalue()

if __name__=='__main__':
 from pathlib import Path
 p=Path(__file__).parent/'artifacts/review.epub';p.parent.mkdir(exist_ok=True);p.write_bytes(fixture());print(p)
