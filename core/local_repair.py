"""Server enforced span edits. Unrelated prose is never regenerated."""
import difflib,re
from store import Conflict
from selection import TOKEN


def locate(text, quote, where=None, *, single_line=True):
    """Resolve a verbatim quote against its original Unicode text.

    An explicit occurrence is 1-based and includes overlapping matches.
    Code-point ranges are half open. Never search for a nearby replacement.
    """
    if isinstance(where,dict) and where.get('insertion') and quote=='':
        from translation_coverage import anchor
        return anchor(text,where['insertion'])
    if not isinstance(quote, str) or not quote.strip():
        raise Conflict('請指定要修正的原句')
    if where is None:
        where = {}
    if not isinstance(where, dict):
        raise Conflict('請重新指定修正位置')
    explicit = 'start_cp' in where or 'end_cp' in where
    occurrence = where.get('occurrence')
    if explicit:
        a, b = where.get('start_cp'), where.get('end_cp')
        if (type(a) is not int or type(b) is not int or not 0 <= a < b <= len(text)
                or text[a:b] != quote):
            raise Conflict('位置與目前稿件的引句不同，請重新框選')
    if 'occurrence' in where:
        if type(occurrence) is not int or not 1 <= occurrence <= len(text):
            raise Conflict('引句的出現次序無效')
        offset = -1
        for _ in range(occurrence):
            offset = text.find(quote, offset + 1)
            if offset < 0:
                raise Conflict('稿件沒有指定的第幾處引句，請重新框選')
        if explicit and offset != a:
            raise Conflict('引句位置與次序不符')
        a, b = offset, offset + len(quote)
    elif not explicit:
        a = text.find(quote)
        if a < 0 or text.find(quote, a + 1) >= 0:
            raise Conflict('引句未找到或出現多次，請框選要修正的那一處')
        b = a + len(quote)
    if single_line and ('\n' in quote or '\r' in quote):
        raise Conflict('請在同一段內選取修正文字')
    if ('[[' in quote or ']]' in quote or
            any(a < m.end() and b > m.start() for m in TOKEN.finditer(text))):
        raise Conflict('請選取不跨格式標記的局部文字')
    return a, b


def ranges(text, quotes):
    out = sorted(locate(text, q.get('before'), q) if isinstance(q,dict) else locate(text,q)
                 for q in quotes)
    if not out:
        raise Conflict('沒有可修正的文字範圍')
    if any(a[1] > b[0] for a, b in zip(out, out[1:])):
        raise Conflict('修正範圍不可重疊')
    return out


def bind(text, spans):
    """Freeze a set of locations before asking the repair model for text."""
    from reuse_evidence import fingerprint
    ranges(text, spans)
    for s in spans:
        if s.get('insertion') and any(k in s and s[k]!=s['insertion']['at'] for k in ('start_cp','end_cp')):
            raise Conflict('缺句插入位置已變動')
    version = fingerprint(text)
    result = []
    for span in spans:
        a,b = locate(text,span['before'],span)
        result.append(dict(span,start_cp=a,end_cp=b,span_id=fingerprint([version,a,b])[:16]))
    return result


def apply(text, spans, replacements):
    """Only the host writes the immutable slices. The second model cannot move them."""
    if not isinstance(replacements,list) or len(replacements)!=len(spans):
        raise ValueError('局部替換必須涵蓋所有指定片段')
    expected = bind(text, spans)
    for supplied, bound in zip(spans,expected):
        if supplied.get('span_id',bound['span_id'])!=bound['span_id']:
            raise Conflict('局部修正已改版，沒有套用')
    changes = {}
    for r in replacements:
        if not isinstance(r,dict) or set(r) not in ({'before','after'},{'span_id','before','after'}):
            raise ValueError('局部替換欄位錯誤，禁止修改位置')
        matches = [p for p in expected if p['before']==r['before']
                   and ('span_id' not in r or p['span_id']==r['span_id'])]
        if len(matches)!=1 or matches[0]['span_id'] in changes:
            raise ValueError('局部替換缺漏、重複或越界')
        rule=matches[0]
        # Old replies did not echo a span ID. A unique original quote still
        # identifies exactly one slice, never an arbitrary repeated name.
        if 'span_id' not in r and text.find(r['before'])!=text.rfind(r['before']):
            raise ValueError('重複引句須依指定 span_id 修正')
        after=r['after']
        if (not isinstance(after,str) or not after.strip() or len(after)>8000
                or any(x in after for x in ('[[',']]','\r','\n'))):
            raise ValueError('替換文字不得空白、改動格式或換行')
        changes[rule['span_id']]=(rule['start_cp'],rule['end_cp'],after)
    edits=sorted(changes.values())
    proposed=text
    for a,b,new in reversed(edits):
        proposed=proposed[:a]+new+proposed[b:]
    if TOKEN.findall(text)!=TOKEN.findall(proposed):
        raise Conflict('局部修改會改變原書格式')
    return proposed,edits


