"""Deterministic text pages; presentation never chooses or truncates evidence."""
import hashlib,json,re
from review_context import build_context,canonical,digest

LABELS={'metadata':'核對設定／核准資料','chapter':'章節','unit':'區塊與初譯線索','draft':'完整初稿','reference':'相同文字引用','source':'原文證據','candidates':'待判斷詞語候選'}

class RenderTooLarge(ValueError):pass

def fenced(text):
    n=max([2]+[len(m[0]) for m in re.finditer(r'`+',text)])+1
    marker='`'*n
    return marker+'text\n'+text+'\n'+marker

def render_bundle(snapshot,presentation,limit=5000):
    if presentation not in ('markdown','json'):raise ValueError('模型閱讀格式須為 Markdown 或 JSON')
    if type(limit) is not int or not 800<=limit<=20000:raise ValueError('呈現頁面長度無效')
    context=build_context(snapshot);pages=[]
    bounds=snapshot.get('_transport_limits',{})
    bounded=bounds.get('version')=='bounded_legacy.1'
    byte_limit=bounds.get('max_tool_result_bytes',6144)
    if bounded and (type(byte_limit) is not int or not 1024<=byte_limit<=6144):raise ValueError('工具頁面 bytes 預算無效')
    def fits(text):
        if len(text)>limit:return False
        if not bounded:return True
        response={'_presentation_kind':'review_text','page':9999999999,'total_pages':9999999999,
                  'render_hash':'x'*64,'content_sha256':'x'*64,
                  'content_type':'text/markdown' if presentation=='markdown' else 'application/json','text':text}
        envelope={'jsonrpc':'2.0','id':'x'*128,'result':tool_result(response)}
        return len(json.dumps(envelope,ensure_ascii=False).encode('utf8'))<=byte_limit
    for block in context['blocks']:
        raw=block['payload'] if isinstance(block['payload'],str) else canonical(block['payload'])
        start=0
        while start<len(raw) or start==0:
            end=min(len(raw),start+limit//2)
            while True:
                part=raw[start:end]
                meta={'block_id':block['id'],'kind':block['kind'],'path':block['path'],'start_cp':start,'end_cp':end,'total_cp':len(raw),'encoding':'text' if isinstance(block['payload'],str) else 'json'}
                if 'source' in block:meta.update(block['source'])
                label='完整譯稿（版本見 path）' if block['kind']=='draft' and snapshot.get('data_contract_version')=='review_data.v3' else LABELS[block['kind']]
                if presentation=='markdown':text='## '+label+'\n'+canonical(meta)+'\n\n'+fenced(part)
                else:text=canonical({'fragment':meta,'text':part})
                if fits(text):break
                if end<=start+1:raise ValueError('資料標頭超過單頁上限')
                end=start+max(1,(end-start)//2)
            spans=[]
            if 'source' in block:spans=[dict(block['source'],start_cp=start,end_cp=end,text=part)]
            pages.append({'page':len(pages),'text':text,'content_type':'text/markdown' if presentation=='markdown' else 'application/json','fragment':meta,'source_spans':spans,'content_sha256':digest(text)})
            if end==len(raw):break
            start=end
    packed=[]
    for p in pages:
        if packed and fits(packed[-1]['text']+'\n\n'+p['text']):
            packed[-1]['text']+='\n\n'+p['text'];packed[-1]['fragments'].append(p['fragment']);packed[-1]['source_spans']+=p['source_spans']
        else:packed.append({'page':len(packed),'text':p['text'],'content_type':p['content_type'],'fragments':[p['fragment']],'source_spans':p['source_spans']})
    for p in packed:p['content_sha256']=hashlib.sha256(p['text'].encode('utf8')).hexdigest()
    bundle={'semantic_hash':context['semantic_hash'],'presentation':presentation,'renderer_version':'review_'+presentation+('.3' if snapshot.get('data_contract_version')=='review_data.v3' else '.2' if bounded else '.1'),'transport_version':'review_text.1','pages':packed}
    bundle['render_hash']=digest({'renderer':bundle['renderer_version'],'pages':[p['content_sha256'] for p in packed]})
    if len(canonical(bundle).encode('utf8'))>6*1024*1024:raise RenderTooLarge('呈現內容超過上限，請縮小章節；沒有截斷正文')
    return bundle

def lookup_text(result,presentation):
    if presentation=='json':return canonical(result)
    rows=result.get('hits',result.get('occurrences',[result]));parts=[]
    for row in rows:
        meta={k:v for k,v in row.items() if k not in ('source_text','translation')}
        parts.append('## 回查資料\n'+canonical(meta))
        if 'source_text' in row:parts.append(fenced(row['source_text']))
        if 'translation' in row:parts.append('目前譯稿\n'+fenced(row['translation']))
    parts.append('回查資訊：'+canonical({k:v for k,v in result.items() if k not in ('hits','occurrences','source_text','translation')}))
    return '\n\n'.join(parts)

def tool_result(result):
    # Only server-generated presentation responses take this branch.
    if result.get('_presentation_kind')=='review_text':
        meta={k:v for k,v in result.items() if k not in ('_presentation_kind','text')}
        return {'content':[{'type':'text','text':canonical(meta)+'\n\n'+result['text']}],'isError':False}
    return {'content':[{'type':'text','text':json.dumps(result,ensure_ascii=False)}],'structuredContent':result,'isError':False}

def lookup_response_payload(snapshot,result):
    return {'_presentation_kind':'review_text','render_hash':snapshot['_render']['render_hash'],
            'text':lookup_text(result,snapshot['input_presentation'])}

def lookup_wire_bytes(snapshot,result):
    if snapshot.get('transport_version')!='review_text.1':return 0
    payload=lookup_response_payload(snapshot,result)
    return len(json.dumps({'jsonrpc':'2.0','id':'x'*128,'result':tool_result(payload)},ensure_ascii=False).encode('utf8'))
