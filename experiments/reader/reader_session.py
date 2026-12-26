"""隔離試讀器的行協定。只有 prepare 讀取指定的已關閉書庫副本。"""
from contextlib import closing
from pathlib import Path
import argparse
import json
import os
import re
import sqlite3
import sys
import tempfile
import uuid

HERE = Path(__file__).resolve().parent
ROOT = HERE.parents[1]
CORE = ROOT / 'demo/core' if (ROOT / 'demo/core').is_dir() else ROOT / 'core'
sys.path[:0] = [str(HERE), str(CORE)]
import chapter_labels
from reader_document import load_chapter
from reader_history import HistoryConflict, ReaderHistory
from reader_impact import read_evidence
from reader_lookup import lookup
from reader_output import search, workspace
import reader_publication
import reader_term_undo
from reader_revisions import edit_document
from reader_tools import TrialTools
from reader_term_identity import import_identities


def _write(path, data):
    """暫檔在同一磁碟，關閉後才發布。"""
    temp = path.with_name('.' + uuid.uuid4().hex + '.tmp')
    try:
        with temp.open('xb') as stream:
            stream.write(data)
            stream.flush()
            os.fsync(stream.fileno())
        os.replace(temp, path)
    finally:
        temp.unlink(missing_ok=True)


def prepare(path, source=None, book=None, chapters=None):
    path = Path(path).resolve()
    if path.exists():
        raise ValueError('請使用尚未存在的試讀資料夾，既有副本不會被覆寫。')
    path.parent.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(dir=path.parent) as temp:
        work = Path(temp) / 'work'
        work.mkdir()
        if source is None:
            from reader_sample import make_source, TITLE, TITLES
            source = Path(temp) / 'sample'
            book = make_source(source)
            title, toc = TITLE, dict(enumerate(TITLES))
        else:
            from reader_document_sqlite import _closed
            db = (Path(source) / 'library.sqlite').resolve(strict=True)
            _closed(db)
            with closing(sqlite3.connect(db.as_uri() + '?mode=ro&immutable=1', uri=True)) as conn:
                row = conn.execute('SELECT title,chapters FROM books WHERE id=?', (book,)).fetchone()
                if not row:
                    raise ValueError('找不到指定書籍。')
                title = row[0]
                toc = {c['id']: (c.get('title') or '').strip() or '未題名' for c in json.loads(row[1])}
                if chapters:
                    toc = {i: toc[i] for i in dict.fromkeys(chapters)}
        if not toc:
            raise ValueError('找不到章節。')
        with closing(ReaderHistory(work / 'reader.sqlite')) as h:
            for index in toc:
                doc = load_chapter(source, book, index)
                # The store's sequence number is only an address. Use a translated
                # subtitle only when the first source line proves it is this heading.
                first = doc.originals[0] if doc.originals else None
                if (first and first.text.strip() == toc[index] and first.status == 'selected'
                        and first.raw_target and '[[' not in first.raw_target
                        and chapter_labels.split(toc[index])):
                    toc[index] = chapter_labels.translated(toc[index], first.raw_target)
                h.init(doc, read_evidence(source, doc))
                import_identities(h, source, doc)
        info = dict(format='reader-r04', book=book, title=title,
                    chapters=[dict(index=i, title=t) for i, t in toc.items()])
        # An excerpt must not silently copy other chapters into the trial workspace.
        # An old or partial table of contents cannot establish whole-book coverage.
        info['completeSource'] = not chapters
        if not chapters:
            info['publicationSource'] = reader_publication.freeze_source(source, book, work)
        _write(work / 'book.json', json.dumps(info, ensure_ascii=False).encode())
        work.rename(path)


def _ranges(doc):
    return [dict(start=doc.to_utf16(p.start), end=doc.to_utf16(p.end),
                 whole=p.whole, kind=p.kind) for p in doc.protected]


def _edited(doc, edits):
    for index, e in enumerate(edits):
        a, b = sorted(map(doc.to_codepoint, (e['start'], e['end'])))
        if doc.text[a:b] != e['old']:
            raise HistoryConflict('暫存選文與原版本不一致，無法還原。')
        doc = edit_document(doc, e, f'draft.{index}').after
    return doc.text


