"""Measure actual UI projection invalidations on two independent SQLite connections."""
import json
from pathlib import Path
import sys
import tempfile
import time
from collections import Counter

sys.path.insert(0, str(Path(__file__).resolve().parents[1]/'core'))
import finalization
import review_state
from store import Store, dumps


def seed(store, book, n=2001, size=100):
    chapters = [{'id':i, 'title':'第%d章'%(i+1)} for i in range((n+size-1)//size)]
    with store.db:
        store.db.execute('INSERT INTO books VALUES(?,?,?,?,?,?)',
                         (book,book,'ja','',dumps(chapters),time.time()))
        store.db.execute('INSERT INTO book_segmentation VALUES(?,?,1)',(book,'context'))
        for i in range(n):
            key = f'{book}{i:031x}'
            data = dumps(dict(source_text=f'「窓を開けて。」{i}',source_sha256=str(i),
                              mapping={},resource='a',node=i,tag='p',block_id=key))
            store.db.execute('INSERT INTO units(id,book,chapter,ordinal,data) VALUES(?,?,?,?,?)',
                             (key,book,i//size,i,data))


def measure():
    with tempfile.TemporaryDirectory() as root:
        store = Store(root)
        seed(store,'a')
        seed(store,'b',1)
        peer = Store(root)
        counts = Counter()
        original, build = finalization.status, review_state.build
        def detail(s,u,**kwargs):
            counts[u['chapter']] += 1
            return original(s,u,**kwargs)
        def total(*args,**kwargs):
            counts['all'] += 1
            return build(*args,**kwargs)
        finalization.status,review_state.build = detail,total
        results = {}
        def read(label):
            counts.clear()
            start = time.perf_counter()
            p = review_state.projection(store,'a')
            elapsed = (time.perf_counter()-start)*1000
            results[label] = dict(ms=round(elapsed,3), projections=counts.pop('all',0),
                                  chapter_rebuilds=len(counts),units_checked=sum(counts.values()),
                                  missing=p['missing'],finalized=sum(c['human_verified'] for c in p['chapters']))
            return p
        try:
            read('cold')
            read('warm')
            with store.db:
                store.event('progress',dict(book='b'))
            read('other_event')
            key = 'a'+f'{99:031x}'
            other = 'b'+'0'*31
            with peer.db:
                peer.db.execute('UPDATE units SET locked=1 WHERE id=?',(other,))
            read('other_edit')
            with peer.db:
                peer.db.execute('INSERT INTO revisions VALUES(?,?,?,?,?,?)',
                                ('r',key,'請開窗。','人工',time.time(),None))
                peer.db.execute('UPDATE units SET selected=?,version=version+1 WHERE id=?',('r',key))
            p=read('own_edit')
            review_state.verify_unit(peer,key,dict(basis=p['_unit_basis'][key]))
            read('own_decision')
            read('warm_again')
            return results
        finally:
            finalization.status,review_state.build = original,build
            peer.db.close()
            store.db.close()


if __name__ == '__main__':
    print(json.dumps(measure(),indent=2))
