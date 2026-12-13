"""P3c. Lossless projections local to one independently readable request."""
import json

VERSION='check_text.v1'


def current(row, field='editable_translation'):
    """Rebuild the comparison text, never the target version, from an issued row."""
    target=row['proposed_translation']
    if row.get('same_text'):
        if row.get('changes'):
            raise ValueError('同稿不能同時有修補位置')
        return target
    if field in row:
        return row[field]
    changes=row['changes']
    if not changes:
        raise ValueError('沒有可還原的現稿')
    before=[]
    pos=old=0
    for change in changes:
        a,b=change['target_cp']
        x,y=change['current_cp']
        previous=change['before']
        if (not 0<=pos<=a<=b<=len(target) or x-old!=a-pos or y-x!=len(previous)
                or not isinstance(previous,str)):
            raise ValueError('新舊譯文位置無法對齊')
        before.extend((target[pos:a],previous))
        pos,old=b,y
    return ''.join([*before,target[pos:]])


def comparison(before, target, changes, field='editable_translation'):
    """A full replacement or unproven alignment always retains both complete texts."""
    if before==target:
        return dict(same_text=True,changes=[])
    compact=[]
    try:
        for entry in changes:
            a,b=entry['target_cp']
            if target[a:b]!=entry['after'] or entry['current_cp']==[0,len(before)]:
                raise ValueError
            compact.append({k:entry[k] for k in ('target_cp','current_cp','before')})
        if current(dict(proposed_translation=target,changes=compact),field)==before:
            return dict(changes=compact)
    except (KeyError,TypeError,ValueError,IndexError):
        pass
    return {field:before,'changes':[dict(current_cp=[0,len(before)],target_cp=[0,len(target)])]}


def repair_context(snapshot, value):
    if (snapshot.get('_text_projection')==VERSION and snapshot.get('resolution_phase')=='verify'
            and 'current_translation' in value):
        old=value['current_translation']
        result={k:v for k,v in value.items() if k!='current_translation'}
        result.update(comparison(old,result['proposed_translation'],value['changes'],'current_translation'))
        return result
    return value


def share(result):
    """Use an earlier literal in this packet only. Never transfer identities or votes."""
    known={}
    changed=False

    def intern(text,role,path):
        nonlocal changed
        if not isinstance(text,str) or len(text)<24:
            return text
        old=known.setdefault((role,text),path)
        ref={'same_as':old}
        if old==path or len(json.dumps(ref,ensure_ascii=False).encode())>=len(text.encode()):
            return text
        changed=True
        return ref

    def walk(data,role,path):
        if isinstance(data,list):
            return [walk(value,role,[*path,i]) for i,value in enumerate(data)]
        if isinstance(data,dict):
            # Only natural-language values; never IDs, versions or provenance fields.
            return {k:(intern(v,role,[*path,k]) if k in ('quote','note','rule','text','statement',
                        'description','guidance','source','target') and isinstance(v,str)
                    else walk(v,role,[*path,k])) for k,v in data.items()}
        return data

    for ci,chapter in enumerate(result['draft_chapters']):
        for ui,row in enumerate(chapter['units']):
            for key in ('source_text','proposed_translation'):
                row[key]=intern(row[key],key,['draft_chapters',ci,'units',ui,key])
    for field in ('terms','book_guidance','proofs'):
        if field in result:
            result[field]=walk(result[field],field,[field])
    if changed:
        result['content_refs']='same_as 指向本批資料的完整同文路徑，陣列從 0 起。逐項還原文字，位置、角色與判定各自獨立。'
    return result


def expand(data):
    """Test/preview decoder. References are one hop and may only resolve to literal text."""
    def resolve(value):
        if isinstance(value,dict):
            if set(value)=={'same_as'}:
                target=data
                for key in value['same_as']:
                    target=target[key]
                if not isinstance(target,str):
                    raise ValueError('同文引用未指向文字')
                return target
            return {k:resolve(v) for k,v in value.items()}
        return [resolve(x) for x in value] if isinstance(value,list) else value
    return resolve(data) if data.get('content_refs') else data
