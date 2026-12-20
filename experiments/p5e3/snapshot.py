"""WPF-4 離線封存。先關閉隔離庫，使用 demo/.runtime/python/Scripts/python.exe -B。

--chapters 使用資料庫章序（0 起）。每次 --out 指向 local-validation/P5e-3 下
的新目錄。--before 指向同書同章前次 supervisor.json。--blind 只用於人工介入前。
監督者保管兩份統計，評讀者只看 blind.json 中獲選的匿名原譯文，勿同步或上傳。
"""
import argparse
from collections import Counter, defaultdict
from contextlib import ExitStack
from datetime import datetime, timezone
import json
from pathlib import Path
import secrets
import sqlite3
import stat
import sys
import threading

ROOT = Path(__file__).resolve().parents[2]
VALIDATION = ROOT / 'local-validation' / 'P5e-3'
sys.dont_write_bytecode = True
ENGINE = ROOT if (ROOT / 'core' / 'desktop_snapshot.py').is_file() else ROOT / 'demo'
sys.path.insert(0, str(ENGINE / 'core'))
import audit_history
import desktop_snapshot
import hierarchy
import dispatch_state
import library_lock
import manual_review
import name_policy
import receipt_scope
import review_state
import understanding
from store import Store


def local(path):
    p = Path(path).absolute()
    if p.drive != ROOT.drive or '..' in p.parts or 'data' in map(str.lower, p.parts):
        raise ValueError('只接受專案同磁碟的隔離路徑，禁止 data')
    for entry in [*reversed(p.parents), p]:
        if entry.is_symlink() or (entry.exists() and
                getattr(entry.lstat(), 'st_file_attributes', 0) & stat.FILE_ATTRIBUTE_REPARSE_POINT):
            raise ValueError('禁止轉接路徑')
    return p.resolve()


def open_copy(stack, path):
    folder = local(path)
    if folder.name == 'library.sqlite':
        folder = folder.parent
    marker = local(folder / '.wpf-preview')
    if not marker.is_file() or marker.stat().st_size > 64 or marker.read_text('utf-8-sig').strip() != 'wpf-preview-v1':
        raise ValueError('需指定有 WPF 預覽標記的隔離書庫')
    lock = local(folder / '.library.lock')
    if lock.exists() and not library_lock._try_lock(stack.enter_context(lock.open('rb')).fileno()):
        raise ValueError('請先關閉書庫與核心')
    db = local(folder / 'library.sqlite')
    if not db.is_file() or db.stat().st_nlink != 1:
        raise ValueError('需要獨立的 library.sqlite')
    for suffix in ('-wal', '-journal'):
        journal = local(str(db) + suffix)
        if journal.exists() and journal.stat().st_size:
            raise ValueError('隔離庫有未合併日誌，請先正常關閉，勿刪日誌')
    # Store.__init__ migrates and recovers interrupted jobs. Only bind read methods.
    s = Store.__new__(Store)
    s.path, s.lock = folder, threading.RLock()
    s.db = sqlite3.connect(db.as_uri() + '?mode=ro&immutable=1', uri=True)
    stack.callback(s.db.close)
    s.db.row_factory = sqlite3.Row
    s.db.execute('PRAGMA query_only=ON')
    s.db.execute('BEGIN')
    if s.db.execute('SELECT max(version) FROM library_migrations').fetchone()[0] != 9:
        raise ValueError('需要 WPF-4 書庫版本 9')
    return s


