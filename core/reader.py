"""Render book text as a small inert tree. No book HTML/CSS/URLs reach the UI."""
import html,re,json,base64
import epub
from segmentation import split_parts

ALLOWED={'em','strong','b','i','u','s','small','sub','sup','ruby','rt','rp','rb','br','span'}
HIDDEN={'script','style','iframe','object','embed','svg','math'}

def fragment(unit,text,translated=False):
    epub.validate_text(unit,text)
    if unit.get('parts'):
        output=[]
        for index,(part,value) in enumerate(zip(unit['parts'],split_parts(unit,text))):
            row={'tag':'p','part_id':part['id'],'children':fragment(part,value,translated)}
            if index and part.get('blank_lines_before'):
                row['blank_lines_before']=part['blank_lines_before']
            output.append(row)
        return output
    rendered=html.escape(text,quote=False)
    for token,markup in unit['mapping'].items():
        if translated and re.match(r'<(?:\w+:)?rt\b',markup):markup=''
        rendered=rendered.replace(token,markup)
    root=epub.xml(('<wrapper xmlns="http://www.w3.org/1999/xhtml">'+rendered+'</wrapper>').encode())
    def children(n):
        out=[n.text] if n.text else []
        for c in n:
            tag=epub.local(c)
            if tag in ALLOWED:
                fragment_node={'tag':tag,'children':children(c)}
                if tag=='span' and set(c.get('class','').split())&{'tcy','workshop-tcy','tate-chu-yoko'}:
                    fragment_node['tcy']=True
                out.append(fragment_node)
            elif tag=='img':
                try:resource=epub.resolve(unit.get('resource',''),c.get('src',''))
                except ValueError:resource=None
                if resource and unit.get('resource'):out.append({'tag':'img','resource':resource,'alt':(c.get('alt') or '書內插圖')[:500],'children':[]})
                else:out.append('[無法顯示的插圖]')
            elif tag not in HIDDEN:out.extend(children(c))
            if c.tail:out.append(c.tail)
        return out
    return children(root)

def standalone_images(data,resource,units,resources=None):
    if resources is None:
        opened=epub.container(data,lazy=True)
        try:return standalone_images(data,resource,units,opened)
        finally:opened.close()
    root=epub.xml(resources[resource]);rank={node:i for i,node in enumerate(root.iter())};anchors=[];covered={}
    ns={k:v for k,v in root.nsmap.items() if k}
    for unit in units:
        for part in unit.get('parts',[unit]):
            matches=root.xpath(part['xpath'],namespaces=ns)
            if matches:
                node=matches[0];anchors.append((rank[node],unit['id']));covered[node]=unit['id']
    anchors.sort();result=[]
    for node in root.iter():
        kind=epub.local(node)
        if kind not in ('img','image'):continue
        owner=next((covered[n] for n in node.iterancestors() if n in covered),None)
        if kind=='img' and owner:continue  # Already rendered inline.
        href=node.get('src') if kind=='img' else node.get('href') or node.get('{http://www.w3.org/1999/xlink}href')
        try:target=epub.resolve(resource,href or '')
        except ValueError:continue
        if not href or target not in resources:continue
        next_id=owner or next((id for order,id in anchors if order>rank[node]),None)
        result.append({'resource':target,'alt':(node.get('alt') or '書內插圖')[:500],'anchor':next_id or (anchors[-1][1] if anchors else None),'placement':'before' if next_id else 'after'})
    return result


def image_window(images,items,offset):
    ids={u['id'] for u in items}
    return [i for i in images if i['anchor'] in ids or i['anchor'] is None and offset==0]


def window(store,bid,chapter=0,offset=0,anchor=None):
    """A chapter window of <=40 units; an anchor is checked against the book."""
    if offset<0:raise ValueError('閱讀位置無效')
    with store.lock:
        b=store.db.execute('SELECT chapters FROM books WHERE id=?',(bid,)).fetchone()
        if not b:raise ValueError('書籍不存在')
        chapters=json.loads(b['chapters'])
        if anchor:
            u=store.unit(store.visible_unit_id(anchor))
            if u['book']!=bid:raise ValueError('閱讀位置不屬於這本書')
            chapter=u['chapter']
            index=store.db.execute('SELECT COUNT(*) FROM units WHERE book=? AND chapter=? AND ordinal<? AND id NOT IN (SELECT member FROM unit_groups)',(bid,chapter,u['ordinal'])).fetchone()[0]
            offset=index//40*40
        if chapter not in [c['id'] for c in chapters]:raise ValueError('章節不存在')
        total=store.db.execute('SELECT COUNT(*) FROM units WHERE book=? AND chapter=? AND id NOT IN (SELECT member FROM unit_groups)',(bid,chapter)).fetchone()[0]
        offset=min(offset,max(0,(total-1)//40*40))
        data=store.units(bid,chapter,offset=offset,limit=40)
        items=[]
        import manuscript
        info=manuscript.current(store,bid)
        for u in data['items']:
            u=manuscript.reading_unit(info,u)
            items.append({'id':u['id'],'chapter':u['chapter'],'ordinal':u['ordinal'],'version':u['version'],
                          'tag':u.get('tag','p'),'selected':u['selected'],'source_hash':epub.digest(u['source_text'].encode()),
                          'source':fragment(u,u['source_text']),
                          'translation':fragment(u,u['translation'],True) if u['translation'] else None})
            if 'blank_lines_before' in u:
                items[-1]['blank_lines_before']=u['blank_lines_before']
        path=store.path/(bid+'.epub')
        if info:
            key=(bid,chapter,info[2])
        else:
            stat=path.stat()
            key=(bid,chapter,stat.st_mtime_ns,stat.st_size)
        cache=getattr(store,'_reader_illustrations',{})
        if key not in cache:
            raw_units=[dict(json.loads(r['data']),id=r['id']) for r in store.rows('SELECT id,data FROM units WHERE book=? AND chapter=? AND id NOT IN (SELECT member FROM unit_groups) ORDER BY ordinal',(bid,chapter))]
            meta=next(c for c in chapters if c['id']==chapter)
            cache[key]=manuscript.illustrations(info,meta,raw_units) if info else standalone_images(path.read_bytes(),meta['path'],raw_units)
            if len(cache)>32:cache.pop(next(iter(cache)))
            store._reader_illustrations=cache
        return {'chapter':chapter,'offset':offset,'total':data['total'],'items':items,'illustrations':image_window(cache[key],items,offset),'anchor':store.visible_unit_id(anchor) if anchor else None}


def image_data(data,resource):
    """Only inert raster bytes from the validated archive; never returns book URLs."""
    if not isinstance(resource,str) or len(resource)>2000 or epub.resolve('',resource)!=resource:raise ValueError('圖片資源路徑無效')
    resources=epub.container(data,lazy=True)
    if resource not in resources:raise ValueError('書內圖片不存在')
    raw=resources[resource]
    if len(raw)>8*1024*1024:raise ValueError('圖片超過8 MiB閱讀上限')
    mime='image/png' if raw.startswith(b'\x89PNG\r\n\x1a\n') else 'image/jpeg' if raw.startswith(b'\xff\xd8\xff') else 'image/gif' if raw[:6] in (b'GIF87a',b'GIF89a') else 'image/webp' if raw[:4]==b'RIFF' and raw[8:12]==b'WEBP' else None
    if not mime:raise ValueError('閱讀器僅顯示 PNG、JPEG、GIF、WebP 圖片；原資源仍保留在 EPUB')
    return {'data_url':'data:'+mime+';base64,'+base64.b64encode(raw).decode()}
