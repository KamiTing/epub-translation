"""Reader layout only. An edge joins two original blocks, never their revisions."""
import json
import re

import context_boundaries
import context_positions
import hierarchy
import manuscript
import paragraph_drafts
import reader
import segmentation
import volume_plan
from desktop_contract import digest, fields, _receipt, _record
from store import Conflict


MAX_GROUP = 40


def setup(db):
    db.execute("""CREATE TABLE IF NOT EXISTS paragraph_joins_v1(
        book TEXT NOT NULL REFERENCES books(id) ON DELETE CASCADE, chapter INTEGER NOT NULL,
        left_block TEXT NOT NULL, right_block TEXT NOT NULL,
        PRIMARY KEY(book,chapter,left_block), UNIQUE(book,chapter,right_block))""")
    # Keep a generation even after splitting the last edge, to reject stale windows.
    db.execute("""CREATE TABLE IF NOT EXISTS paragraph_join_versions_v1(
        book TEXT NOT NULL REFERENCES books(id) ON DELETE CASCADE, chapter INTEGER NOT NULL,
        generation TEXT NOT NULL, PRIMARY KEY(book,chapter))""")


def pairs(store, bid, chapters=None):
    sql = 'SELECT chapter,left_block,right_block FROM paragraph_joins_v1 WHERE book=?'
    args = [bid]
    if chapters is not None:
        sql += ' AND chapter IN (SELECT value FROM json_each(?))'
        args.append(json.dumps(sorted(chapters)))
    with store.lock:
        return [tuple(row) for row in store.db.execute(sql + ' ORDER BY chapter,left_block,right_block', args)]


def _revision(store, bid, chapter):
    row = store.db.execute("""SELECT
        (SELECT generation FROM paragraph_join_versions_v1 WHERE book=? AND chapter=?),
        (SELECT max(version) FROM workshop_layouts WHERE book=?)""", (bid,chapter,bid)).fetchone()
    return digest([bid,chapter,*row])


def _blocked(images, left, right):
    return (('after',left) in images or ('before',right) in images
            or ('before',None) in images or ('after',None) in images)


def prose(text):
    """Use the same visible-text check for work pages and publication."""
    value = (text or '').strip()
    return bool(value and not segmentation.SCENE.fullmatch(value) and not context_boundaries.SCENE.fullmatch(value))


def decorate(store, bid, chapter, items, images, *, rows=None):
    """Use all chapter anchors for page boundaries, even on a one-paragraph page."""
    edges = pairs(store, bid, {chapter})
    previous, following = set(), set()
    split_previous, split_next = set(), set()
    if edges:
        if rows is None:
            _, _, blocks = hierarchy.blocks(store,bid,chapter)
            rows = [dict(id=pid,block=b.block,target=b.target) for pid,b in blocks]
        joined = {(a,b) for _,a,b in edges}
        placements = {(i['placement'],i['anchor']) for i in images}
        for a,b in zip(rows,rows[1:]):
            if (a['block'],b['block']) not in joined or not a['target'] or not b['target']:
                continue
            split_previous.add(b['id'])
            split_next.add(a['id'])
            if prose(a['target']) and prose(b['target']) and not _blocked(placements,a['id'],b['id']):
                following.add(a['id'])
                previous.add(b['id'])
    for item in items:
        item.update(join_previous=item['id'] in previous, join_next=item['id'] in following,
                    can_split_previous=item['id'] in split_previous, can_split_next=item['id'] in split_next)
    return _revision(store,bid,chapter)


def _images(store, bid, meta, anchors):
    info = manuscript.current(store,bid)
    if info:
        path = manuscript.original_path(store,bid,info[0])
        if not path.is_file() or manuscript.checksum(path) != info[0]['original_sha256']:
            raise Conflict('工作稿原檔遺失或內容已變更')
        return manuscript.illustrations(info,meta,anchors)
    path = store.path/(bid+'.epub')
    if not path.is_file():
        raise Conflict('找不到可核對插圖的來源檔')
    return reader.standalone_images(path.read_bytes(),meta['path'],anchors)


def joinable(meta, part, block):
    """One eligibility rule for the page action and direct document edits."""
    return (part.get('tag') == 'p' and block.kind == 'paragraph' and block.alignment == 'block'
            and prose(block.text) and prose(block.target) and part.get('resource')
            and part['resource'] == meta.get('path') and part.get('parent_xpath')
            and not any(re.search(r'<(?:[\w.-]+:)?(?:img|image|svg)\b', tag)
                        for tag in part['mapping'].values()))


def divided(left, right, block, placements, left_id, right_id):
    return (block.gap or block.hard_break or left['parent_xpath'] != right['parent_xpath']
            or _blocked(placements,left_id,right_id))