def chapter_rows(s, bid, chapter, view, blind):
    page = desktop_snapshot.snapshot(s, bid, dict(chapter=chapter))
    # Only calculate the eligible ceiling. This never establishes that anyone read the text.
    by_unit = defaultdict(list)
    for pid, block in hierarchy.blocks(s, bid, chapter)[2]:
        if block.kind == 'paragraph':
            by_unit[block.unit].append({
                'paragraph': pid, 'source': sum(c.isalnum() for c in block.text),
                'selected': sum(c.isalnum() for c in block.target) if block.target else None,
            })
    stats = next(c for c in view['chapters'] if c['id'] == chapter)
    notes = defaultdict(list)
    for item in view['issues']:
        if chapter in item.get('chapters', [item['chapter']]) and item['state'] in ('warning', 'open', 'stale'):
            for key in review_state.affected_units(item) or [None]:
                notes[key].append([item['kind'], item['state']])
    risk = {}
    for run, evidence in s.db.execute("""SELECT c.run,json_extract(c.recheck,'$.coverage.entries')
            FROM pipeline_chapters c JOIN book_pipelines b ON b.id=c.run
            WHERE b.book=? AND c.chapter=? AND c.recheck IS NOT NULL""",(bid,chapter)):
        for uid, entry in json.loads(evidence or '{}').items():
            if uid.startswith('unit:'):
                risk[run,uid[5:]] = entry.get('reasons',[])
    rows, targets = [], {}
    for card in page['units']:
        key = card['id']
        u = s.unit(key)
        coverage = view['_coverage'][key]
        selected = s.db.execute('SELECT text FROM revisions WHERE unit=? AND id=?',
                                (key, card['selected'])).fetchone()
        valid = bool(selected and selected[0].strip() and card['selected_hash'])
        if valid:
            targets[key] = audit_history.visible(understanding.plain(dict(u, source_text=selected[0])))
        hold = manual_review.decision(s, u)
        votes = {k: v['evidence'] for k, v in card['checks'].items() if v['evidence']}
        rejected = any(v['verdict'] == 'rejected' for v in votes.values())
        reasons = risk.get((votes.get('recheck',votes.get('audit',{})).get('run_id'),key))
        high = None if reasons is None else bool(set(reasons)-{'stratified','not_selected'})
        warning = bool(notes[key] or notes[None] or coverage['blocked'] or
                       any(v['verdict'] != 'approved' for v in votes.values()))
        adopted = s.db.execute("""SELECT a.run,r.text FROM review_adoptions a
            JOIN revisions r ON r.unit=a.unit AND r.id=a.original
            WHERE a.unit=? AND a.selected=? ORDER BY a.rowid DESC LIMIT 1""",
            (key, card['selected'])).fetchone()
        first = s.db.execute("""SELECT r.id,r.text FROM revisions r JOIN requests q ON r.request=q.id
            WHERE r.unit=? AND json_extract(q.snapshot,'$.task')='translate'
            AND json_extract(q.receipt,'$.candidate_id')=r.id ORDER BY r.created,r.rowid LIMIT 1""",
            (key,)).fetchone()
        flags = dict(valid=valid, unchanged=bool(valid and first and first[1] == selected[0]),
                     auto_changed=bool(valid and adopted and adopted[1] != selected[0]),
                     baseline_unknown=bool(valid and not first), high_risk=high is True,
                     risk_unknown=high is None,
                     rejected=rejected, warning=warning, no_warning=valid and not warning,
                     check_warning=any(v['verdict'] != 'approved' for v in votes.values()),
                     working_copy=bool(card['draft']), held=bool(hold),
                     protected=bool(coverage['protected'] or hold or card['draft']),
                     gap=not coverage['translation_complete'], pending=bool(coverage['blocked']))
        row = {k: card[k] for k in ('id','version','source_sha256','selected','selected_hash',
               'manual','locked','finalization','draft','draft_version','checked','candidate_basis')}
        row.update(flags, chapter=chapter, ordinal=u['ordinal'], body=by_unit[key], hold=hold and hold['action'],
                   first=first and first[0], adopted_run=adopted and adopted[0], votes=votes, risk_reasons=reasons,
                   issues=notes[key], chapter_issues=notes[None], semantic_verified=coverage['semantic_verified'],
                   findings=[f['kind'] for f in coverage['findings'] if f['action'] not in ('allow','approve','clear')])
        if valid and blind is not None:
            row['sample'] = secrets.token_hex(8)
            blind.append(dict(id=row['sample'], source=audit_history.visible(understanding.plain(u)), target=targets[key]))
        rows.append(row)

    counts = {k: sum(bool(row[k]) for row in rows) for k in
              ('valid','locked','manual','held','working_copy','protected','pending','gap','rejected','check_warning')}
    body = [p for u in rows for p in u['body']]
    counts.update(source_body_chars=sum(p['source'] for p in body),
                  selected_body_chars=sum(p['selected'] or 0 for p in body),
                  selected_body_gaps=sum(p['selected'] is None for p in body),
                  read_chars=None)
    counts.update(units=len(rows), missing_units=len(rows)-counts['valid'],
                  finalized=page['counts']['finalized_units'], checked=page['counts']['checked_units'],
                  paragraphs=len(page['paragraphs']), missing_paragraphs=len(page['missing']),
                  partial_paragraphs=sum(p['alignment']=='partial' for p in page['paragraphs']),
                  candidate_paragraphs=sum(p['alignment']=='candidate' for p in page['paragraphs']),
                  coverage_gaps=stats['coverage']['gaps'], machine_warnings=stats['machine_warnings'],
                  open_issues=stats['pending'], workflow_complete=stats['workflow_complete'])
    return rows, targets, counts


