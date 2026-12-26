"""R06 全書出版。先凍結書稿，再於同一交易核對章節、權限與核對回執。

一般試讀只能寫出試閱檔。正式登錄僅在已交接的獨立書庫內發生，
不回寫舊選稿、不更新翻譯流程的定案，也不派送模型。
"""
from contextlib import closing
from dataclasses import asdict
from hashlib import sha256
from itertools import groupby
import json
import os
from pathlib import Path
import sqlite3
from tempfile import NamedTemporaryFile
import time

import chapter_labels
import editions
import publication_gate
import reader_impact
import review_state
from reader_document import OBJECT
from reader_document_sqlite import _Snapshot
from reader_history import HistoryConflict, _json
from reader_workflow import Workflow
import reader_whole_publication as whole
from store import Store
import translation_coverage as tc


class _Source(_Snapshot):
    """使用既有出版條件，但不呼叫 Store 初始化、遷移或恢復工作。"""
    unit = Store.unit
    units = Store.units
    books = Store.books
    revisions = Store.revisions
    visible_unit_id = Store.visible_unit_id


def _hash(value):
    return sha256(_json(value).encode('utf-8')).hexdigest()


def _setup(db):
    db.execute("""CREATE TABLE IF NOT EXISTS reader_approvals(
        book TEXT, chapter INTEGER, basis TEXT, version INTEGER, receipt TEXT UNIQUE, created REAL,
        PRIMARY KEY(book,chapter,basis))""")
    db.execute("""CREATE TABLE IF NOT EXISTS reader_editions(
        token TEXT PRIMARY KEY, book TEXT, filename TEXT UNIQUE, sha256 TEXT, manifest TEXT,
        payload BLOB NOT NULL, created REAL)""")


def _source(session):
    if session.owner is None:
        return None
    session.owner.check()
    path = session.owner.database
    with closing(sqlite3.connect(path.as_uri() + '?mode=ro&immutable=1', uri=True)) as db:
        db.row_factory = sqlite3.Row
        db.execute('PRAGMA query_only=ON')
        store = _Source(db, session.owner.source)
        base = editions.preview(store, session.book)
        if [c['id'] for c in base['chapters']] != list(session.toc):
            raise HistoryConflict('交接前後章目不符，請核對整書。')
        base['revisions'] = publication_gate.selected(store, session.book)
        base['findings'] = {}
        coverage = None
        for c in base['chapters']:
            issues = c.get('completeness') or {}
            if issues.get('first'):
                if coverage is None:
                    coverage = review_state.projection(store, session.book)['_coverage']
                check = coverage[issues['first']]
                kinds = [i['reason'] for i in check['findings']
                         if i.get('action') not in ('clear', 'allow', 'approve')]
                base['findings'][c['id']] = '、'.join(dict.fromkeys(kinds)) or '原選稿仍有待處理的判定'
        return base


def _signature(doc, state):
    # 純合段、拆段可沿用正文核對。調整原譯歸屬、缺口判斷或引用依賴就要重核。
    # 不採用可見段號或游標作為證據。
    chunks = (p for p in doc.pieces if p.kind == 'text')
    prose = [([asdict(r) for r in refs], ''.join(p.text for p in pieces))
             for refs, pieces in groupby(chunks, key=lambda p: p.sources)]
    return _hash([doc.book, doc.chapter, [asdict(o) for o in doc.originals], prose,
                  [(g['id'], g['status'], g.get('reason'), g['sources']) for g in state['gaps']],
                  [(v['id'], v['status']) for v in state['checks'] if v.get('externalUnits')]])


def _local_checks(doc, base, state):
    reasons = []
    if any(o.status != 'selected' for o in doc.originals):
        reasons.append('尚有缺稿或局部稿')
    if any(o.protection in ('工作區草稿', '待核對定案稿') for o in doc.originals):
        reasons.append('工作區尚有草稿或失效的定案')
    for gap in state['gaps']:
        coverage = gap.get('coverage')
        if gap['status'] == 'omitted' and gap.get('reason'):
            continue
        if gap['status'] != 'merged' or not coverage or not gap.get('reason'):
            reasons.append('刪除的文字仍待核對原文')
        elif not doc.sources_for(*coverage):
            reasons.append('合譯的對照範圍已失效')
    changed = reader_impact.changed_units(base, doc)
    if changed:
        # 未改的原段依舊沿用該版曾核准的例外。修改過的文字不能借用舊核准。
        original = {o.source.block: o for o in doc.originals}
        meaningful = set()
        represented = set()
        for piece in doc.pieces:
            if piece.kind != 'text':
                continue
            ids = {r.block for r in piece.sources if original[r.block].unit in changed}
            if not ids:
                continue
            represented.update(ids)
            if tc.WORDS.search(piece.text):
                meaningful.update(ids)
            if any(tc.kana(piece.text)):
                reasons.append('修訂處仍有未核准的日文')
        if any(tc.WORDS.search(original[key].text) for key in represented - meaningful):
            reasons.append('修訂處只剩標點或空白，請核對原文')
        if not doc.text.replace(OBJECT, '').strip():
            reasons.append('本章沒有可出版的譯文')
    return list(dict.fromkeys(reasons)), changed


