"""Immutable request-bound background catalogs and complete-read accounting."""
import hashlib,json
import context_access
import memory_events,memory_wire
from store import dumps,Conflict
from input_integrity import InputBlocked

def setup(store):
    store.db.execute('''CREATE TABLE IF NOT EXISTS memory_event_offers(
        request TEXT,scope TEXT,handle TEXT,query TEXT,proof TEXT,
        PRIMARY KEY(request,scope,handle))''')
    store.db.execute('''CREATE TABLE IF NOT EXISTS memory_usage(
        request TEXT,catalog TEXT,query TEXT,start INTEGER,first_bytes INTEGER,
        page_bytes INTEGER,chars INTEGER,chapter_ids TEXT)''')
    store.db.execute('CREATE TABLE IF NOT EXISTS memory_catalogs(id TEXT PRIMARY KEY,book TEXT,data TEXT)')
    store.db.execute('CREATE TABLE IF NOT EXISTS memory_chapter_versions(book TEXT,id TEXT,data TEXT NOT NULL,PRIMARY KEY(book,id))')
    store.db.execute('CREATE TABLE IF NOT EXISTS memory_page_reads(request TEXT,catalog TEXT,query TEXT,start INTEGER,end INTEGER,total INTEGER,PRIMARY KEY(request,catalog,query,start))')

def pin(store,book,memories,*,access=None):
    if access:
        if book!=access['book']:raise Conflict('作品與記憶範圍不符')
        context_access.require(access,memories)
    setup(store)
    refs=[]
    for chapter in memories:
        body=dumps(chapter)
        ref=hashlib.sha256(body.encode('utf8')).hexdigest()
        store.db.execute('INSERT OR IGNORE INTO memory_chapter_versions VALUES(?,?,?)',(book,ref,body))
        refs.append(ref)
    manifest={'version':'memory_catalog.v2','refs':refs}
    if access:manifest.update(version='memory_catalog.v3',scope=context_access.digest(access))
    key=hashlib.sha256(dumps([book,manifest]).encode('utf8')).hexdigest()
    store.db.execute('INSERT OR IGNORE INTO memory_catalogs VALUES(?,?,?)',(key,book,dumps(manifest)))
    return {'version':manifest['version'],'id':key,'chapters':len(memories),**({'scope':manifest['scope']} if access else {})}

def catalog(store,snapshot):
    setup(store);ref=snapshot.get('_memory_catalog')
    if not ref:raise ValueError('本次工作沒有授權的跨章記憶目錄')
    row=store.db.execute('SELECT book,data FROM memory_catalogs WHERE id=?',(ref['id'],)).fetchone()
    if not row or row[0]!=snapshot.get('_book'):raise ValueError('跨章記憶目錄不屬於本次書籍')
    manifest=json.loads(row[1])
    access=None
    if 'draft_chapters' in snapshot:
        access=context_access.scope(store,row[0],context_access.chapters(snapshot))
        if not isinstance(manifest,dict) or manifest.get('version')!='memory_catalog.v3' or manifest.get('scope')!=context_access.digest(access) or ref.get('scope')!=manifest['scope']:
            raise Conflict('記憶目錄與本次可見範圍不符，請重新準備工作')
    elif isinstance(manifest,list):return ref['id'],manifest
    elif manifest.get('version')!='memory_catalog.v2':raise Conflict('跨章記憶目錄版本無法辨識')
    if hashlib.sha256(dumps([row[0],manifest]).encode('utf8')).hexdigest()!=ref['id']:
        raise Conflict('跨章記憶目錄內容已變更')
    chapters=[]
    for key in manifest['refs']:
        saved=store.db.execute('SELECT data FROM memory_chapter_versions WHERE book=? AND id=?',(row[0],key)).fetchone()
        if not saved or hashlib.sha256(saved[0].encode('utf8')).hexdigest()!=key:raise Conflict('跨章記憶版本缺漏或內容已變更')
        chapters.append(json.loads(saved[0]))
    if access:context_access.require(access,chapters)
    return ref['id'],chapters