class Session:
    def __init__(self, path):
        self.path = Path(path).resolve()
        if not self.path.exists():
            prepare(self.path)
        self.info = json.loads((self.path / 'book.json').read_bytes())
        self.db = self.path / 'reader.sqlite'
        if self.info.get('format') not in ('reader-r04', 'reader-r06-handoff') or not self.db.is_file():
            raise ValueError('請使用這一版建立的試讀副本。舊版存檔不會自動轉換。')
        self.book = self.info['book']
        self.toc = {c['index']: c['title'] for c in self.info['chapters']}
        # Older single-chapter trial copies used the source position in an
        # automatically generated book caption. Leave the saved metadata intact.
        if (self.info['format'] == 'reader-r04' and self.info.get('completeSource') is False
                and len(self.toc) == 1 and chapter_labels.split(next(iter(self.toc.values())))):
            caption = re.sub(r'　試讀第 [0-9]+ 章\Z', '', self.info['title'])
            if caption:
                self.info['title'] = caption
        import reader_handoff
        self.owner = reader_handoff.claim(self.path, self.info)
        try:
            if self.info['format'] == 'reader-r06-handoff' and self.owner is None:
                raise ValueError('無法核對交接狀態，未開啟工作稿。')
            self.h = ReaderHistory(self.db)
        except BaseException:
            if self.owner is not None:
                self.owner.close()
            raise

    def close(self):
        try:
            self.h.close()
        finally:
            if self.owner is not None:
                self.owner.close()
                self.owner = None

    def _page(self, i):
        doc, state, marks, pending = self.h.page(self.book, i)
        return dict(**state, chapter=i, text=doc.text, protections=_ranges(doc),
                    marks=marks, pending=pending)

    def _start(self):
        last = self.path / 'last.json'
        view = json.loads(last.read_bytes()) if last.is_file() else {}
        i = view.get('chapter', next(iter(self.toc)))
        # 換章前若程式中斷，優先回到仍有暫存的章節。
        for c in self.toc:
            if self.h.recover(self.book, c):
                i = c
                break
        return dict(**self.info, page=self._page(i), vertical=view.get('vertical', False),
                    size=view.get('size', 22))

    def _view(self, i, expected):
        if self.h.state(self.book, i)['version'] != expected:
            raise HistoryConflict('現稿版本已改變，請重新讀取。')
        if self.h.recover(self.book, i):
            raise HistoryConflict('還有尚未確認的暫存，請先處理。')

    def request(self, op, **r):
        if self.owner is not None:
            self.owner.check()
        h = self.h
        if op == 'start':
            return self._start()
        i = r['chapter']
        if type(i) is not int or i not in self.toc:
            raise ValueError('章節無效。')
        key = self.book, i
        if op == 'page':
            return self._page(i)
        if op in ('stage', 'commit'):
            body = r['change']
            if op == 'stage':
                h.stage(*key, **body)
                return None
            return h.commit(*key, **body)
        if op in ('receipt', 'discard', 'draft'):
            cmd = r['command']
            saved = h.get_receipt(cmd)
            if saved and (saved['book'], saved['chapter']) != key:
                raise HistoryConflict('回執所屬章節不符。')
            if op == 'receipt':
                return saved
            pending = next((p for p in h.recover(*key) if p['command'] == cmd), None)
            if saved or not pending:
                raise HistoryConflict('暫存狀態已改變，請重新開啟。')
            if op == 'draft':
                return _edited(h.read(*key, pending['expected']), pending['edits'])
            if r['change']['command'] != cmd:
                raise HistoryConflict('暫存操作編號不符。')
            h.discard_seen(*key, **r['change'])
            return self._page(i)
        expected = r['expected']
        workflow = TrialTools(h, *key)
        if op == 'modelReply':
            # 回覆屬於原請求，允許晚到；採用仍必須核對當前版本和暫存。
            return workflow.receive_model(r['id'])
        if op == 'adopt':
            return workflow.adopt(r['id'], expected, r['command'], confirmed=r.get('confirmed', False))
        if op == 'coverage':
            return workflow.resolve_gap(expected, r['command'], r['id'], r['status'],
                                        reason=r['reason'], start=r.get('start'), end=r.get('end'))
        self._view(i, expected)
        if op in ('bookPreview', 'bookExport', 'chapterFinalize'):
            import reader_release
            return reader_release.request(self, op, i, expected, r)
        if op == 'modelPreview':
            return workflow.model_preview(expected, r['start'], r['end'])
        if op == 'modelRequest':
            return workflow.model_request(expected, r['start'], r['end'], r['id'])
        if op == 'termPreview':
            return workflow.term_preview(expected, r['start'], r['end'], r.get('scope', 'here'))
        if op == 'termOffer':
            return workflow.term_offer(expected, r['start'], r['end'], r.get('scope', 'here'),
                                       r['replacement'], r['selected'], r['id'])
        if op == 'withdrawPreview':
            return reader_term_undo.preview(workflow, expected, r['batch'])
        if op == 'withdrawTerms':
            return reader_term_undo.commit(workflow, expected, r['batch'], r['token'],
                                           r['command'], r.get('confirmed', False))
        if op == 'resume':
            return workflow.resume(expected)
        if op == 'revision':
            return workflow.revision(expected, r['edit'], r['id'])
        if op == 'choose':
            return workflow.workspace(expected,r['revision'],r['id'])
        if op == 'offers':
            return workflow.candidates(expected)
        if op == 'dismiss':
            return workflow.dismiss(r['id'], expected)
        if op == 'inspect':
            return workflow.inspect(r['id'])
        if op == 'position':
            h.save_position(*key, expected, r['position'])
            _write(self.path / 'last.json', json.dumps(dict(chapter=i,
                   vertical=bool(r['vertical']), size=max(12, min(42, int(r['size']))))).encode())
            return None
        if op == 'bookmark':
            h.bookmark(*key, expected, r['name'], r['offset'])
            return h.bookmarks(*key)
        if op == 'history':
            return h.history(*key)
        if op == 'version':
            return h.read(*key, r['target']).text
        doc = h.read(*key, expected)
        if op == 'lookup':
            return lookup(doc, r['start'], r['end'], r.get('context', 0))
        if op == 'alternatives':
            by_unit = {o.unit: o for o in doc.originals}
            return [dict(id=x.id, author=x.author, source=by_unit[x.unit].text)
                    for x in doc.history if x.unit in by_unit and x.id != by_unit[x.unit].revision]
        if op == 'workspace':
            return workspace(doc)
        if op == 'search':
            return search(doc, r['query'])
        if op in ('publicationPreview', 'publicationExport', 'preview'):
            if any(m.kind in ('插圖', '連結', '註腳') for m in doc.protected) and not self.info.get('publicationSource'):
                raise ValueError('這份副本沒有完整的原書資源，無法確認圖文和連結。請以完整的隔離副本重新建立試讀本。')
            resources = ((self.path / 'publication.epub', self.info['publicationSource'])
                         if self.info.get('publicationSource') else None)
            title = self.info['title'] + '・' + self.toc[i]
            if op == 'publicationPreview':
                return reader_publication.preview(h, *key, expected, title, r['bilingual'], resources)
            if op == 'preview':
                # Older single-language readers must pass through the same version and asset checks.
                plan = reader_publication.preview(h, *key, expected, title, False, resources)
                return reader_publication.export(h, *key, expected, title, self.path / 'editions',
                                                 plan['token'], False, resources)
            return reader_publication.export(h, *key, expected, title, self.path / 'editions',
                                             r['token'], r['bilingual'], resources)
        raise ValueError('不支援的閱讀操作。')


