import json,io,zipfile,html
from test_core import make_epub,ROOT
data=json.loads((ROOT/'fixtures/fantasy-text.json').read_text(encoding='utf8'))
for language,name in [('ja','fantasy-ja.epub'),('zh-Hans','fantasy-zh.epub')]:
    source=make_epub(language);output=io.BytesIO()
    with zipfile.ZipFile(io.BytesIO(source)) as z,zipfile.ZipFile(output,'w') as w:
        for item in z.infolist():
            raw=z.read(item.filename)
            if item.filename.endswith('content.opf'):raw=raw.decode().replace('星燈圖書館',data['title']).encode()
            if item.filename.endswith('chapter.xhtml'):
                raw=('<html xmlns="http://www.w3.org/1999/xhtml"><head><title>'+data['chapter']+'</title></head><body>'+''.join('<p id="p'+str(i)+'">'+html.escape(text)+'</p>' for i,text in enumerate(data[language]))+'</body></html>').encode()
            w.writestr(item,raw)
    (ROOT/'fixtures'/name).write_bytes(output.getvalue())
print('Created original fantasy fixtures; no catalog entries included.')
