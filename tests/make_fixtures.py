from test_core import make_epub,ROOT
for lang,name in [('ja','sample-ja.epub'),('zh-Hans','sample-zh.epub')]:
 (ROOT/'fixtures'/name).write_bytes(make_epub(lang))
print('Synthetic EPUB samples created')
