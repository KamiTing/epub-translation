"""Reversible, deterministic TWBook publication overlay. Original trees stay intact."""
from collections import Counter, defaultdict
import re
from pathlib import PurePosixPath

import epub
import series_source as src


# Whole lines only. A domain, a short line, or a repeated sentence is not evidence.
_SITE = re.compile(r'[★☆]{2,}\s*[輕轻]小[說说]文[庫库]\s*[(（](?:www\.)?wenku8\.(?:com|net|cc)[)）]\s*[★☆]{2,}',re.I)
_FOOT = re.compile(r'更多精彩[熱热][門门]日本[輕轻]小[說说][、，][動动]漫小[說说]，[盡尽]在[輕轻]小[說说]文[庫库][(（](?:www\.)?wenku8\.(?:com|net|cc)[)）]',re.I)
_FROM = re.compile(r'(?:[台臺]版|[網网][譯译]版|[電电]子版)\s+[轉转]自\s+[\w\u3000・.．\-]{2,35}')
_DIVIDER = re.compile(r'(?:◆◇){12,}◆?')
_VERSE = re.compile(r'(?:詩[詞词篇集歌]?|歌[詞词]|韻文|俳句|短歌|poetry|lyrics|verse)\s*$',re.I)
_ROLE = re.compile(r'(?:[圖图]源|[錄录]入|[掃扫][圖图]|校[對对]|翻[譯译]|修[圖图]|[發发]布|[論论][壇坛])\s*[：:]\s*[\w、·.．（）()@／\-+]{1,48}')
_CREW = re.compile(r'[\w]{2,14}[錄录]入[組组]')
_DATE = re.compile(r'最[後后]更新\s*[：:]\s*\d{4}-\d{2}-\d{2}')
_EXTRA = re.compile(r'(?:Melonbooks\s+特典[：:]?[^。！？!?]{1,60}|【[^。！？!?]{1,60}】)',re.I)
_SENSITIVE = re.compile(r'(?:^|[-_\s])(?:poetry|verse|poem|lyrics|pre|code|haiku|monospace|ascii|linegroup)(?:[-_\s]|$)',re.I)
_KEEP = {'blockquote','pre','code','kbd','samp','rt','rp','ruby','table','td','th','aside','figcaption','figure','li','svg','math'}
_INDENT = re.compile(r'^[ \t]*\n[ \t]{2,}')
_END = re.compile(r'\n[ \t]{2,}$')
FIELDS = ('clean_spacing','clean_extras','keep_groups')


def staff(value):
    return _ROLE.fullmatch(value) or _CREW.fullmatch(value)


def layout_sensitive(node):
    for el in (node,*node.iterancestors()):
        if epub.local(el) in _KEEP or _SENSITIVE.search(el.get('class','')) or el.get('{http://www.w3.org/XML/1998/namespace}space')=='preserve':
            return True
        if re.search(r'white-space\s*:\s*(?:pre|break-spaces)',el.get('style',''),re.I):
            return True
    return False


def outer_padding(node):
    """Only the two exterior text slots; keep CJK indents and internal spacing."""
    if epub.local(node) not in ('p','h1','h2','h3','h4','h5','h6'):
        return 0,0
    a = _INDENT.match(node.text or '')
    b = _END.search((node[-1].tail if len(node) else node.text) or '')
    if not a or not b or layout_sensitive(node):
        return 0,0
    if any(epub.local(c) in ('br','svg','image','img','math','audio','video') for c in node.iterdescendants()):
        return 0,0
    return a.end(),len(b[0])


def normalized(node,txt,indent):
    """Only cut whitespace at verified endpoints. Never splice two text ranges."""
    value = src.text(node)
    if not value.strip():
        return value,0,len(value)
    if txt:
        if len(node):
            return value,0,len(value)
        # Literal half-width indents only when pervasive in this TXT edition.
        left = 4 if indent and value.startswith('    ') and len(value)>4 and not value[4].isspace() else 0
        right = int(value.endswith('\n'))
    else:
        left,right = outer_padding(node)
    end = len(value)-right
    return value[left:end],left,end


def _plain_page(doc, body, text_rows):
    """All nodes of a scanner credit sheet must be individually accounted for."""
    if PurePosixPath(doc).stem.casefold() not in ('credit','credits','staff') or len(text_rows)!=3:
        return False
    heading,details,date = (r[1].strip() for r in text_rows)
    if heading not in ('制作人员','製作人員') or not _DATE.fullmatch(date):
        return False
    lines=[s.strip() for s in details.splitlines() if s.strip()]
    if not (2<=len(lines)<=32 and any(_FROM.fullmatch(s) for s in lines) and any(_ROLE.fullmatch(s) for s in lines)):
        return False
    if not all(_FROM.fullmatch(s) or staff(s) or _EXTRA.fullmatch(s) for s in lines):
        return False
    # A bonus-story label must introduce its own credit list, never end one.
    if any(_EXTRA.fullmatch(line) and (i+2>=len(lines) or not _FROM.fullmatch(lines[i+1])
                                      or not staff(lines[i+2])) for i,line in enumerate(lines)):
        return False
    # Never hide a mixed document, uncollected tail text, an illustration or an anchor.
    if any(epub.local(n) not in ('body','div','section','h1','h2','p','br','b','strong','span')
           or n.get('id') or n.get('name') or n.get('{'+src.EPUB_NS+'}type') for n in body.iter()):
        return False
    return ''.join(''.join(body.itertext()).split())==''.join((heading+details+date).split())