def serve(path):
    session = None
    try:
        for line in sys.stdin.buffer:
            try:
                msg = json.loads(line)
                if session is None:
                    if msg.get('op') != 'start' and not (path / 'book.json').is_file():
                        raise ValueError('找不到原先的試讀副本，未建立新工作稿。')
                    session = Session(path)
                if msg.get('op') != 'start' and msg.pop('owner', None) != session.book:
                    raise HistoryConflict('試讀本已變更，未對其他書籍執行操作。')
                result = dict(ok=True, data=session.request(**msg))
            except (ValueError, KeyError, OSError, sqlite3.Error) as e:
                result = dict(ok=False, error=str(e), conflict=isinstance(e, HistoryConflict))
            except Exception:
                result = dict(ok=False, error='無法確認閱讀器狀態，請保留輸入並查詢存檔。')
            sys.stdout.buffer.write(json.dumps(result, ensure_ascii=False, allow_nan=False).encode() + b'\n')
            sys.stdout.buffer.flush()
    finally:
        if session:
            session.close()


if __name__ == '__main__':
    cli = argparse.ArgumentParser(description=__doc__)
    cli.add_argument('project', type=Path)
    cli.add_argument('--copy', type=Path)
    cli.add_argument('--book')
    cli.add_argument('--chapters', type=int, nargs='+')
    args = cli.parse_args()
    if args.copy and args.book:
        prepare(args.project, args.copy, args.book, args.chapters)
    elif args.copy or args.book or args.chapters:
        cli.error('指定隔離副本時請同時提供 --copy 及 --book。')
    else:
        serve(args.project)
