"""自寫的雙章試讀本。經既有 EPUB 匯入與選稿流程建立一次性的來源副本。"""
from io import BytesIO
from xml.sax.saxutils import escape
from zipfile import ZipFile


TITLE = '霧港來信'
TITLES = ['霧裡的燈', '回信']
PAGES = [
    """港に着いたとき、もう日は暮れていた。|抵達港口時，天色已經暗了。
古い時計が六時を打った。|老鐘敲了六下。
老人はランタンを掲げた。|老人舉起提燈。
霧の向こうにも、灯が一つともった。|霧的另一頭，也亮起了一盞燈。
「あれは誰の船ですか」|「那是誰的船？」
「船じゃない。あそこには道があるんだよ」|「那可不是船。那裡有一條路。」
地図を広げても、海しかなかった。|我攤開地圖，上頭只有一片海。
白い封筒をポケットから出した。|我從口袋掏出一只白信封。
切手の代わりに、青い貝がついていた。|信封上沒貼郵票，倒是黏了一枚藍色的貝殼。
老人はそれを見ると、笑った。|老人一看就笑了。
「やっと来たか」|「總算來了啊。」
「手紙が、ですか」|「您是說這封信？」
「いいや、君がさ」|「不，我說的是你。」
鐘が一度鳴った。|鐘響了一聲。
風がやんだ。|風停了。
波の音まで消えてしまった。|就連浪聲也消失了。
桟橋の先に、石の階段が現れた。|棧橋盡頭浮現一段石階。
一段、また一段。|一階，又一階。
足を下ろすたびに、水が左右に分かれた。|我每踏下一步，海水就朝兩旁分開。
「足もとを見て」|「看著腳下。」
石には、いくつもの名前が刻んであった。|石頭上刻著許多名字。
その中に母の名前もあった。|其中也有母親的名字。
私は思わず立ち止まった。|我不由得停下腳步。
記憶の中の母は、いつも窓辺で何かを書いていた。|記憶裡的母親，總在窗邊寫著什麼。
「あれも、手紙だったのかな」|「那些也是信嗎？」
老人は答えなかった。|老人沒有回答。
やがて小さな家が見えてきた。|不久，一棟小屋出現在眼前。
窓の下には赤いポストがあった。|窗下立著一個紅色郵筒。
ここが終点らしい。|看來這裡就是終點了。
封筒を裏返した。|我把信封翻到背面。
見覚えのある丸い字。|那是我熟悉的圓潤字跡。
宛名は、私だった。|收件人是我。
「開けてもいいんですか」|「我可以拆開嗎？」
「そのために来たんだろう」|「你不就是為了這個才來的嗎？」
便箋は一枚きりだった。|裡面只有一張信紙。
何も書いていない。|紙上一片空白。
そっと灯にかざした。|我輕輕把信紙湊近燈火。
文字が浮かんできた。|紙上慢慢浮現幾行字。
鐘が一度鳴った。|鐘響了一聲。
「雨がやんだら、|「等雨停了，
青い扉を開けてね」|就把藍色的門打開吧。」
振り向くと、そこに扉があった。|我回頭一看，身後果然有扇門。
風がやんだ。|風停了。
私は取っ手に手をかけた。|我握住門把。
かすかに、紙とインクの匂いがした。|一股淡淡的紙墨香飄了出來。""",
    """扉の向こうは、懐かしい書斎だった。|門後是那間令人懷念的書房。
窓は開いていた。|窗戶敞開著。
机の上には新しい便箋が一枚。|桌上擺著一張嶄新的信紙。
「返事は、ここで書けるよ」|「在這裡就能寫回信了。」
私は椅子に腰を下ろした。|我在椅子上坐下。
「お母さんへ」|「親愛的媽媽」
それだけ書くと、潮の香りがした。|才寫下這幾個字，空氣裡就有了海的味道。"""]


def make_source(folder):
    from store import Store, uid
    import native_reader
    import paragraph_joins
    import review_state

    pages = [[line.strip().split('|') for line in page.splitlines()] for page in PAGES]
    xhtml = 'application/xhtml+xml'
    stream = BytesIO()
    with ZipFile(stream, 'w') as z:
        z.writestr('mimetype', 'application/epub+zip')
        z.writestr('META-INF/container.xml', '<container version="1.0" xmlns="urn:oasis:names:tc:opendocument:xmlns:container"><rootfiles><rootfile full-path="book.opf" media-type="application/oebps-package+xml"/></rootfiles></container>')
        entries, spine = [], []
        for i, page in enumerate(pages):
            entries.append(f'<item id="c{i}" href="c{i}.xhtml" media-type="{xhtml}"/>')
            spine.append(f'<itemref idref="c{i}"/>')
            body = ''.join('<p>' + escape(ja) + '</p>' for ja, _ in page)
            z.writestr(f'c{i}.xhtml', f'<html xmlns="http://www.w3.org/1999/xhtml" xml:lang="ja"><head><title>{TITLES[i]}</title></head><body>{body}</body></html>')
        z.writestr('book.opf', '<package xmlns="http://www.idpf.org/2007/opf" version="3.0" unique-identifier="id"><metadata xmlns:dc="http://purl.org/dc/elements/1.1/">'
                   f'<dc:identifier id="id">urn:reader:letters</dc:identifier><dc:title>{TITLE}</dc:title><dc:language>ja</dc:language></metadata><manifest>{"".join(entries)}</manifest><spine>{"".join(spine)}</spine></package>')
    store = Store(folder)
    try:
        book = store.import_book(stream.getvalue(), 'ja', 'source')
        for i, page in enumerate(pages):
            units = store.units(book, i)['items']
            for u, (source, text) in zip(units, page, strict=True):
                if u['source_text'].strip() != source:
                    raise ValueError('試讀本來源段落位置不符')
                store.revision(u, text, '試讀本', select=True)
        page = native_reader.handle(store, 'books', book, dict(action='page', chapter=0))
        rows = [{key: p[key] for key in ('id', 'version', 'selected')} for p in page['items'][2:4]]
        paragraph_joins.change(store, book, dict(action='join', chapter=0,
            joins_revision=page['joins_revision'], paragraphs=rows, command_id=uid()))
        # 透過現行工作區寫入真正的人工定案與未選候選，供隔離版驗收。
        units = store.units(book, 0)['items']
        store.revision(units[10], '「終於來了啊。」', '試讀備選稿')
        unit = units[9]['id']
        review_state.verify_unit(store, unit, {
            'basis': review_state.projection(store, book)['_unit_basis'][unit],
            'note': '試讀本保留的定案句'})
        return book
    finally:
        store.db.close()