class Inspector:
    """One pass at import. Persist a small set of groups and a spacing profile."""
    def __init__(self,txt):
        self.txt=txt
        self.groups=[]
        self.stats=Counter()
        self.samples=[]
        self.documents=0
        self.last=[]
        self.verbatim=[]
        self.count=0
        self.changed=set()

    def add(self,doc,path,group,kind,why,whole=False,context=()):
        if len(self.groups)>=512:
            self.stats['over_limit']+=1
            return
        def sample(r):
            return dict(node=r[0],line=r[3].get('line') if self.txt else None,text=r[1].strip()[:1200])
        records=[sample(r) for r in group]
        if any(len(r[1].strip())>1200 for r in group):
            self.stats['over_limit']+=1
            return
        self.groups.append(dict(id=src.stable('clean-v1',doc,group[0][0],kind),kind=kind,
                                label=why,document=doc,path=path,whole=whole,items=records,
                                padding=sum(r[0] in self.changed for r in group),
                                context=[sample(r) for r in context if len(r[1])<=350]))

    def observe(self,doc,path,body,records,sections):
        # row = (node, readable text, kind, physical location, eligible)
        from json import loads
        if self.txt and any(_VERSE.search(c['title']) for c in sections):
            self.verbatim.append(path)
            self.count+=sum(r[4]!='blank' for r in records)
            self.documents+=1
            self.last=[]
            return
        self.changed.clear()
        nodes=list(body.iter())
        protected={s['node'] for s in sections}
        rows=[]
        tail=[]
        prev_text=False
        blanks=0
        for offset,(_,_,_,index,kind,value,_,origin) in enumerate(records):
            node=nodes[index]
            if kind=='blank':
                if self.txt and prev_text:
                    blanks+=1
                    prev_text=False
                continue
            prev_text=True
            pos=loads(origin)
            self.count+=1
            if len(rows)<32:
                safe=(index not in protected and kind in ('paragraph','scene','publication') and
                      not src.paragraph_exclusion(node) and not len(node) and
                      (self.txt or not layout_sensitive(node)))
                rows.append((index,value,kind,pos,safe))
            if self.txt:
                tail=tail[-1:]+[(index,value,kind,pos,index not in protected and kind in ('paragraph','scene') and not len(node))]
                self.stats['nonempty']+=1
                if kind=='paragraph':
                    self.stats['paragraphs']+=1
                    self.stats['indent']+=int(value.startswith('    ') and len(value)>4 and not value[4].isspace())
                    self.stats['prose']+=int(len(value.strip())>18 and re.search(r'[。！？…」』]',value)!=None)
            if self.txt or '\n' in value:
                clean,a,b=normalized(node,self.txt,True)
                if clean!=value:
                    self.stats['text_changes']+=1
                    self.changed.add(index)
                    if len(self.samples)<4 and kind=='paragraph' and len(clean.strip())>=10 and len(value)<=270 and not staff(clean.strip()) and not _FROM.fullmatch(clean.strip()) and not _SITE.fullmatch(clean.strip()):
                        following=records[offset+1] if self.txt and offset+1<len(records) else None
                        gap=following[5] if following and following[4]=='blank' and len(following[5])<=80 else ''
                        self.samples.append(dict(path=path,node=index,line=pos.get('line'),
                                                 before=value+gap,after=clean))
        self.stats['spacers']+=blanks
        if not rows:
            return
        first=self.documents==0
        self.documents+=1
        if not self.txt and _plain_page(path,body,rows):
            self.add(doc,path,rows,'credits','獨立轉載與製作名單',True)
            return
        if (first or not self.txt) and rows[0][4] and _SITE.fullmatch(rows[0][1].strip()):
            self.add(doc,path,[rows[0]],'banner','頁首站台橫幅')
        if self.txt:
            self.last=(doc,path,tail)
        # Recognize only a tightly bounded credit list at a chapter opening.
        i=1 if rows[0][2]=='heading' else 0
        if len(rows)>i and rows[i][4] and _FROM.fullmatch(rows[i][1].strip()):
            j=i+1
            while j<len(rows) and rows[j][4] and staff(rows[j][1].strip()) and j-i<12:
                j+=1
            if j>i+1 and any(_ROLE.fullmatch(r[1].strip()) for r in rows[i+1:j]) and j<len(rows):
                self.add(doc,path,rows[i:j],'credits','章首轉載與製作名單',
                         context=[r for r in rows[j:j+2] if r[2] in ('heading','paragraph')])

    def finish(self,scan):
        if self.last:
            doc,path,tail=self.last
            if tail[-1][4] and _FOOT.fullmatch(tail[-1][1].strip()):
                # A matching banner, an otherwise empty illustration leaf and an
                # immediately adjacent, long alternating rule identify this footer.
                decoration=(len(tail)==2 and tail[0][4] and _DIVIDER.fullmatch(tail[0][1].strip())
                            and tail[1][3]['line']==tail[0][3]['line']+1
                            and any(g['kind']=='banner' for g in self.groups)
                            and any(c['document']==doc and c['role']=='illustration'
                                    and c['paragraphs']<=2 for c in scan['chapters']))
                self.add(doc,path,tail if decoration else [tail[-1]],'advert',
                         '檔尾廣告與裝飾線' if decoration else '檔尾站台廣告')
        st=self.stats
        dense=bool(self.txt and st['paragraphs']>=16 and st['spacers']>=st['nonempty']*.80 and
                   st['prose']>=st['paragraphs']*.15)
        indent=bool(dense and st['indent']>=st['paragraphs']*.85)
        if self.txt and not indent:
            for item in self.samples:
                item['after']=item['before'].split('\n',1)[0]
        if self.txt and not dense:
            self.samples=[]
        # Never exclude a unique bonus-story title found on a credit sheet.
        chapter_titles={c['title'].strip() for c in scan['chapters'] if c['role']!='publication'}
        self.groups=[g for g in self.groups if not g['whole'] or all(
            line.strip() in chapter_titles for item in g['items'] for line in item['text'].splitlines()
            if _EXTRA.fullmatch(line.strip()))]
        # No external file or UI can submit arbitrary removal ranges.
        occupied={i['document'] for i in self.groups if i['whole']}
        if len(occupied)>=self.documents or self.count<=sum(len(i['items']) for i in self.groups):
            self.groups=[]
        return dict(version=1,verbatim=self.verbatim,dense=dense,indent=indent,groups=self.groups,samples=self.samples,
                    padding=st['text_changes'] if dense or not self.txt else 0,
                    spacers=st['spacers'] if dense else 0,limited=st['over_limit'])