def resolve(snapshot,memories,query,store=None,*,request=None):
    if query.startswith('@proof:'):
        from memory_context import proof_id
        proof=snapshot.get('_proof_index',{}).get(query)
        offered=snapshot.get('machine_context_coverage',{}).get('proof_queries',[])
        if (not proof and request is not None and store is not None and
                snapshot.get('machine_context_coverage',{}).get('event_lookup')==memory_events.VERSION):
            return memory_events.offered(store,request,snapshot,memories,query)
        if not proof or proof_id(proof)!=query or not any(r['query']==query for r in offered):
            raise Conflict('這個證據識別碼不屬於目前視窗')
        originals=[m for m in memories if m['chapter']==proof['chapter']]
        if len(originals)!=1:
            raise Conflict('查無核准的證據版本')
        return originals,[proof]
    if snapshot.get('machine_context_coverage',{}).get('version')=='memory_selection.v2':
        # A textual fallback can retrieve a spelling, never enumerate the graph
        # by searching a JSON field name or another person's evidence.
        from memory_context import _groups,relevant_view
        originals=[]
        matches=[]
        for item in memories:
            graph=item['graph']
            forms={e.get('canonical_source') for e in graph.get('entities',[])}
            forms.update(a.get('source') for a in graph.get('aliases',[]))
            if query in forms:
                originals.append(item)
                view=relevant_view(store,item,query) if store else item
                matches.extend(p for _,p in _groups(view,query,''))
        return originals,matches
    rows=[m for m in memories if query in dumps(m['graph']) or query in dumps(m.get('facts',{}))]
    return rows,rows


def usage(store,request):
    setup(store)
    first,pages,count,chars=store.db.execute(
        'SELECT MAX(first_bytes),SUM(page_bytes),COUNT(*),SUM(chars) FROM memory_usage WHERE request=?',
        (request,)).fetchone()
    return dict(first_bytes=first or 0,lookup_bytes=pages or 0,pages=count,
                lookup_chars=chars or 0,window_bytes=(first or 0)+(pages or 0))


def _bounds(store,request,snapshot,stats):
    from knowledge_route import size
    current=memory_wire.present(snapshot)
    first=size({'machine_reviewed_context':current.get('machine_reviewed_context',[]),
                'machine_context_coverage':current.get('machine_context_coverage',{})})
    bounds=snapshot.get('_transport_limits',{})
    remaining=snapshot.get('lookup_limit',60000)
    calls,chars=stats['pages'],stats['lookup_chars']
    if store.db.execute("SELECT 1 FROM sqlite_master WHERE name='review_access'").fetchone():
        used=[json.loads(row[0])['charged_chars'] for row in store.db.execute(
            "SELECT data FROM review_access WHERE request=? AND kind='lookup_call'",(request,))]
        calls=max(calls,len(used))
        chars=max(chars,sum(used))
    if calls>=snapshot.get('max_lookup_calls',24) or chars>=remaining:
        raise InputBlocked('記憶補讀額度已用完，未標示已讀')
    window=bounds.get('memory_window_bytes',first+remaining*4)-first-stats['lookup_bytes']
    maximum=min(6144,bounds.get('max_tool_result_bytes',6144),window)
    if maximum<1024:
        raise InputBlocked('記憶補讀超過整窗預算，請縮小範圍')
    return first,maximum,remaining-chars