def _original_issues(base):
    if base is None:
        return ['這份試讀本未交接書庫，只能匯出試閱。']
    reasons = []
    gate = base['publication']
    if base['running'] or base['drafts'] or base['copies']:
        reasons.append('交接前有進行中工作、未存草稿或尚未處理的副本。')
    if gate['dependent']:
        reasons.append('部分譯文仍待人物或關係判定。')
    if gate['source_issues'] or gate['link_issues'] or base['unresolved_links']:
        reasons.append('原書來源或連結還有缺口。')
    if gate['basis'].get('artwork'):
        reasons.append('原稿另有系列補圖。尚未核對補圖位置，請保留原工作稿。')
    if gate['state'] == 'blocked' and not reasons:
        reasons.append('原書仍有完整性檢查未通過，請先處理列出的章節。')
    return reasons


def _inspection(session, summary, base, formal, chapter):
    h, book = session.h, session.book
    original = {c['id']: c for c in base['chapters']} if base else {}
    global_reasons = _original_issues(base)
    rows = []
    for row in summary['chapters']:
        i, v = row['index'], row['version']
        doc = h._load(book, i, v)
        state = Workflow(h, book, i)._live_evidence(doc)
        reasons, changed = _local_checks(doc, h._load(book, i, 0), state)
        if base:
            source = original[i]
            if source['missing']:
                reasons.append('原書尚有未選稿的段落')
            if source['first_dependent']:
                reasons.append('仍有譯文等待關係判定')
            if source['completeness'].get('blocked'):
                reasons.append(base['findings'].get(i, '原書完整性檢查未通過'))
        basis = _signature(doc, state)
        found = h._db.execute("""SELECT receipt FROM reader_approvals
            WHERE book=? AND chapter=? AND basis=?""", (book, i, basis)).fetchone()
        checks = [c for c in state['checks'] if c['status'] == 'reuse']
        covered = {ref['block'] for c in checks if c['stage'] in ('human','machine')
                   for ref in c['sources']}
        inherited = bool(base and not reasons and not changed and not state['gaps']
                         and all(o.source.block in covered for o in doc.originals)
                         and not source['pending'] and not source['completeness'].get('unchecked'))
        receipt = found[0] if found else 'verified-source' if inherited else None
        finalized = bool(receipt and not reasons)
        blockers = list(reasons)
        if not finalized and not reasons:
            blockers.append('尚未確認本章譯文')
        rows.append(dict(row, sources=row['originals'], basis=basis, receipt=receipt,
                         finalized=finalized, canFinalize=not finalized and not reasons,
                         finalizeBlockers=reasons, blockers=blockers if formal else []))
    reasons = global_reasons if formal else []
    labels = chapter_labels.captions((r['index'], r['title']) for r in rows)
    def located(row, reason):
        return f"{labels[row['index']]} · {reason}"
    if formal:
        reasons.extend(located(row, reason) for row in rows for reason in row['blockers'])
    warnings = list(summary['warnings'])
    if not formal:
        warnings.extend(located(row, reason) for row in rows for reason in row['finalizeBlockers'])
    elif base and (base['publication']['text_pending'] or base['publication']['completeness']['unchecked']):
        warnings.append('本次核對只適用於出版，不會改寫原有審核、關係或翻譯定案。')
    # 定案前，確認只對剛才核對的章節有效。成品可從任一章查回。
    reviewing = chapter if formal and not all(c['finalized'] for c in rows) else None
    token = _hash(['reader-release-1', summary['token'], summary['sha256'], formal, reviewing,
                   base['revision'] if base else None, session.info.get('handoffId'),
                   [(c['basis'], c['receipt'], c['finalizeBlockers']) for c in rows]])
    return dict(token=token, formal=formal, bilingual=summary['bilingual'], title=summary['title'],
                chapters=rows, sources=summary['originals'], originals=summary['originals'],
                paragraphs=summary['paragraphs'], finalized=sum(c['finalized'] for c in rows),
                blockers=reasons, warnings=warnings, canExport=not reasons)


