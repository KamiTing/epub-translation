"""Shared MCP serialization and request-scoped bridge write accounting."""
import json
import time
from input_integrity import InputBlocked

DEFAULT = 6144
LADDER = (6144, 12288, 24576, 32768, 65536)
PAGE = 'epub_get_review_text'
RESERVED_ID = 'x' * 128
VERSION = 'mcp_wire.2'


def encode(value):
    return json.dumps(value, ensure_ascii=False)


def length(value):
    return len(encode(value).encode('utf8'))


def tool_result(result):
    if result.get('_presentation_kind') == 'review_text':
        meta = {k: v for k, v in result.items() if k not in ('_presentation_kind', 'text')}
        head = json.dumps(meta, ensure_ascii=False, sort_keys=True, separators=(',', ':'))
        return {'content': [{'type': 'text', 'text': head + '\n\n' + result['text']}], 'isError': False}
    return {'content': [{'type': 'text', 'text': encode(result)}],
            'structuredContent': result, 'isError': False}


def reserved(result):
    return length({'jsonrpc': '2.0', 'id': RESERVED_ID, 'result': tool_result(result)})


def envelope_bytes(reservation,meta):
    validate(meta)
    return reservation-length(RESERVED_ID)+meta['id_bytes'] if meta else reservation


def read(name):
    return isinstance(name, str) and name.startswith(('epub_get_', 'epub_review_', 'epub_lookup_', 'epub_term_'))


def limit_for(snapshot):
    return snapshot.get('_render', {}).get('page_limit', DEFAULT)


def setup(store):
    store.db.execute("""CREATE TABLE IF NOT EXISTS mcp_writes(
        read_id INTEGER PRIMARY KEY, request TEXT, operation TEXT, nonce TEXT,
        data_bytes INTEGER, expected INTEGER, written INTEGER, elapsed_ms INTEGER,
        page INTEGER, cap INTEGER, state TEXT, UNIQUE(request,nonce))""")
    store.db.execute('CREATE INDEX IF NOT EXISTS mcp_write_request ON mcp_writes(request,operation)')


def validate(meta):
    if meta is None:
        return
    if (not isinstance(meta, dict) or meta.get('version') != VERSION
            or type(meta.get('id_bytes')) is not int or not 1 <= meta['id_bytes'] <= length(RESERVED_ID)
            or not isinstance(meta.get('nonce'), str) or len(meta['nonce']) != 32
            or any(c not in '0123456789abcdef' for c in meta['nonce'])):
        raise InputBlocked('橋接識別或版本不符，未交付工具頁面')


def stage(store, rid, seq, key, result, meta, cap):
    import input_integrity
    setup(store)
    expected = envelope_bytes(reserved(result),meta) if meta else None
    if expected is not None and expected > cap:
        raise InputBlocked('工具回覆超過本次傳輸上限')
    payload = result['text'] if result.get('_presentation_kind') == 'review_text' else encode(result)
    page = result.get('page')
    store.db.execute('INSERT INTO mcp_writes VALUES(?,?,?,?,?,?,?,?,?,?,?)',
                     (seq, rid, key, meta['nonce'] if meta else None, len(payload.encode('utf8')),
                      expected, None, None, page if type(page) is int else None, cap,
                      'pending' if meta else 'estimated'))
    if meta:
        input_integrity.record(store, rid, 'wire:'+key, InputBlocked('工具頁面尚未確認寫出，請重新讀取同一頁'))


def confirm(store, rid, args):
    import input_integrity
    setup(store)
    row = store.db.execute('SELECT read_id,operation,expected,state FROM mcp_writes WHERE request=? AND nonce=?',
                           (rid, args.get('nonce'))).fetchone()
    if not row:
        raise ValueError('查無本次工具讀取')
    seq, key, expected, state = row
    if state == 'written':
        return {'ok': True}
    elapsed, actual = args.get('elapsed_ms'), args.get('bytes')
    ok = (type(actual) is int and actual == expected and type(elapsed) is int and 0 <= elapsed <= 86400000)
    store.db.execute('UPDATE mcp_writes SET state=?,written=?,elapsed_ms=? WHERE read_id=?',
                     ('written' if ok else 'failed', actual if ok else None, elapsed if ok else None, seq))
    if ok:
        import memory_pages
        memory_pages.acknowledge(store,rid,args['nonce'])
        # A later complete reread repairs a failed delivery, never the reverse.
        if not store.db.execute("""SELECT 1 FROM mcp_writes WHERE request=? AND operation=?
                                   AND read_id>? AND state!='written'""",(rid,key,seq)).fetchone():
            input_integrity.resolve(store, rid, 'wire:'+key)
    return {'ok': ok}


def evidence_ready(store, rid):
    if not store.db.execute("SELECT 1 FROM sqlite_master WHERE name='input_blocks'").fetchone():
        return True
    return not store.db.execute("SELECT 1 FROM input_blocks WHERE request=? AND operation LIKE 'wire:%'", (rid,)).fetchone()
