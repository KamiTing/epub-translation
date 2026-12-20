"""Create a disposable WPF preview library using the offline Python core."""
import argparse
from io import BytesIO
from pathlib import Path
import sys
import time
from zipfile import ZipFile


SERIES = "星渡郵便局"
# A missing translation leaves that paragraph untouched. The last two books
# are independent projects, the last one also has a finished reading edition.
BOOKS = {
    "月光信差": [
        ("月のない夜に限って、郵便局の灯がともる。", "只有在無月的夜裡，郵局才會亮燈。"),
        ("窓口には、銀色の羽を持つ猫が座っていた。", "一隻長著銀色翅膀的貓坐在窗口。"),
        ("「今夜の配達は君に頼むよ」", "「今晚就拜託你送信了。」"),
        ("差し出された封筒には、明日の日付があった。", None),
    ],
    "白塔的回信": [
        ("海の果てに、一本の白い塔が立っている。", "海的盡頭矗立著一座白塔。"),
        ("最上階の窓から紙飛行機が舞い降りた。", None),
        ("翼を広げると、懐かしい筆跡が見えた。", None),
    ],
    "狐火茶屋": [
        ("峠で道に迷うと、青い火が迎えに来る。", "在山口迷了路，便會有一團青火前來迎接。"),
        ("暖簾の奥から、煎った茶葉の香りがした。", "門簾後飄來烘茶的香氣。"),
        ("「代金は、忘れたい思い出を一つ」", None),
        ("旅人は湯飲みを両手で包んだ。", None),
    ],
    "雪國的鐘匠": [
        ("初雪の朝、町中の時計が止まった。", "初雪那天清晨，全鎮的鐘都停了。"),
        ("時計職人は広場に小さな椅子を出した。", "鐘匠搬了張小椅子到廣場上。"),
        ("「雪の音を聞くには、これくらい静かでないとね」", "「得這麼安靜，才聽得見雪落的聲音啊。」"),
        ("やがて町は、ゆっくりと時を刻み始めた。", "過了一會兒，小鎮的時鐘又緩緩走了起來。"),
    ],
}


def make_epub(title, lines, *, language="ja"):
    """A single spine document per story, with a separate EPUB 3 navigation file."""
    output = BytesIO()
    with ZipFile(output, "w") as archive:
        archive.writestr("mimetype", "application/epub+zip")
        archive.writestr("META-INF/container.xml", """<container version="1.0"
            xmlns="urn:oasis:names:tc:opendocument:xmlns:container"><rootfiles>
            <rootfile full-path="book.opf" media-type="application/oebps-package+xml"/>
            </rootfiles></container>""")
        archive.writestr("book.opf", f"""<package version="3.0" unique-identifier="id"
            xmlns="http://www.idpf.org/2007/opf" xmlns:dc="http://purl.org/dc/elements/1.1/">
            <metadata><dc:identifier id="id">sample-{title}</dc:identifier>
            <dc:title>{title}</dc:title><dc:language>{language}</dc:language>
            <meta property="dcterms:modified">2026-01-01T00:00:00Z</meta></metadata>
            <manifest><item id="body" href="story.xhtml" media-type="application/xhtml+xml"/>
            <item id="toc" href="nav.xhtml" media-type="application/xhtml+xml" properties="nav"/>
            </manifest><spine><itemref idref="body"/></spine></package>""")
        head = (f'<html xmlns="http://www.w3.org/1999/xhtml" xmlns:epub="http://www.idpf.org/2007/ops">'
                f'<head><title>{title}</title></head><body>')
        archive.writestr("nav.xhtml", head + '<nav epub:type="toc"><ol><li>'
                         f'<a href="story.xhtml">{title}</a></li></ol></nav></body></html>')
        archive.writestr("story.xhtml", head + "".join(f"<p>{s}</p>" for s, _ in lines) + "</body></html>")
    return output.getvalue()


def populate(store):
    import editions
    import manual_review
    import review_state
    from store import uid

    series = uid()
    with store.db:
        store.db.execute("INSERT INTO series VALUES(?,?,?)", (series, SERIES, time.time()))
    for order, (title, lines) in enumerate(BOOKS.items(), 1):
        book = store.import_book(make_epub(title, lines), "ja", "source")
        if order <= 2:
            with store.db:
                store.db.execute("INSERT INTO series_books VALUES(?,?,?,'main',?)",
                                 (series, book, order, time.time()))
        units = store.units(book)["items"]
        for unit, (source, translation) in zip(units, lines, strict=True):
            if unit["source_text"] != source:
                raise ValueError("Unexpected sample segmentation")
            if translation:
                store.edit(unit["id"], translation, unit["version"])
        if title in ("月光信差", "狐火茶屋"):
            key = units[1]["id"]
            basis = review_state.projection(store, book)["_unit_basis"][key]
            manual_review.save(store, key, {"action": "hold", "basis": basis})
        if title == "雪國的鐘匠":
            for unit in units:
                key = unit["id"]
                basis = review_state.projection(store, book)["_unit_basis"][key]
                review_state.verify_unit(store, key, {"basis": basis})
            # The translations above are authored fixtures. No model verifies them.
            preview = editions.preview(store, book)
            editions.create(store, book, {"request_key": "sample-reading-edition", "draft": False,
                                          "preview_revision": preview["revision"], "acknowledge_saved": True})


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--core", type=Path, required=True, help="Directory containing core/server.py")
    parser.add_argument("--destination", type=Path, required=True, help="New or empty EPUB_DATA_DIR")
    parser.add_argument("--empty", action="store_true", help="Create an isolated library without fixtures")
    args = parser.parse_args()
    core = args.core.resolve() / "core"
    if not (core / "server.py").is_file():
        parser.error("--core must contain core/server.py")
    sys.path.insert(0, str(core))
    import library_lock
    from store import Store

    destination = args.destination.resolve()
    destination.mkdir(parents=True, exist_ok=True)
    if any(destination.iterdir()):
        parser.error("Use a new or empty destination")
    with library_lock.acquire(destination):
        if any(p.name != ".library.lock" for p in destination.iterdir()):
            parser.error("Destination changed while acquiring the library lock")
        store = Store(destination)
        try:
            if not args.empty:
                populate(store)
        finally:
            store.db.close()
        (destination / ".wpf-preview").write_text("wpf-preview-v1", encoding="ascii")


if __name__ == "__main__":
    main()