def references(s, req, packet, targets):
    """Record pins and literal matches only. A receipt cannot prove model attention."""
    found = []
    for kind, table, saved in (
            ('mapping', 'reference_receipts', [r['pin'] for r in packet.get('_series_references', [])]),
            ('example', 'reference_uses', packet.get('_reference_pins', []))):
        record = s.db.execute(f'SELECT pins FROM {table} WHERE request=?', (req,)).fetchone()
        pins = json.loads(record[0]) if record else []
        for i, pin in enumerate(pins or saved):
            row = {k: pin.get(k) for k in ('series','claim','knowledge','rule','rule_revision','binding',
                                           'revision','evidence','unit','citations','remote')}
            row.update(kind=kind, consistent=bool(record and pins == saved), literal=None)
            if kind == 'mapping':
                row['citations'] = s.rows("""SELECT side,json_extract(proof,'$.ref.source') source,
                    json_extract(proof,'$.ref.section') section,json_extract(proof,'$.block') block,
                    json_extract(proof,'$.number') paragraph,json_extract(proof,'$.cp') cp
                    FROM series_evidence WHERE series=? AND claim=? AND revision=? ORDER BY side""",
                    (row['series'],row['claim'],row['knowledge']))
            if row['consistent'] and kind == 'mapping' and row['unit'] in targets:
                term = packet['_series_references'][i]['term']
                if term in packet.get('terms', []) and term.get('target'):
                    row['literal'] = term['target'] in targets[row['unit']]
            found.append(row)
    for review, facts in receipt_scope._fact_reads(packet).items():
        for kind, ids in facts.items():
            for identity in ids:
                found.append(dict(kind=kind, review=review, fact=identity, literal=None))
    for key, block in name_policy.policy(packet).items():
        positions = [{k:v for k,v in p.items() if k not in ('match','target_cp')} for p in block['positions']]
        if key in targets:
            positions = name_policy.assess(positions, targets[key], '')['positions']
        for p in positions:
            literal = p['match']=='literal' if key in targets and p.get('target') else None
            found.append(dict(kind='name_policy', unit=key, rule=p['rule_id'], state=p['state'],
                              source_cp=[p['start_cp'],p['end_cp']], literal=literal,
                              provisional=p.get('match')=='temporary' if key in targets and p.get('provisional') else None))
    return found


def transport(s, bid, chapter, targets):
    requests = {}
    for req, job, unit, stage, packet, receipt, unresolved, backend, elapsed in s.db.execute(f"""
        SELECT q.id,j.id,q.unit,coalesce(json_extract(j.config,'$._pipeline_stage'),
            json_extract(q.snapshot,'$.task'),'unknown'),q.snapshot,q.receipt IS NOT NULL,
            EXISTS(SELECT 1 FROM request_dispatches d WHERE d.request=q.id AND d.state IN {dispatch_state.OPEN}),
            coalesce(json_extract(j.config,'$.backend'),'unknown'),
            (SELECT json_extract(m.data,'$.total_ms') FROM model_reports m WHERE m.request=q.id)
        FROM requests q JOIN jobs j ON q.job=j.id JOIN units u ON q.unit=u.id AND u.book=j.book
        WHERE j.book=? AND u.chapter=? ORDER BY q.rowid""", (bid,chapter)):
        attempts = dict(s.db.execute('SELECT id,state FROM request_dispatches WHERE request=?', (req,)))
        reports = []
        for raw, in s.db.execute('SELECT data FROM model_usage WHERE request=?', (req,)):
            data = json.loads(raw)
            reports.append([data['input_tokens'], data['output_tokens'], data.get('cached_input_tokens'),
                            data.get('reasoning_output_tokens')]
                           if data.get('known') else None)
        requests[req] = dict(job=job, chapter=chapter, unit=unit, stage=stage, attempts=attempts,
                             provider=backend, provider_ms=elapsed,
                             receipt=bool(receipt), unresolved=bool(unresolved and not receipt),
                             reports=reports, k09=references(s,req,json.loads(packet),targets))
    return requests