def _event_page(store,request,snapshot,memories,query,offset,maximum,remaining):
    from evidence_paging import bounded_rows,envelope_bytes
    binding=memory_events.scope(request,snapshot)
    hits=memory_events.find(store,memories,query)
    if offset and offset>=len(hits):
        raise ValueError('事件摘要頁面超出範圍')
    # Return whole cards, never a partial JSON string or an unread proof token.
    candidates=hits[offset:offset+8]
    rows=[memory_events.summary(proof,memory_events.ticket(binding,query,key),n)
          for n,(_,key,proof) in enumerate(candidates,offset+1)]
    def packet(selected):
        end=offset+len(selected)
        text=dumps({'events':selected})
        return dict(query=query,offset=offset,total_chars=len(text),json_text=text,
                    next_offset=end if end<len(hits) else None,total_events=len(hits),
                    instruction='本頁為可選事件索引。可直接用選定的 query 從 0 讀齊該組證據。查無結果不代表事件不存在。')
    def measure(value):
        return envelope_bytes(value) if value['total_chars']<=remaining else maximum+1
    page=bounded_rows(rows,packet,maximum,measure=measure)
    count=len(json.loads(page['json_text'])['events'])
    delivered=candidates[:count]
    chapters={item['chapter']:item for item,_,_ in delivered}
    # Revalidate the matched sources before exposing their metadata, even for previews.
    validate_current(store,snapshot,list(chapters.values()))
    grants=[(request,binding,row['query'],query,key) for row,(_,key,_) in zip(rows,delivered)]
    return page,list(chapters.values()),grants,offset+count,len(hits)


def read(store,request,snapshot,query,offset=0,*,record=True,expected_digest=None):
    if not isinstance(query,str) or not 1<=len(query.strip())<=200:raise ValueError('記憶查詢須為 1～200 字')
    if type(offset) is not int or offset<0:raise ValueError('記憶頁面位置無效')
    key,memories=catalog(store,snapshot);query=query.strip()
    if store.db.execute("SELECT 1 FROM sqlite_master WHERE name='requests'").fetchone():
        saved_request=store.db.execute('SELECT snapshot FROM requests WHERE id=?',(request,)).fetchone()
        expected=json.loads(saved_request[0]) if saved_request else {}
        fields=('_book','_memory_catalog','analysis_window','_analysis_fragment','window_scope',
                '_proof_index','machine_context_coverage','machine_reviewed_context','_transport_limits',
                'task','check_stage','resolution_phase','mode','lookup_limit','max_lookup_calls')
        if not saved_request or any(expected.get(f)!=snapshot.get(f) for f in fields):
            raise Conflict('跨章記憶不屬於這個請求或視窗')
    enabled=snapshot.get('machine_context_coverage',{}).get('event_lookup')==memory_events.VERSION
    listing=enabled and query.startswith(memory_events.PREFIX)
    if (listing or query.startswith('@proof:')) and offset:
        if not store.db.execute('SELECT 1 FROM memory_page_reads WHERE request=? AND catalog=? AND query=? AND end=?',
                                (request,key,query,offset)).fetchone():
            raise InputBlocked('請由上次回執的 next_offset 接續補讀')
    from evidence_paging import bounded_prefix,envelope_bytes
    first,maximum,remaining=_bounds(store,request,snapshot,usage(store,request))
    grants=[]
    if listing:
        page,originals,grants,end,total=_event_page(store,request,snapshot,memories,query,offset,maximum,remaining)
    else:
        originals,matches=resolve(snapshot,memories,query,store,request=request)
        validate_current(store,snapshot,originals)
        body=dumps({'matches':matches,'coverage':'固定工作快照中的核准背景；不是原文全文，不能取代本次原文證據。'})
        if offset>=len(body):raise ValueError('記憶頁面超出範圍')
        def packet(chunk):
            end=offset+len(chunk)
            return {'query':query,'offset':offset,'next_offset':end if end<len(body) else None,
                    'total_chars':len(body),'json_text':chunk,
                    'instruction':'依 offset 讀完同一 query 的全部頁面，串接 json_text 還原完整記憶 JSON；未讀完不可提交。'}
        chunk=bounded_prefix(body[offset:offset+remaining],packet,maximum)
        page=packet(chunk)
        end,total=offset+len(chunk),len(body)
    charge=envelope_bytes(page)
    chars=len(page['json_text'])
    if not chars or charge>maximum or chars>remaining:
        raise InputBlocked('記憶補讀超過整窗預算，請縮小範圍')
    if not record:return page
    if expected_digest is not None:
        from review_context import digest
        if digest(page)!=expected_digest:
            raise Conflict('已寫出頁面與授權證據不符，未標示已讀')
    if store.db.execute("SELECT 1 FROM sqlite_master WHERE name='review_access'").fetchone() and 'lookup_limit' in snapshot:
        from chapter_review import charge_lookup
        charge_lookup(store,request,snapshot,chars)
    store.db.execute('INSERT INTO memory_usage VALUES(?,?,?,?,?,?,?,?)',
        (request,key,query,offset,first,charge,chars,dumps([m['chapter'] for m in originals])))
    store.db.execute('INSERT OR REPLACE INTO memory_page_reads VALUES(?,?,?,?,?,?)',(request,key,query,offset,end,total))
    if grants:
        store.db.executemany('INSERT OR IGNORE INTO memory_event_offers VALUES(?,?,?,?,?)',grants)
    return page


