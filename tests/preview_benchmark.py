"""Measure warm pipeline previews on fully human-approved synthetic chapters."""
import json
import sys
import tempfile
import time
from pathlib import Path
from unittest.mock import patch

ROOT=Path(__file__).resolve().parents[1]
sys.path.insert(0,str(ROOT/'core'))


class LockTimer:
    """Count only outermost hold durations, not wait time or nested RLock reads."""
    def __init__(self,lock):
        self.lock=lock
        self.depth=0
        self.held=0

    def __enter__(self):
        self.lock.acquire()
        if not self.depth:
            self.start=time.perf_counter()
        self.depth+=1
        return self

    def __exit__(self,*args):
        self.depth-=1
        if not self.depth:
            self.held+=time.perf_counter()-self.start
        self.lock.release()


def measure(n,server):
    import book_pipeline
    import review_state
    from test_model_roles import JA, sample
    from store import Store
    with tempfile.TemporaryDirectory(dir=ROOT,prefix='.epub-measure-') as tmp:
        store=Store(tmp)
        try:
            book_pipeline.recover(store)
            bid=store.import_book(sample('</p><p>'.join(f'光は浜辺に立った。第{i}話。' for i in range(n)), JA),'ja','source')
            keys=[r[0] for r in store.db.execute('SELECT id FROM units WHERE book=? AND chapter=0 ORDER BY ordinal',(bid,))]
            assert len(keys)==n
            for i,k in enumerate(keys):
                store.edit(k,f'光站在海邊。第{i}話。',0)
            for k in keys:
                review_state.verify_unit(store,k,dict(basis=review_state.projection(store,bid)['_unit_basis'][k]))
            review_state.projection(store,bid)
            profiles=dict(translation=dict(backend='chat',model='small'),
                          understanding=dict(backend='chat',model='long',max_source_chars=80000))
            reads=sql=later=0
            rows=store.rows

            def trace(query):
                nonlocal sql
                sql+=1

            def count(query,*args,**kwargs):
                nonlocal reads,later
                data=rows(query,*args,**kwargs)
                if 'from human_decisions' in query.lower():
                    reads+=len(data)
                    if 'created>?' in query.lower() or '(created,rowid)>' in query.lower():
                        later+=len(data)
                return data

            timer=LockTimer(store.lock)
            with patch.object(server,'store',store),patch.object(store,'rows',count),patch.object(store,'lock',timer):
                store.db.set_trace_callback(trace)
                start=time.perf_counter()
                report=server.pipeline_preview(bid,dict(chapters=[0],profiles=profiles))
                elapsed=time.perf_counter()-start
                store.db.set_trace_callback(None)
            counts=report['counts']
            assert (counts['processing'],counts['waiting'],counts['reused'])==(0,0,n)
            assert report['long_calls_minimum']==0 and not store.db.in_transaction
            return dict(units=n,sql=sql,decision_rows_via_store=reads,later_rows=later,
                        lock_ms=round(timer.held*1000,3),preview_ms=round(elapsed*1000,3),long_calls_minimum=0,
                        reused=counts['reused'],processing=0,waiting=0)
        finally:
            store.db.close()


if __name__=='__main__':
    # The server creates its default Store at import time. Isolate that too,
    # even if this standalone command inherits the desktop library setting.
    with tempfile.TemporaryDirectory(dir=ROOT,prefix='.epub-server-test-') as tmp, \
            patch.dict('os.environ',EPUB_DATA_DIR=tmp):
        import server
        try:
            for n in (map(int,sys.argv[1:]) if sys.argv[1:] else (50,100,200,400,1000)):
                print(json.dumps(measure(n,server)),flush=True)
        finally:
            server.store.db.close()