def usage(requests, *, separate=True):
    records = list(requests.values())
    reports = [r for q in records for r in q['reports']]
    known = [r for r in reports if r]
    refs = [r for q in records if q['attempts'] for r in q['k09']]
    groups = defaultdict(dict)
    if separate:
        for rid, q in requests.items():
            groups[q['provider'] + '/' + q['stage']][rid] = q
    elapsed = [q['provider_ms'] for q in records if q['provider_ms'] is not None]
    cached = [r[2] for r in known if len(r)>2 and r[2] is not None]
    reasoning = [r[3] for r in known if len(r)>3 and r[3] is not None]
    result = dict(requests=len(records), receipts=sum(q['receipt'] for q in records),
                receipts_by_stage=dict(Counter(q['stage'] for q in records if q['receipt'])),
                dispatches=sum(len(q['attempts']) for q in records),
                dispatches_by_stage=dict(Counter(q['stage'] for q in records for _ in q['attempts'])),
                sent_without_receipt=sum(bool(q['attempts']) and not q['receipt'] for q in records),
                unresolved_requests=sum(q['unresolved'] for q in records),
                reports=len(reports), unknown_reports=len(reports)-len(known),
                sent_without_report=sum(bool(q['attempts']) and not q['reports'] for q in records),
                reported_input=sum(r[0] for r in known) if known else None,
                reported_output=sum(r[1] for r in known) if known else None,
                cached_reports=len(cached), reported_cached_input=sum(cached) if cached else None,
                reasoning_reports=len(reasoning), reported_reasoning_output=sum(reasoning) if reasoning else None,
                timed_requests=len(elapsed), provider_seconds=round(sum(elapsed)/1000,3) if elapsed else None,
                reader_wait_seconds=None, dispatched_k09=dict(Counter(r['kind'] for r in refs)),
                k09_literal=sum(r['literal'] is True for r in refs),
                k09_no_literal=sum(r['literal'] is False for r in refs),
                k09_provisional=sum(r.get('provisional') is True for r in refs),
                k09_unscored=sum(r['literal'] is None for r in refs))
    if separate:
        result['by_provider_stage'] = {k: usage(g, separate=False) for k, g in groups.items()}
    return result


def difference(previous, current):
    old = {u['id']: u for u in previous['units']}
    if (current['book'] != previous['book'] or
            [(u['id'],u['source_sha256']) for u in previous['units']] !=
            [(u['id'],u['source_sha256']) for u in current['units']]):
        raise ValueError('前次封存不屬於同書同章或原文已更動')
    before, after = previous['requests'], current['requests']
    attempts = {a for q in before.values() for a in q['attempts']}
    return dict(new_requests=len(after.keys()-before.keys()),
                new_dispatches=[a for q in after.values() for a in q['attempts'] if a not in attempts],
                prior_unresolved_dispatched_again=[k for k,q in after.items() if before.get(k,{}).get('unresolved')
                    and q['attempts'].keys()-attempts],
                new_receipts=sum(q['receipt'] and not before.get(k,{}).get('receipt') for k,q in after.items()),
                lost_requests=len(before.keys()-after.keys()),
                protected_changes=[u['id'] for u in current['units'] if old[u['id']]['protected'] and
                    any(u[k]!=old[u['id']][k] for k in ('selected','version','draft','locked','finalization','hold'))],
                changed_editions=[k for k,v in previous['editions'].items() if current['editions'].get(k)!=v])


