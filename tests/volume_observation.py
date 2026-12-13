"""V01 observer for already completed web chapters. Takes no provider, performs no writes."""
from pathlib import Path
import sys

sys.path.insert(0,str(Path(__file__).resolve().parents[1]/'core'))
import volume_plan


def observe(chapters, signals, starts):
    """Only ordinal positions and enumerations leave the observer. No titles, summaries or IDs."""
    cuts = {item['at'] for item in volume_plan.candidates(chapters, signals, starts)}
    accepted = {row['at'] for row in starts}
    result = []
    for pos, (left,right) in enumerate(zip(chapters,chapters[1:]),1):
        if any(c.get('role','body')!='body' for c in (left,right)):
            continue
        end = signals.get(left['id'],{}).get('ending',('unknown',))[0]
        begin = signals.get(right['id'],{}).get('opening',('unknown',))[0]
        if end not in ('arc_closed','ongoing','cliffhanger'):
            end='unknown'
        if begin not in ('new_arc','continues'):
            begin='unknown'
        anchor=volume_plan.anchor(right)
        result.append(dict(left=pos,right=pos+1,closing=end,opening=begin,
            eligible='unknown' not in (end,begin) and anchor not in accepted,
            existing=anchor in accepted,suggested=anchor in cuts,
            decision=None,correct_boundary=None))
    return result


def summarize(rows):
    pending=[r for r in rows if not r.get('existing')]
    observed=[r for r in pending if r['eligible']]
    judged=[r for r in pending if type(r.get('correct_boundary')) is bool]
    judged_known=[r for r in judged if r['eligible']]
    suggested=[r for r in observed if r['suggested']]
    def misses(items):
        return sum(not r['suggested'] and r['correct_boundary'] for r in items) if items else None
    return dict(adjacent=len(rows),existing=len(rows)-len(pending),possible=len(pending),
                eligible=len(observed),missing_signals=len(pending)-len(observed),
                signal_coverage=len(observed)/len(pending) if pending else None,
                suggested=len(suggested),accepted=sum(r['decision']=='accept' for r in suggested),
                pending=sum(r['decision'] is None for r in suggested),
                assessed=len(judged),assessed_eligible=len(judged_known),
                false_cuts=sum(r['suggested'] and not r['correct_boundary'] for r in judged) if judged else None,
                missed_cuts=misses(judged),missed_eligible=misses(judged_known),
                missed_without_signals=misses([r for r in judged if not r['eligible']]),
                cliffhangers=sum(r['closing']=='cliffhanger' for r in pending))


def from_completed_work(store, book):
    """Call at the end of a naturally scheduled run. Existing accepted boundaries stay distinct."""
    import json
    with store.lock:
        chapters=json.loads(store.db.execute('SELECT chapters FROM books WHERE id=?',(book,)).fetchone()[0])
        if not volume_plan.source_plan(chapters)[1]:
            return []
        volumes=volume_plan.view(store,book,include_signals=False)
        return observe(chapters,volume_plan.signals(store,book),volumes)
