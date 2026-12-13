"""Offline release measurements. No books, model endpoints or system settings."""
from collections import Counter
import io
import json
from pathlib import Path
import statistics
import sys
import tempfile
import time
from unittest.mock import patch
import zipfile

sys.path.insert(0,str(Path(__file__).resolve().parents[1]/'core'))
import epub
import manuscript
import progress_benchmark as progress
import review_state
from store import Store, Conflict
import test_reference_examples as examples
import test_reader_images as pictures


def rebuild(size,selected,terms):
    """A single edited paragraph. Count SQL once, then time five untraced edits."""
    with tempfile.TemporaryDirectory() as root:
        s=Store(root)
        peer=Store(root)
        try:
            progress.seed(s,'a',n=2001,size=size)
            for i in range(terms):
                s.save_term('a',dict(source=f'旅人第{i}号',kind='人物',target=f'旅人第{i}號'))
            assert len(s.terms('a'))==terms
            if selected:
                with peer.db:
                    peer.db.execute("INSERT INTO revisions SELECT 'r'||id,id,'請開窗。','初譯',?,null FROM units WHERE book='a'",(time.time(),))
                    peer.db.execute("UPDATE units SET selected='r'||id,version=version+1 WHERE book='a'")
            previous=review_state.projection(s,'a')
            counts=Counter()
            def trace(q):
                counts['sql']+=1
                if 'term_name_forms' in q:
                    counts['forms']+=1
            samples=[]
            key='a'+f'{99:031x}'
            for i in range(6):
                with peer.db:
                    if selected:
                        rid=f'version{i}'
                        peer.db.execute('INSERT INTO revisions VALUES(?,?,?,?,?,?)',(rid,key,f'請開窗。{i}','人工',time.time(),None))
                        peer.db.execute('UPDATE units SET selected=?,version=version+1 WHERE id=?',(rid,key))
                    else:
                        peer.db.execute('UPDATE units SET locked=1-locked WHERE id=?',(key,))
                if i==0:
                    s.db.set_trace_callback(trace)
                start=time.perf_counter()
                current=review_state.projection(s,'a')
                elapsed=(time.perf_counter()-start)*1000
                if i==0:
                    s.db.set_trace_callback(None)
                else:
                    samples.append(elapsed)
                assert current is not previous and current is review_state.projection(s,'a')
                assert current['missing']==(0 if selected else 2001)
                previous=current
            return dict(chapter_size=size,selected=selected,terms=terms,sql=counts['sql'],forms_queries=counts['forms'],
                        ms_median=round(statistics.median(samples),3),samples_ms=[round(n,3) for n in samples])
        finally:
            peer.db.close()
            s.db.close()


def references():
    """Count source checks in isolated snapshots and confirm revocation."""
    c=examples.Bilingual()
    results=[]
    original=manuscript.checksum
    def tally(stage,fn):
        counts=Counter()
        statements=[]
        def verify(path):
            counts[Path(path)]+=1
            return original(path)
        with patch.object(manuscript,'checksum',verify):
            c.s.db.set_trace_callback(statements.append)
            try:
                value=fn()
            finally:
                c.s.db.set_trace_callback(None)
        results.append(dict(stage=stage,reads=sum(counts.values()),total_bytes=sum(p.stat().st_size*n for p,n in counts.items()),
                            distinct_files=len(counts),times=sorted(counts.values()),sql=len(statements)))
        return value
    try:
        c.setUp()
        c.bind(c.approved,include_example=True)
        old=tally('attach',c.assignment)
        def guard():
            return examples.gate.guard(c.s,c.book,old,c.unit['id'])
        tally('example_guard',lambda:examples.refs.guard(c.s,c.book,old))
        tally('combined_guard',guard)
        c.save('enabled',dict(source=c.jp['source'],revision=1,enabled=False))
        try:
            guard()
        except Conflict:
            pass
        else:
            raise AssertionError('revoked source still allowed')
        new=c.assignment()
        assert old['prior_examples']['items'] and not new.get('prior_examples',{}).get('items')
        return dict(stages=results,blocked_after_revoke=True,before=len(old['prior_examples']['items']),after=0)
    finally:
        c.doCleanups()


def images():
    data=pictures.image_book(active=True)  # Match the original eight-entry fixture.
    with zipfile.ZipFile(io.BytesIO(data)) as z:
        count=len(z.infolist())
        unpacked=sum(n.file_size for n in z.infolist())
    results=[]
    opener=zipfile.ZipFile.open
    def record(z,name,*args,**kwargs):
        stream=opener(z,name,*args,**kwargs)
        names.append(stream.name)
        read=stream.read
        def counter(*a,**kw):
            part=read(*a,**kw)
            sizes.append(len(part))
            return part
        stream.read=counter
        return stream
    epub._image_indexes.clear()
    for run in (1,2):
        names,sizes=[],[]
        with patch.object(zipfile.ZipFile,'open',record):
            url=pictures.reader.image_data(data,'OEBPS/images/picture.png')['data_url']
        assert url=='data:image/png;base64,'+pictures.base64.b64encode(pictures.PNG).decode()
        results.append(dict(run=run,entries=count,unpacked=unpacked,picture_bytes=len(pictures.PNG),
                            opens=len(names),unique=len(set(names)),payload=sum(sizes)))
    return results


if __name__=='__main__':
    cases=[rebuild(size,selected,terms) for selected,terms in ((False,0),(True,0),(True,50)) for size in (100,2001)]
    print(json.dumps(dict(rebuild=cases,progress=progress.measure(),references=references(),images=images()),indent=2))