def validate(base,candidate,quotes):
    allowed=ranges(base,quotes)
    return validate_ranges(base,candidate,allowed)


def validate_ranges(base,candidate,allowed):
    # SequenceMatcher can align a replacement with the wrong occurrence.
    # A single immutable selection has exact left and right boundaries.
    if len(allowed)==1:
        a,b=allowed[0]
        if not (0<=a<b<=len(base) and len(candidate)>=a+len(base)-b and
                candidate.startswith(base[:a]) and candidate.endswith(base[b:])):
            raise Conflict('模型改動局部修正範圍外的文字，候選未保存')
        if (TOKEN.findall(base)!=TOKEN.findall(candidate) or
                re.findall(r'\r\n|\r|\n',base)!=re.findall(r'\r\n|\r|\n',candidate)):
            raise Conflict('局部修正不得改動格式或換行')
        return candidate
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


def read_window(whole, key):
    """Separate the single writable unit from its frozen, read-only source budget."""
    import check_windows
    snap = check_windows.repair_input(whole, key)
    # The extra neighbors can only be obtained through a lookup. Do not
    # materialize additional translations, future reveals or another scene.
    center = whole['_scene_index'][key]['position']
    nearby = {uid for uid, row in whole['_scene_index'].items()
              if whole['_check_zones'][uid] == whole['_check_zones'][key]
              and abs(row['position']-center) <= 2}
    visible = set(snap['_scene_read']) | nearby
    for fact in snap.get('scene_context', {}).get('confirmed_facts', []):
        visible.update(q['unit_id'] for q in fact['evidence'])
    # The extra context below remains read-only even for repeated phrases.
    snap['_sources'] = {k:v for k,v in snap['_sources'].items() if k in visible}
    snap['_scene_read'] = list(snap['_sources'])
    snap['window_scope'].update(lookup_ids=snap['_scene_read'],target_unit_ids=[key],
        coverage='只可處理指定區塊。前後文、反證與補讀原文均唯讀，不得修改其他位置。')
    snap['_window_basis'] = {k:v for k,v in whole['_check_anchors'].items() if k in visible}
    snap['_reused_units'] = {k:v for k,v in snap.get('_reused_units',{}).items() if k in visible}
    snap['_scene_index'] = {k:v for k,v in snap.get('_scene_index',{}).items() if k in visible}
    snap['lookup_limit'] = min(snap.get('lookup_limit',20000),20000)
    snap['max_lookup_calls'] = min(snap.get('max_lookup_calls',6),6)
    return snap


def edit_view(context, phase):
    """The repair model receives the approved ranges, never an editable document."""
    if phase != 'repair':
        return context
    result = {k:context[k] for k in ('unit_id','current_translation','spans','name_context') if k in context}
    result['read_only'] = '只回傳指定 span_id 的新文字。原文及現稿只供閱讀，不得重指定位置或修改其他同名處。'
    return result


CONTRACT = ('只修正 repair_spec.issues 指定位置。start_cp、end_cp 是 current_translation 從 0 起算、結尾不含的 Unicode 字元位置。'
            '只提交 JSON {"replacements":[{"span_id":"照抄指定識別碼","before":"照抄指定原句","after":"替換片段"}]}。'
            '每項恰好一筆，不重指定位置、不變更格式或換行，不提交整段。完整候選由程式在原位組合。')


def merge_review(snapshot, text):
    import json
    spec = snapshot['repair_spec']
    base = snapshot['current_translation']
    if spec.get('contract') != 'span_repair.v1':
        return validate(base, text, spec['issues'])
    try:
        value = json.loads(text)
    except (ValueError, TypeError):
        raise ValueError('局部修正須提交 replacements 片段，原稿未變更') from None
    if (not isinstance(value, dict) or set(value) != {'replacements'}
            or not isinstance(value['replacements'], list)
            or any(not isinstance(r, dict) or 'span_id' not in r for r in value['replacements'])):
        raise ValueError('局部修正須依指定片段提交，不能重寫整段')
    return apply(base, spec['issues'], value['replacements'])[0]


def sealed_decision(raw, receipt, attempt, step, basis):
    """A historical read and an adoption must agree on the exact saved step."""
    import json
    from reuse_evidence import fingerprint
    if not raw or not receipt:
        raise Conflict('局部修正缺少回執，未套用')
    decision, receipt = json.loads(raw), json.loads(receipt)
    ref = dict(attempt=attempt, step=step, local_version='span_repair.v1', basis=basis)
    if (not receipt.get('saved') or receipt.get('resolution') != ref
            or receipt.get('local_decision') != fingerprint([ref, decision])):
        raise Conflict('局部修正回執與稿件不一致，未套用')
    return decision