def configure(scan,changes):
    info=scan.get('formatter')
    if not info:
        if any(changes.get(k) for k in FIELDS):
            raise ValueError('舊結構稿須重新匯入才能自動整理。')
        return {}
    enabled=changes.get('clean_extras',True)
    spacing=changes.get('clean_spacing',True)
    keep=changes.get('keep_groups',[])
    ids={g['id'] for g in info['groups']}
    if type(enabled)!=bool or type(spacing)!=bool or not isinstance(keep,list) or any(
            not isinstance(k,str) or k not in ids for k in keep) or len(set(keep))!=len(keep):
        raise ValueError('清理選項已失效，請重新開啟整理預覽。')
    return dict(clean_extras=enabled,clean_spacing=spacing,keep_groups=sorted(keep))


def applied(scan,settings):
    info=scan.get('formatter',{})
    keep=set(settings.get('keep_groups',[]))
    return [g for g in info.get('groups',[]) if g['id'] not in keep] if settings.get('clean_extras') else []


def effective(scan,settings):
    """Compose user exclusions and automatic exclusions without conflating them."""
    hide=set(settings.get('hidden_documents',[]))
    omit=defaultdict(set,{k:set(v) for k,v in settings.get('hidden_paragraphs',{}).items()})
    for group in applied(scan,settings):
        if group['whole']:
            hide.add(group['document'])
        else:
            omit[group['document']].update(i['node'] for i in group['items'])
    return hide,{k:v for k,v in omit.items() if k not in hide}


def plan_document(scan,settings,body,path):
    """Compute reversible ranges and redundant TXT blank nodes in source coordinates."""
    info=scan.get('formatter')
    if not info or not settings.get('clean_spacing'):
        return {},set()
    txt=scan['source_format']=='txt'
    if txt and (not info['dense'] or path in info.get('verbatim',())):
        return {},set()
    cuts={}
    drop=set()
    prev_text=False
    for index,node in enumerate(body.iter()):
        if not index or epub.local(node) not in ('p','h1','h2','h3','h4','h5','h6'):
            continue
        if not txt and not (node.text or '').startswith(('\n',' ','\t')):
            continue
        if not txt and any(epub.local(c) in src.BLOCKS for c in node.iterdescendants()):
            continue
        value=src.text(node)
        if not value.strip():
            if txt and prev_text and not len(node):
                drop.add(index)
                prev_text=False
            continue
        prev_text=True
        cleaned,a,b=normalized(node,txt,info.get('indent',False))
        if value!=cleaned:
            cuts[index]=(a,b)
    return cuts,drop


def apply_cut(node,bounds):
    if not bounds:
        return
    a,b=bounds
    original=src.text(node)
    if not 0<=a<b<=len(original) or original[:a].strip() or original[b:].strip():
        raise ValueError('僅允許整理段落兩端的空白。')
    if a:
        node.text=node.text[a:]
    tail=len(original)-b
    if tail:
        if len(node):
            node[-1].tail=node[-1].tail[:-tail]
        else:
            node.text=node.text[:-tail]
    if src.text(node)!=original[a:b]:
        raise ValueError('無法保留原文中的標記位置，已停止清理。')
