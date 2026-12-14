"""Explicit, subscription-only synthetic MCP calibration. Never imported by discovery."""
import argparse
import hashlib
import json
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import os
from pathlib import Path
import secrets
import sys
import threading
import time

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0,str(ROOT/'core'))
import mcp_wire as wire
import page_capacity
from providers import Codex
from antigravity import Antigravity

BODY=('　星見の塔で、旅人は水晶の方位磁針をひらいた。「北の森へ戻りましょう」\n'
      '　扉の向こうには銀色の小径が続く。風が落ち葉を運んでいった。\n')*165


def make_pages(cap, presentation):
    pages,expected=[],[]
    body=BODY
    while body:
        tags=[secrets.token_hex(3) for _ in range(3)]
        def pack(n):
            part=body[:n]
            text='◆'+tags[0]+'\n'+part[:n//2]+'\n◆'+tags[1]+'\n'+part[n//2:]+'\n◆'+tags[2]
            if presentation=='json':text=json.dumps({'text':text},ensure_ascii=False)
            return dict(_presentation_kind='review_text',page=len(pages),total_pages=999,
                        render_hash='0'*64,content_sha256=hashlib.sha256(text.encode()).hexdigest(),
                        content_type='text/markdown' if presentation=='markdown' else 'application/json',text=text)
        lo,hi=0,min(len(body),cap)
        while lo<hi:
            mid=(lo+hi+1)//2
            if wire.reserved(pack(mid))<=cap:lo=mid
            else:hi=mid-1
        assert lo
        pages.append(pack(lo))
        expected.extend(tags)
        body=body[lo:]
    for page in pages:page['total_pages']=len(pages)
    return pages,expected


def probe(cfg,root,cap):
    pages,expected=make_pages(cap,cfg['input_presentation'])
    token,rid=secrets.token_hex(24),secrets.token_hex(16)
    ack,pending,reads=[],{},[]
    saved=threading.Event()
    class Handler(BaseHTTPRequestHandler):
        def log_message(self,*_):pass
        def do_POST(self):
            if self.path!='/mcp/call' or self.headers.get('authorization')!='Bearer '+token:
                self.send_error(403);return
            data=json.loads(self.rfile.read(int(self.headers['Content-Length'])))
            name,args=data['name'],data['arguments']
            if args.get('request_id')!=rid:self.send_error(403);return
            limit=wire.DEFAULT
            if name=='epub_get_assignment':
                result=dict(task='review_chapters',draft_pages=len(pages),input_presentation=cfg['input_presentation'],
                  output_contract='合成分頁完整性檢測。依頁碼 0 至最後一頁，從每頁依出現順序抄出三個 ◆ 後的六位英數碼。只提交 JSON 字串陣列，例如 ["ab1234","cd5678","ef0000"]。不要交譯文或分析。缺碼時請停止，不要猜測。')
            elif name=='epub_get_context':result=dict(context_in_required_pages=True)
            elif name==wire.PAGE:
                i=args['page']
                if type(i)!=int or not 0<=i<len(pages):self.send_error(400);return
                limit=cap
                reads.append(i)
                result=pages[i]
            elif name=='_bridge_confirm':
                match=pending.pop(args['nonce'],None)
                if match and match[1]==args['bytes'] and match[0]!=None:ack.append(match[0])
                result={'ok':True}
            elif name=='epub_submit_candidates':
                try:valid=json.loads(args['text'])==expected
                except Exception:valid=False
                if valid and sorted(set(ack))==list(range(len(pages))):saved.set()
                result={'saved':saved.is_set(),'stop':True}
            elif name=='epub_get_job_status':result={'saved':saved.is_set()}
            else:self.send_error(400);return
            if data.get('wire'):
                meta=data['wire']
                pending[meta['nonce']]=(result.get('page'),wire.reserved(result)-wire.length(wire.RESERVED_ID)+meta['id_bytes'])
                result={'_wire':wire.VERSION,'cap':limit,'result':result}
            response=wire.encode(result).encode()
            self.send_response(200)
            self.send_header('Content-Type','application/json')
            self.send_header('Content-Length',str(len(response)))
            self.end_headers()
            self.wfile.write(response)
    server=ThreadingHTTPServer(('127.0.0.1',0),Handler)
    base='http://127.0.0.1:'+str(server.server_port)
    threading.Thread(target=server.serve_forever,daemon=True).start()
    started=time.monotonic()
    cancel=threading.Event()
    timer=threading.Timer(155,cancel.set)
    timer.start()
    outcome={'cap':cap,'fixture':hashlib.sha256(BODY.encode()).hexdigest(),'pages':len(pages),
             'identity':page_capacity.identity(cfg,root),'usage':None}
    try:
        if cfg['backend']=='codex':
            with Codex(ROOT,dict(EPUB_CORE_URL=base,EPUB_SCOPE_TOKEN=token)) as client:
                client.translate(cfg['model'],rid,cancel,lambda m:None,timeout=150)
                outcome['usage']={k:v for k,v in ((client.usage or {}).get('total') or {}).items() if type(v)==int} or None
        else:
            with Antigravity(root) as client:
                client.root=ROOT
                client.translate(cfg['model'],rid,base,token,cancel,lambda m:None)
    except Exception as ex:
        outcome['error_type']=type(ex).__name__
        print(type(ex).__name__,str(ex).replace(token,'[hidden]')[:140],flush=True)
    finally:
        timer.cancel()
        outcome.update(seconds=round(time.monotonic()-started,3),verified=saved.is_set() and 'error_type' not in outcome,
                       reads=len(reads),written_pages=len(set(ack)))
        server.shutdown()
        server.server_close()
    return outcome


if __name__=='__main__':
    p=argparse.ArgumentParser()
    p.add_argument('backend',choices=['codex','antigravity'])
    p.add_argument('model')
    p.add_argument('--presentation',choices=['markdown','json'],default='markdown')
    p.add_argument('--runtime',type=Path,default=ROOT)
    p.add_argument('--output',required=True,type=Path)
    opts=p.parse_args()
    cfg=dict(backend=opts.backend,model=opts.model,input_presentation=opts.presentation)
    records=[]
    if opts.output.exists():raise SystemExit('Choose a new report file')
    for cap in wire.LADDER:
        row=probe(cfg,opts.runtime,cap)
        records.append(row)
        opts.output.write_text(json.dumps(records,indent=2),encoding='utf8')
        print({k:v for k,v in row.items() if k not in ('identity','fixture')},flush=True)
        if not row['verified'] or row['pages']==1 or page_capacity.choose(records,row['identity'])!=cap:break
