import sys,io,zipfile,json,time
from test_core import make_epub,Store
source=zipfile.ZipFile(io.BytesIO(make_epub('ja')));out=io.BytesIO()
with zipfile.ZipFile(out,'w',compression=zipfile.ZIP_DEFLATED) as z:
 for name in ('mimetype','META-INF/container.xml','OEBPS/style.css'):z.writestr(name,source.read(name))
 opf=source.read('OEBPS/content.opf').decode();start=opf.index('<manifest>');opf=opf[:start]+'<manifest>'+''.join(f'<item id="c{i}" href="c{i}.xhtml" media-type="application/xhtml+xml"/>' for i in range(500))+'<item id="nav" href="nav.xhtml" media-type="application/xhtml+xml" properties="nav"/></manifest><spine>'+''.join(f'<itemref idref="c{i}"/>' for i in range(500))+'</spine></package>'
 z.writestr('OEBPS/content.opf',opf)
 for i in range(500):z.writestr(f'OEBPS/c{i}.xhtml',f'<html xmlns="http://www.w3.org/1999/xhtml"><head><title>測試第{i+1}章</title></head><body><h1>測試第{i+1}章</h1>'+''.join(f'<p>第{i+1}章の段落{n+1}。星霧の森を歩く。</p>' for n in range(175 if i==499 else 3))+'</body></html>')
 z.writestr('OEBPS/nav.xhtml','<html xmlns="http://www.w3.org/1999/xhtml" xmlns:epub="http://www.idpf.org/2007/ops"><head><title>目錄</title></head><body><nav epub:type="toc"><ol>'+''.join(f'<li><a href="c{i}.xhtml">測試第{i+1}章</a></li>' for i in range(500))+'</ol></nav></body></html>')
s=Store(sys.argv[1]);start=time.perf_counter();bid=s.import_book(out.getvalue(),'ja','source');print(json.dumps({'book':bid,'import_seconds':time.perf_counter()-start}));s.db.close()