def capture(library, out, book=None, chapters=None, blind=False, before=None):
    out = local(out)
    if not out.is_relative_to(VALIDATION) or out.exists():
        raise ValueError('輸出請指定 local-validation/P5e-3 下的全新目錄')
    if before:
        before = local(before)
        if not before.is_relative_to(VALIDATION) or before.name != 'supervisor.json' or before.stat().st_nlink != 1:
            raise ValueError('只接受本機驗收目錄內的前次 supervisor.json')
    with ExitStack() as stack:
        s = open_copy(stack, library)
        if out.is_relative_to(s.path):
            raise ValueError('封存須在書庫以外')
        books = [r[0] for r in s.db.execute('SELECT id FROM books')]
        if book is None and len(books)==1:
            book = books[0]
        if book not in books:
            raise ValueError('請指定唯一的 --book 書籍 ID')
        view = review_state.projection(s,book)
        available = [c['id'] for c in view['chapters'] if c['units']]
        if chapters is None:
            chapters = available
        if not chapters or not set(chapters) <= set(available):
            raise ValueError('章序不存在或無正文區塊')
        rows, pages, requests = [], [], {}
        pairs = [] if blind else None
        for chapter in sorted(set(chapters)):
            units, targets, counts = chapter_rows(s,book,chapter,view,pairs)
            reqs = transport(s,book,chapter,targets)
            rows.extend(units)
            requests.update(reqs)
            pages.append(dict(chapter=chapter, **counts, usage=usage(reqs)))
        if blind and (any(u['protected'] or u['manual'] for u in rows) or s.db.execute("""
            SELECT 1 FROM human_decisions WHERE book=? UNION ALL
            SELECT 1 FROM tc_decisions t JOIN units u ON t.unit=u.id WHERE u.book=? UNION ALL
            SELECT 1 FROM events WHERE type IN ('review.candidate_selected','desktop.adopt','desktop.edit')
                AND json_extract(data,'$.book')=? UNION ALL
            SELECT 1 FROM revisions r JOIN units u ON r.unit=u.id
            WHERE u.book=? AND r.author IN ('人工','人工批次修改') LIMIT 1""", (book,)*4).fetchone()):
            raise ValueError('已有人工介入或受保護稿，請改用介入前副本做盲查')
        jobs = s.rows("""SELECT j.id,j.state,j.done,j.total,json_extract(j.config,'$._pipeline_id') run,
            json_extract(j.config,'$._pipeline_chapter') chapter,
            coalesce(json_extract(j.config,'$._pipeline_stage'),json_extract(j.config,'$.task')) stage,
            t.seconds stage_seconds FROM jobs j LEFT JOIN pipeline_stage_times t ON j.id=t.job
            WHERE j.book=? ORDER BY j.created""", (book,))
        runs = s.rows("""SELECT p.id,p.state,c.chapter,c.state chapter_state,c.stage,
            json_extract(p.config,'$.workflow.review_mode') mode FROM book_pipelines p
            JOIN pipeline_chapters c ON p.id=c.run WHERE p.book=? ORDER BY p.created,c.chapter""", (book,))
        editions = dict(s.db.execute('SELECT id,sha256 FROM editions WHERE project=?', (book,)))
        population = {k: sum(u['valid'] and u[k] for u in rows) for k in
                      ('valid','unchanged','baseline_unknown','auto_changed','rejected','warning','check_warning',
                       'no_warning','high_risk','risk_unknown')}
        master = dict(book=book, captured_utc=datetime.now(timezone.utc).isoformat(), units=rows,
                      population=population, requests=requests, book_jobs=jobs,
                      sampling_notes=['母數是範圍內有選稿的區塊，各層可交疊。未改比對最早有翻譯回執的版本，已改須有對應自動採用紀錄。',
                                      '退回與覆核警告取最近核對，受驗稿是否仍相同見 matches_selected。無警告不保證已核對。',
                                      '高風險僅指已保存的複查風險原因。缺清單列未知。連續場景由監督依章序與區塊順序抽取。'],
                      book_runs=runs, editions=editions)
    summary = dict(chapters=pages, usage=usage(requests), book_job_states=dict(Counter(j['state'] for j in jobs)),
                   book_run_states=dict(Counter({r['id']:r['state'] for r in runs}.values())),
                   notes=['正文依選稿的可定位段落去除標題、標點、空白與注音。選稿字數僅供核對，非實讀量，也未逐字辨識語言。',
                          '章序以 0 起算。選稿、完整覆蓋、核對與人工定案分列。',
                          '工作狀態為全書當下快照，已續跑的工作不一定留有暫停紀錄。前次未決再派送僅能按同一請求 ID 核對。',
                          '用量依請求錨點章歸屬，只加總已知回報，輸入已含快取。派送、回執和用量非一對一。工作秒數不等於讀者等待。',
                          'K09 為有派送的請求所保存的引用及規則次數，跨階段可能重複。選稿字面命中不證明實際讀取、適用或改善。'])
    if before:
        delta = difference(json.loads(Path(before).read_text('utf-8')),master)
        master['delta'] = delta
        summary['delta'] = {k:len(v) if isinstance(v,list) else v for k,v in delta.items()}
    out.mkdir(parents=True)
    files = {'supervisor':master, 'summary':summary}
    if blind:
        files['blind'] = pairs
    for name, value in files.items():
        with (out / (name+'.json')).open('x',encoding='utf-8') as stream:
            json.dump(value,stream,ensure_ascii=False,indent=2,allow_nan=False)
    return summary


if __name__ == '__main__':
    sys.stdout.reconfigure(encoding='utf-8')
    sys.stderr.reconfigure(encoding='utf-8')
    parser = argparse.ArgumentParser(description=__doc__,formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument('--library',required=True)
    parser.add_argument('--out',required=True)
    parser.add_argument('--book')
    parser.add_argument('--chapters',type=lambda value:[int(c) for c in value.split(',')])
    parser.add_argument('--before')
    parser.add_argument('--blind',action='store_true')
    try:
        capture(**vars(parser.parse_args()))
    except (ValueError, OSError, sqlite3.Error) as exc:
        parser.error(str(exc))
