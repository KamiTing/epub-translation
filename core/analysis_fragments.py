"""Plan and reconcile disjoint ranges of one versioned EPUB unit."""
import copy
import chapter_review,person_context,scene_analysis
from input_integrity import InputBlocked
from store import Conflict

KEYS=('source_cp','draft_cp','editable_cp')
FIELDS=('source_text','translation','editable_translation')

def packets(isolated,uid,config,*,bisect_range=None):
    original=chapter_review.units(isolated)[uid]
    spans=isolated['_sources'][uid].get('part_alignment',{}).get('spans',[])
    ends=[0,0,0]
    for span in spans:
        for i,key in enumerate(KEYS):
            a,b=span[key]
            if a!=ends[i] or not a<=b<=len(original[FIELDS[i]]):raise Conflict('原譯文對齊表位置不連續')
            ends[i]=b
    if not spans or ends!=[len(original[k]) for k in FIELDS]:raise InputBlocked('單一區塊超過預算且缺少可驗證的原譯文對齊')
    from analysis_windows import fit_optional
    edges=scene_analysis.aligned_edges(isolated['_sources'][uid])
    def boundary(first,stop,preferred):
        # Prefer a proved scene break. Otherwise stay close to the original
        # cut without breaking a question/answer or a speech attribution.
        safe=[i for i in range(first+1,stop+1) if edges.get(i,('',0))[0]]
        if safe:
            return min(safe,key=lambda i:abs(i-preferred))
        return min(range(max(first+1,preferred-4),min(stop,preferred+4)+1),
                   key=lambda i:(edges.get(i,('',0))[1],abs(i-preferred)))
    def build(first,last):
        packet=copy.deepcopy(isolated);unit=chapter_review.units(packet)[uid]
        ranges={k:[spans[first][k][0],spans[last][k][1]] for k in KEYS}
        for key,field in zip(KEYS,FIELDS):
            a,b=ranges[key];unit[field]=original[field][a:b]
        unit.pop('draft_signals',None);unit.pop('name_consistency_context',None)
        source=packet['_sources'][uid]
        packet['_sources']={uid:{'source_sha256':source['source_sha256'],'text':unit['source_text']}}
        packet['_analysis_fragment']={'unit':uid,**ranges}
        packet['analysis_window']['fragment']={'source_cp':ranges['source_cp'],'instruction':'本次只負責所列片段。證據字元位置從本片段開頭算起，修正僅限本片段。'}
        packet['automatic_flags']=[]
        packet['_occurrence_choices']=[r for r in isolated.get('_occurrence_choices',[]) if r['unit_id']==uid and ranges['source_cp'][0]<=r['start_cp'] and r['end_cp']<=ranges['source_cp'][1]]
        # Keep the full unit decision basis for the host's compare-and-save check.
        packet['_fragment_choices_basis']=isolated.get('_occurrence_choices',[])
        scene_analysis.project(packet)
        person_context.attach(None,None,packet,'understand')
        return packet
    if bisect_range is not None:
        selected = [i for i, span in enumerate(spans)
                    if all(bisect_range[k][0] <= span[k][0] and span[k][1] <= bisect_range[k][1] for k in KEYS)]
        if len(selected) < 2:
            return []
        first, last = selected[0], selected[-1]
        if any([spans[first][k][0], spans[last][k][1]] != list(bisect_range[k]) for k in KEYS):
            raise Conflict('重新分片的範圍與原工作不符')
        middle = boundary(first,last,selected[len(selected)//2])
        return [build(first,middle-1),build(middle,last)]
    result=[];first=0
    while first<len(spans):
        lo=first;hi=len(spans)-1;best=None
        while lo<=hi:
            mid=(lo+hi)//2;packet=fit_optional(build(first,mid),config)
            if packet is not None:best=(mid,packet);lo=mid+1
            else:hi=mid-1
        if best is None:raise InputBlocked('單一已對齊片段仍超過預算，保留現稿')
        if best[0]+1<len(spans):
            cut=boundary(first,best[0]+1,best[0]+1)
            if cut<=best[0]:
                smaller=fit_optional(build(first,cut-1),config)
                if smaller is not None:
                    best=cut-1,smaller
        result.append(best[1]);first=best[0]+1
    return result

def collapse(parent,windows):
    by_unit={};whole=[]
    for packet,result in windows:
        fragment=packet.get('_analysis_fragment')
        if fragment:by_unit.setdefault(fragment['unit'],[]).append((fragment,packet,result))
        else:whole.append((packet,result))
    for uid,pieces in by_unit.items():
        original=chapter_review.units(parent)[uid];ends=[0,0,0];texts=[];patches=[];positions=[]
        for fragment,packet,result in sorted(pieces,key=lambda p:p[0]['editable_cp']):
            unit=chapter_review.units(packet)[uid]
            for i,(key,field) in enumerate(zip(KEYS,FIELDS)):
                a,b=fragment[key]
                if a!=ends[i] or original[field][a:b]!=unit[field]:raise Conflict('片段內容或涵蓋位置已變更')
                ends[i]=b
            candidates=result['candidates']
            if len(candidates)>1 or any(c['unit_id']!=uid for c in candidates):raise Conflict('片段候選不屬於此位置')
            texts.append(candidates[0]['text'] if candidates else unit['editable_translation'])
            if candidates:
                import local_repair
                for patch in candidates[0]['finding']['patches']:
                    start,_=local_repair.locate(unit['editable_translation'],patch['before'],patch,single_line=False)
                    pos=fragment['editable_cp'][0]+start
                    positions.append(pos)
                    if any(k in patch for k in ('start_cp','end_cp','occurrence')):
                        patch=dict(patch,start_cp=pos,end_cp=pos+len(patch['before']))
                        patch.pop('occurrence',None)
                    patches.append(patch)
        if ends!=[len(original[k]) for k in FIELDS]:raise InputBlocked('片段涵蓋不完整，不能合併')
        from analysis_windows import scope
        candidates=[]
        if patches:
            candidates=[{'unit_id':uid,'text':''.join(texts),'finding':{'unit_id':uid,'kind':'語意','before':patches[0]['before'],'evidence':patches[0]['evidence'],'instruction':'依原文片段核對修正','patches':patches}}]
        whole.append((scope(parent,[uid],include_neighbors=False),{'candidates':candidates}))
        if candidates:candidates[0]['patch_positions']=positions
    return whole
