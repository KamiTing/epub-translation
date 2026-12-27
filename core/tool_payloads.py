"""Durable, request-scoped overflow pages for MCP tool responses."""
from input_integrity import InputBlocked
from bisect import bisect_right
import hashlib
import json
from evidence_paging import envelope_bytes,INSTRUCTION

LIMIT=6144
MAX_BYTES=6*1024*1024

def setup(store):
    store.db.execute('CREATE TABLE IF NOT EXISTS tool_payloads(request TEXT,payload TEXT,pages TEXT,bytes INTEGER,PRIMARY KEY(request,payload))')
    store.db.execute('CREATE TABLE IF NOT EXISTS tool_payload_reads(request TEXT,payload TEXT,page INTEGER,PRIMARY KEY(request,payload,page))')

from mcp_wire import reserved as result_bytes, DEFAULT


def _field_ends(result):
    """Offsets just after root-level commas in the canonical MCP object."""
    if not isinstance(result,dict):
        return []
    ends=[]
    cursor=1
    for key in sorted(result):
        entry=json.dumps({key:result[key]},ensure_ascii=False,sort_keys=True,separators=(',',':'))
        cursor+=len(entry)-1
        ends.append(cursor)
    return ends[:-1]


def _continuation(number,total):
    # Keep this shorter than the original reserved instruction, also for
    # existing immutable pages. Page numbers on the wire are zero-based.
    if number+1<total:
        return f'句中換頁非缺文。串接 json_text，續讀 page={number+1}。'
    return '末頁。依 offset 串接全部 json_text 後按契約提交。'

def package(store,request,result,limit=DEFAULT):
    if result_bytes(result)<=limit:return result
    if limit!=DEFAULT:raise InputBlocked('固定正文頁超過驗證上限，不能改用其他分頁版本')
    body=json.dumps(result,ensure_ascii=False,sort_keys=True,separators=(',',':'))
    size=len(body.encode('utf8'))
    if size>MAX_BYTES:raise InputBlocked('工具資料超過單次資料預算；請拆分工作，未截斷內容')
    identifier=hashlib.sha256(body.encode('utf8')).hexdigest()
    setup(store)
    old=store.db.execute('SELECT pages FROM tool_payloads WHERE request=? AND payload=?',(request,identifier)).fetchone()
    if old:pages=json.loads(old[0])
    else:
        total=store.db.execute('SELECT COALESCE(SUM(bytes),0),COUNT(*) FROM tool_payloads WHERE request=?',(request,)).fetchone()
        if total[0]+size>MAX_BYTES or total[1]>=128:raise InputBlocked('本次工具資料累計超過預算；請拆分工作，未截斷內容')
        # Include payload identity in every final page before sizing it.
        from evidence_paging import bounded_prefix
        pages=[];offset=0
        ends=_field_ends(result)
        while offset<len(body):
            def build(text):
                return {'payload_id':identifier,'page':len(body),'total_pages':len(body),
                        'offset':offset,'json_text':text,'instruction':INSTRUCTION}
            chunk=bounded_prefix(body[offset:offset+LIMIT],build,LIMIT)
            if offset+len(chunk)<len(body):
                # Prefer a complete field to an arbitrary cut in the middle
                # of a short rule. Long fields still have a lossless fallback.
                idx=bisect_right(ends,offset+len(chunk))-1
                if idx>=0 and (ends[idx]-offset)*4>=len(chunk)*3:
                    chunk=chunk[:ends[idx]-offset]
            pages.append({'offset':offset,'json_text':chunk});offset+=len(chunk)
        store.db.execute('INSERT INTO tool_payloads VALUES(?,?,?,?)',(request,identifier,json.dumps(pages,ensure_ascii=False),size))
    return {'paged_result':True,'payload_id':identifier,'total_pages':len(pages),'content_sha256':identifier,
            'instruction':'此工具結果已完整分頁。使用 epub_get_tool_page，傳相同 request_id、payload_id 與 page=0 起的所有頁碼。依 offset 串接 json_text 後取得原工具完整 JSON；未讀頁面不可視為已取得資料。'}

def page(store,request,payload,number):
    setup(store)
    if not isinstance(payload,str) or len(payload)!=64:raise ValueError('工具資料識別碼無效')
    row=store.db.execute('SELECT pages FROM tool_payloads WHERE request=? AND payload=?',(request,payload)).fetchone()
    if not row:raise ValueError('工具資料不屬於本次授權工作')
    pages=json.loads(row[0])
    if type(number) is not int or not 0<=number<len(pages):raise ValueError('工具資料頁碼無效')
    result=dict(pages[number],payload_id=payload,page=number,total_pages=len(pages),
                instruction=_continuation(number,len(pages)))
    if envelope_bytes(result)>LIMIT:raise InputBlocked('工具分頁超過預算，未記錄為已交付')
    store.db.execute('INSERT OR IGNORE INTO tool_payload_reads VALUES(?,?,?)',(request,payload,number))
    return result

def require_complete(store,request):
    setup(store)
    for payload,pages in store.db.execute('SELECT payload,pages FROM tool_payloads WHERE request=?',(request,)):
        count=store.db.execute('SELECT COUNT(*) FROM tool_payload_reads WHERE request=? AND payload=?',(request,payload)).fetchone()[0]
        if count!=len(json.loads(pages)):
            raise InputBlocked('必要工具資料尚有未讀頁面：'+payload+'；請先用 epub_get_tool_page 讀完再提交')