def _register(session, base, report, summary, data, filename):
    # 舊庫仍是舊選稿的證據。新稿以章別版次、原譯對應及核對回執另行綁定。
    if not base or not all(c['finalized'] for c in report['chapters']):
        raise HistoryConflict('尚未完成交接與逐章核對。')
    editions.verify_preview(base, dict(preview_revision=base['revision'], acknowledge_saved=True), False)
    manifest = dict(revisions=base['revisions'], source_sha256=base['publication']['basis']['source'],
                    missing=base['missing'], reader=summary, approval=report,
                    publication_audit=summary['publication'])
    publication_gate.freeze(manifest, base, data, False)
    publication_gate.finish(manifest, data, summary['sha256'])
    session.h._db.execute('INSERT INTO reader_editions VALUES(?,?,?,?,?,?,?)',
                          (report['token'], session.book, filename, summary['sha256'],
                           _json(manifest), data, time.time()))


def _materialize(folder, name, data):
    """只發布已寫完的檔案。已存在的同一成品可查回，永不覆蓋。"""
    from reader_backup import _plain
    if Path(name).name != name or not name.endswith('.epub'):
        raise ValueError('成品位置無效。')
    folder.mkdir(exist_ok=True)
    _plain(folder)
    path = folder / name
    if not path.exists():
        stream = NamedTemporaryFile(dir=folder, suffix='.tmp', delete=False)
        temp = Path(stream.name)
        try:
            with stream:
                stream.write(data)
                stream.flush()
                os.fsync(stream.fileno())
            if os.name == 'nt':
                os.rename(temp, path)  # Windows 同名即失敗，不覆寫。
            else:
                os.link(temp, path)
        finally:
            temp.unlink(missing_ok=True)
    _plain(path)
    if path.stat().st_size != len(data) or path.read_bytes() != data:
        raise HistoryConflict('現有檔案與本次成品不符，未覆蓋。')
    return str(path)


def request(session, op, chapter, expected, options):
    formal, bilingual = options['formal'], options['bilingual']
    if type(formal) is not bool or type(bilingual) is not bool or type(expected) is not int:
        raise ValueError('請確認匯出類型、單雙語和章節版次。')
    info, h = session.info, session.h
    if info.get('completeSource') is not True:
        raise ValueError('這是節選或舊試讀副本，無法核對整書範圍。仍可使用單章試閱。')
    if op == 'chapterFinalize' and (not formal or options.get('confirmed') is not True):
        raise ValueError('請先進入出版檢查，核對本章內容。')
    resources = ((session.path / 'publication.epub', info['publicationSource'])
                 if info.get('publicationSource') else None)
    base = _source(session)
    title = info['title'] if formal else info['title'] + '・試閱'
    summary, data = whole.render(h, session.book, info['chapters'], title, bilingual, resources)
    with h._transaction(True):
        _setup(h._db)
        h._live(session.book, chapter, expected)
        if session.owner is not None:
            session.owner.check()
        if json.loads((session.path / 'book.json').read_bytes()) != info:
            raise HistoryConflict('書目或章節已變動，請重新開啟。')
        whole.recheck(h, session.book, summary, resources)
        report = _inspection(session, summary, base, formal, chapter)
        if op == 'bookPreview':
            return report
        if options.get('token') != report['token']:
            raise HistoryConflict('預覽後現稿、核對狀態或單雙語選項已變動，請重新預覽。')
        if op == 'chapterFinalize':
            row = next(c for c in report['chapters'] if c['index'] == chapter)
            if not row['canFinalize']:
                raise HistoryConflict('、'.join(row['finalizeBlockers']) or '這個版本已核對。')
            receipt = _hash([report['token'], chapter, expected])
            h._db.execute('INSERT INTO reader_approvals VALUES(?,?,?,?,?,?)',
                          (session.book, chapter, row['basis'], expected, receipt, time.time()))
            return dict(ok=True, receipt=receipt)
        if op != 'bookExport' or not report['canExport']:
            raise ValueError(' '.join(report['blockers']) or '匯出條件不符。')
        mode = '雙語' if bilingual else '單語'
        label = '閱讀版' if formal else '試閱'
        filename = f'整書-{mode}{label}-{report["token"][:16]}.epub'
        if formal:
            # 先保存一份可重建的不可變成品。當機或磁碟已滿後，可重取相同位元組。
            saved = h._db.execute('SELECT filename,sha256,payload FROM reader_editions WHERE token=? AND book=?',
                                  (report['token'], session.book)).fetchone()
            if saved:
                if tuple(saved) != (filename, summary['sha256'], data):
                    raise HistoryConflict('已登錄的成品與本次內容不同。')
            else:
                _register(session, base, report, summary, data, filename)
    path = _materialize(session.path / 'editions', filename, data)
    return dict(path=path, sha256=summary['sha256'], formal=formal, token=report['token'])
