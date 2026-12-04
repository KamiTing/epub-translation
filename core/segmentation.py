"""Group layout nodes into translation context without losing their EPUB anchors."""
import re,hashlib

MIN_BREAK=180
TARGET=900
MAX_CHARS=1600
MAX_PARTS=60
MARKER=re.compile(r'\[\[[a-f0-9]{8}:\d+\]\]')
SCENE=re.compile(r'^[\s＊*◇◆☆★○●△▲▽▼■□━─―ー=\-•・…]{2,}$')

def plain(text):return MARKER.sub('',text)

def join_parts(unit,texts):
    return ''.join(text+('\n'+unit['boundaries'][i]+'\n' if i<len(unit['boundaries']) else '') for i,text in enumerate(texts))

def split_parts(unit,text):
    if not unit.get('parts'):return [text]
    pieces=[];rest=text
    for token in unit['boundaries']:
        before,found,rest=rest.partition(token)
        if not found:raise ValueError('原文換行標記缺漏，無法對回 EPUB')
        pieces.append(before.removesuffix('\n').removesuffix('\r'))
        rest=rest.removeprefix('\r\n') if rest.startswith('\r\n') else rest.removeprefix('\n')
    pieces.append(rest);return pieces

def group_units(units):
    result=[];pending=[];length=0
    def flush():
        nonlocal pending,length
        if not pending:return
        head=dict(pending[0])
        if len(pending)>1:
            head['parts']=[dict(p) for p in pending];head['tag']='div';head['mapping']={k:v for p in pending for k,v in p['mapping'].items()}
            prefix=head['id'][:8];index=max([int(k.split(':')[1][:-2]) for k in head['mapping'] if k.startswith('[['+prefix+':')],default=-1)+1
            head['boundaries']=['[['+prefix+':'+str(index+i)+']]' for i in range(len(pending)-1)]
            head['mapping'].update({k:'<br/>' for k in head['boundaries']})
            head['source_text']=join_parts(head,[p['source_text'] for p in pending])
            head['source_sha256']=hashlib.sha256(head['source_text'].encode()).hexdigest()
        head['ordinal']=len(result);head['part_count']=len(pending);head['plain_length']=length;result.append(head);pending=[];length=0
    for u in units:
        text=plain(u['source_text']);size=len(text.strip())
        mergeable=u.get('tag') in ('p','div') and not SCENE.fullmatch(text)
        if pending:
            last=pending[-1]
            compatible=mergeable and last.get('tag') in ('p','div') and not SCENE.fullmatch(plain(last['source_text'])) and u['chapter']==last['chapter'] and u['resource']==last['resource'] and u.get('parent_xpath')==last.get('parent_xpath') and not u.get('hard_break_before')
            # Blank lines are preferred boundaries; tiny lead-ins stay with surrounding context.
            soft=u.get('gap_before') and length>=MIN_BREAK
            complete=bool(re.search(r'[。！？!?…][」』）)\s]*$',plain(last['source_text'])))
            if not compatible or soft or len(pending)>=MAX_PARTS or length+size>MAX_CHARS*2 or (length>=TARGET and complete) or (length+size>MAX_CHARS and complete):flush()
        pending.append(u);length+=size
        if not mergeable:flush()
    flush();return result