def pending(store,request,nonce,page):
    from review_context import digest
    store.db.execute('''CREATE TABLE IF NOT EXISTS memory_pending(
        request TEXT,nonce TEXT,query TEXT,start INTEGER,proof TEXT,PRIMARY KEY(request,nonce))''')
    store.db.execute('INSERT INTO memory_pending VALUES(?,?,?,?,?)',
                     (request,nonce,page['query'],page['offset'],digest(page)))


def acknowledge(store,request,nonce):
    if not store.db.execute("SELECT 1 FROM sqlite_master WHERE name='memory_pending'").fetchone():
        return
    row=store.db.execute('SELECT query,start,proof FROM memory_pending WHERE request=? AND nonce=?',
                         (request,nonce)).fetchone()
    if not row:
        return
    snapshot=json.loads(store.db.execute('SELECT snapshot FROM requests WHERE id=?',(request,)).fetchone()[0])
    read(store,request,snapshot,row[0],row[1],expected_digest=row[2])
    store.db.execute('DELETE FROM memory_pending WHERE request=? AND nonce=?',(request,nonce))


def confirm(store,request,snapshot,page):
    # Called inside the same transaction as the wire budget or HTTP delivery.
    from review_context import digest
    read(store,request,snapshot,page['query'],page['offset'],expected_digest=digest(page))


def validate_current(store,snapshot,selected):
    from book_pipeline import memory
    access=context_access.scope(store,snapshot['_book'],context_access.chapters(snapshot)) if 'draft_chapters' in snapshot else None
    chapters={m['chapter'] for m in selected}
    if not chapters:
        return
    current={m['chapter']:m for m in memory(store,snapshot['_book'],access=access,only=chapters)}
    if any(current.get(m['chapter'])!=m for m in selected):raise Conflict('查詢的跨章記憶已變更，請重新準備工作')

def require_complete(store,request,snapshot):
    setup(store)
    for key,query,total in store.db.execute('SELECT catalog,query,MAX(total) FROM memory_page_reads WHERE request=? GROUP BY catalog,query',(request,)):
        if key!=(snapshot.get('_memory_catalog') or {}).get('id'):raise Conflict('記憶目錄版本已變更')
        if (query.startswith(memory_events.PREFIX) and
                snapshot.get('machine_context_coverage',{}).get('event_lookup')==memory_events.VERSION):
            # A delivered directory page is optional. Its own sources remain revocable.
            chapters={n for (ids,) in store.db.execute(
                'SELECT chapter_ids FROM memory_usage WHERE request=? AND catalog=? AND query=?',
                (request,key,query)) for n in json.loads(ids)}
            _,memories=catalog(store,snapshot)
            validate_current(store,snapshot,[m for m in memories if m['chapter'] in chapters])
            continue
        cursor=0
        for start,end in store.db.execute('SELECT start,end FROM memory_page_reads WHERE request=? AND catalog=? AND query=? ORDER BY start',(request,key,query)):
            if start>cursor:raise InputBlocked('跨章記憶尚有未讀頁面，請接續補讀')
            cursor=max(cursor,end)
        if cursor!=total:raise InputBlocked('跨章記憶尚未讀完，不能提交')
        _,memories=catalog(store,snapshot)
        originals,_=resolve(snapshot,memories,query,store,request=request)
        validate_current(store,snapshot,originals)