def verify_saved(store, attempt, context, result, stages, *, generation=0):
    """Reconstruct the authorized candidate from sealed receipts before adoption."""
    n = result.get('round')
    if type(n) is not int or n < 1:
        raise Conflict('缺少局部修正輪次，未套用')
    base = context['current_translation']
    import repair_routing,repair_policy,repair_scope,repair_decisions,understanding
    import repair_integrity,repair_merge
    basis = repair_routing.basis(context)
    prefix = repair_policy.prefix(generation)
    version = store.db.execute("""SELECT json_extract(plan,'$.scope_version')
        FROM machine_resolution_attempts WHERE id=?""",(attempt,)).fetchone()
    scoped = version and version[0] == repair_decisions.VERSION
    unit = store.unit(context['unit_id']) if scoped else None

    def sealed(phase, number=n):
        step = prefix + phase + str(number)
        row = store.db.execute("""SELECT s.result,r.receipt FROM machine_resolution_steps s
            JOIN requests r ON r.job=s.job WHERE s.attempt=? AND s.step=?
            AND r.receipt IS NOT NULL ORDER BY r.rowid DESC LIMIT 1""", (attempt,step)).fetchone()
        if not row:
            raise Conflict('局部修正缺少回執，未套用')
        return sealed_decision(row['result'],row['receipt'],attempt,step,basis)

    direct = context.get('_direct') if n==1 else None
    if direct and direct.get('route') not in ('span','term'):
        raise Conflict('不能採用仍待定位的局部修正')
    retry = None
    if scoped and n==2 and not store.db.execute(
            "SELECT 1 FROM machine_resolution_steps WHERE attempt=? AND step=?",
            (attempt,prefix+'judge2')).fetchone():
        # Partial retry: no new judging step. Derive the frozen subset again
        # from round one, never from untrusted round-two replacement fields.
        import machine_resolution
        judged = sealed('judge',1)
        spans, first_edits = repair_integrity.merged(unit,context,judged,sealed('repair',1)['replacements'])
        first, changes = apply(base,spans,first_edits)
        scope = repair_scope.project(dict(context,authorized_spans=spans,
            verified_edits=changes,proposed_translation=first),understanding.plain(unit))
        checks = {}
        for stage in stages:
            vote = sealed('verify' if stage=='audit' else 'verify_recheck',1)
            machine_resolution.require_version(vote,stage,context['unit_id'],first,unit['source_sha256'])
            checks[stage] = vote
        retry = repair_decisions.retry(repair_decisions.group_results(scope,checks,stages),spans)
        if not retry:
            raise Conflict('無法對回第一輪的逐處核對，未套用')
    else:
        judged = dict(direct,decision='repair') if direct else sealed('judge')
    action = judged['decision']
    if action not in ('keep','candidate','repair') or result['decision'] != action:
        raise Conflict('局部判定已變更，未套用')
    if action=='keep' and repair_merge.keep_conflicts(context):
        raise Conflict('保留現稿會遺漏候選補正，未套用')
    candidate = base if action == 'keep' else context.get('candidate')
    edits = []
    if action == 'repair':
        origin = direct if direct and direct['route']=='term' else sealed('repair')
        if retry:
            origin = repair_decisions.combine(base,retry,origin)
            if context.get('merge_plan') and repair_merge.lost_on_retry(context,spans,origin['replacements']):
                raise Conflict('第二輪缺少候選補正，未套用')
            updates=origin['replacements']
        elif scoped:
            spans, updates = repair_integrity.merged(unit,context,judged,origin['replacements'])
        else:
            spans, updates = judged['spans'], origin['replacements']
        candidate, replacements = apply(base, spans, updates)
        if scoped:
            scope = repair_scope.project(dict(context,authorized_spans=spans,
                verified_edits=replacements,proposed_translation=candidate),understanding.plain(unit))
        edits = [dict(start_cp=a,end_cp=b,before=base[a:b],after=t) for a,b,t in replacements]
    if result['text'] != candidate or result.get('edits',[]) != edits:
        raise Conflict('局部修正和指定位置不一致，未套用')
    for stage in stages:
        vote = sealed('verify' if stage=='audit' else 'verify_recheck')
        if vote != result.get('checks',{}).get(stage):
            raise Conflict('局部修正與已保存的驗證不一致，未套用')
        if scoped and action=='repair':
            repair_decisions.checked(scope,vote)
    repair_integrity.require_complete(unit,context,candidate,result.get('checks',{}),stages)