def _boundaries(store, bid, chapter, paragraphs, *, joining):
    meta, units, blocks = context_positions.load(store,bid,chapter)
    section = volume_plan.anchor(meta)
    parts = {paragraph_drafts.block_id(p):p for u in units for p in u.get('parts') or [u]}
    owners = {u['id']:u for u in units}
    ids = [hierarchy.paragraph_id(bid,section,b.block) for b in blocks]
    requested = [p['id'] for p in paragraphs]
    start = ids.index(requested[0]) if requested[0] in ids else -1
    if start < 0 or ids[start:start+len(requested)] != requested:
        raise Conflict('請依章內順序選取相鄰段落，不可跳段或跨章')
    selected = blocks[start:start+len(requested)]
    for p,b in zip(paragraphs,selected):
        part,unit = parts[b.block],owners[b.unit]
        if p['selected'] != unit['selected'] or p['version'] != unit['version']:
            raise Conflict('選稿版本已變更，請重新選取')
        if part.get('tag') != 'p' or b.kind != 'paragraph' or not b.target or b.alignment != 'block':
            raise Conflict('只能選取已有完整譯文的正文段落，請避開標題、空段和分隔線')
        if not joining:
            continue
        if not prose(b.text) or not prose(b.target):
            raise Conflict('不能跨越分隔線合併段落')
        if not joinable(meta,part,b):
            raise Conflict('無法確認正文位置或段內含有插圖')
    edges = [(chapter,a.block,b.block) for a,b in zip(selected,selected[1:])]
    # A moved illustration can invalidate a join. Let the user remove the old
    # edges without requiring them to move the illustration back first.
    if not joining:
        return edges
    anchors = [dict(parts[b.block],id=pid) for b,pid in zip(blocks,ids)]
    placements = {(i['placement'],i['anchor']) for i in _images(store,bid,meta,anchors)}
    for i,(a,b) in enumerate(zip(selected,selected[1:])):
        if divided(parts[a.block],parts[b.block],b,placements,requested[i],requested[i+1]):
            raise Conflict('段落之間有空行、插圖或排版分隔，請縮小範圍')
    return edges


def _check_size(current, edges):
    """Joining two ends may also connect long runs outside the selection."""
    previous = {right:left for _,left,right in current}
    following = {left:right for _,left,right in current}
    count = len(edges) + 1
    for node, neighbors in ((edges[0][1],previous), (edges[-1][2],following)):
        while node in neighbors:
            count += 1
            if count > MAX_GROUP:
                raise Conflict('合併後的一組段落不可超過 40 段，請縮小範圍或先拆開原分組')
            node = neighbors[node]


def save_edges(store, bid, chapter, command, *, added=(), removed=()):
    """Persist an already checked delta inside the caller's writer transaction."""
    if not store.db.in_transaction:
        raise RuntimeError('段落排版必須與選稿、回執一併寫入')
    if not (added or removed):
        return
    store.db.executemany("""DELETE FROM paragraph_joins_v1
        WHERE book=? AND chapter=? AND left_block=? AND right_block=?""",
        ((bid,chapter,a,b) for a,b in removed))
    store.db.executemany('INSERT INTO paragraph_joins_v1 VALUES(?,?,?,?)',
                         ((bid,chapter,a,b) for a,b in added))
    store.db.execute("""INSERT INTO paragraph_join_versions_v1 VALUES(?,?,?)
        ON CONFLICT(book,chapter) DO UPDATE SET generation=excluded.generation""",(bid,chapter,command))


def change(store, bid, body):
    fields(body, ('action','chapter','joins_revision','paragraphs','command_id'))
    action, chapter, command = body['action'], body['chapter'], body['command_id']
    paragraphs = body['paragraphs']
    if (action not in ('join','split') or type(chapter) is not int or not 0 <= chapter < 2**63
            or not isinstance(command,str) or not re.fullmatch('[0-9a-f]{32}',command)
            or not isinstance(body['joins_revision'],str)):
        raise ValueError('段落排版操作或版本無效')
    if not isinstance(paragraphs,list) or not 2 <= len(paragraphs) <= MAX_GROUP:
        raise ValueError('請選取 2 至 40 個相鄰的正文段落')
    for p in paragraphs:
        fields(p, ('id','selected','version'))
        if (not isinstance(p['id'],str) or not isinstance(p['selected'],str)
                or not p['selected'] or type(p['version']) is not int):
            raise ValueError('缺少可核對的選稿與版本')
    intent = digest(['paragraph_joins',body])
    with store.atomic_write():
        saved = _receipt(store,bid,command,intent)
        if saved:
            return dict(saved,replayed=True)
        if body['joins_revision'] != _revision(store,bid,chapter):
            raise Conflict('本章段落排版已變更，請重新整理後選取')
        edges = _boundaries(store,bid,chapter,paragraphs,joining=action=='join')
        current = set(pairs(store,bid,{chapter}))
        if action == 'join':
            _check_size(current,edges)
            changes = [(a,b) for c,a,b in edges if (c,a,b) not in current]
            save_edges(store,bid,chapter,command,added=changes)
        else:
            changes = [(a,b) for c,a,b in edges if (c,a,b) in current]
            save_edges(store,bid,chapter,command,removed=changes)
        result = dict(state='saved',action=action,chapter=chapter,paragraphs=[p['id'] for p in paragraphs],
                      joins_revision=_revision(store,bid,chapter),changed=len(changes))
        return _record(store,bid,command,intent,result)
