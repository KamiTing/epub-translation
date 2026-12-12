"""Server enforced span edits. Unrelated prose is never regenerated."""
import difflib,re
from store import Conflict

def ranges(text,quotes):
    out=[]
    for quote in quotes:
        if not isinstance(quote,str) or not quote.strip() or text.count(quote)!=1:
            raise Conflict('局部修正引句需在目前稿件唯一出現，請重新選取範圍')
        a=text.index(quote);b=a+len(quote)
        if '[[' in quote or ']]' in quote:raise Conflict('請選取不跨格式標記的局部文字')
        out.append((a,b))
    if not out:raise Conflict('沒有可修正的文字範圍')
    return sorted(out)

def validate(base,candidate,quotes):
    allowed=ranges(base,quotes)
    return validate_ranges(base,candidate,allowed)

def validate_ranges(base,candidate,allowed):
    for op,a,b,c,d in difflib.SequenceMatcher(None,base,candidate,autojunk=False).get_opcodes():
        if op!='equal' and not any(x<=a<=b<=y for x,y in allowed):
            raise Conflict('模型改動局部修正範圍外的文字，候選未保存')
    if re.findall(r'\r\n|\r|\n',base)!=re.findall(r'\r\n|\r|\n',candidate):raise Conflict('局部修正不得改動段落換行')
    return candidate


def term_ranges(store,u,text,spec):
    from term_forms import mappings
    from name_consistency import ledger
    sources={m['source'] for m in spec['matched_forms']}
    targets={v for s,t in mappings(spec['term']) if s in sources for v in (s,t)}
    for row in ledger(store,u['book'],u['source_text']):
        if row['source'] in sources:targets.update(row['targets'])
    if not targets:raise Conflict('無法定位譯名，請從人工驗證選取原句修正')
    matches=[(m.start(),m.end()) for m in re.finditer('|'.join(re.escape(t) for t in sorted(targets,key=len,reverse=True)),text)]
    if not matches:raise Conflict('無法定位譯名，請從人工驗證選取原句修正')
    return matches
