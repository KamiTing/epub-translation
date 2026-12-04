"""Versioned reply classification; input presentation never selects a validator."""
import json

V2='''本工作使用 review_output.v2，覆蓋前述最終 JSON 的外形。最終輸出 {"kind":"final","lookup":null,"result":{overview,chapters,relationships,uncertainties,term_decisions,candidate_coverage,issues,expand_check}}。context_contract 的 terms 改成 term_decisions，不另輸出 terms。每個候選都要回覆一項 {candidate_id,candidate_version:1,decision,reason,term}；decision 為 propose_term、common_usage、defer，reason 簡短說明，term 在 propose_term 時必須是 context_contract 所要求的完整詞條物件（含 unit_id/source/target/category/aliases/evidence/reason/importance），其他決策時為 null。候選來源與暫定譯名可能錯誤，頻率只供參考，普通詞不能因高頻直接入表。可提出清單外的新專名，candidate_id=null，仍必須回查原文並提供完整 term。candidate_coverage={reviewed_ids:已判斷候選ID陣列,deferred_ids:待確認ID陣列,needs_more_candidates:布林}；兩陣列不重複且合計等於本輪提供的候選。沒有候選也可為空。Codex 用 epub_term_occurrences(request_id,candidate_id,offset=0) 回查用例，或既有原文工具；提交時只能提交 kind=final。相容 API 如需回查，回傳 {"kind":"lookup","lookup":{"type":"term_occurrences","candidate_id":"...","offset":0},"result":null}，也可 type=source 並附 unit_id/offset 或 type=search 並附 query。回查與最終結果不可同時非 null。'''

def contract(snapshot,base):return base+'\n'+V2 if snapshot.get('output_contract_version')=='review_output.v2' else base

def classify(value,snapshot):
    if snapshot.get('output_contract_version')!='review_output.v2':return None
    if not isinstance(value,dict) or set(value)!={'kind','lookup','result'}:raise ValueError('v2 回覆必須是 kind/lookup/result')
    if value['kind']=='final' and value['lookup'] is None and isinstance(value['result'],dict):return ('final',value['result'])
    if value['kind']!='lookup' or value['result'] is not None or not isinstance(value['lookup'],dict):raise ValueError('v2 回查與最終結果不可混用')
    r=value['lookup'];typ=r.get('type');keys={'source':{'type','unit_id','offset'},'search':{'type','query'},'term_occurrences':{'type','candidate_id','offset'}}
    if typ not in keys or set(r)!=keys[typ]:raise ValueError('不支援的回查參數')
    return ('lookup',r)

def final_value(value,snapshot):
    classified=classify(value,snapshot)
    if not classified:return value,None
    if classified[0]!='final':raise ValueError('提交只接受最終結果')
    result=dict(classified[1]);expected={'overview','chapters','relationships','uncertainties','term_decisions','candidate_coverage','issues','expand_check'}
    if set(result)!=expected:raise ValueError('v2 最終結果欄位不符')
    decisions=result.pop('term_decisions');coverage=result.pop('candidate_coverage')
    if not isinstance(decisions,list) or len(decisions)>60:raise ValueError('詞語決策最多 60 項')
    candidates={c['id']:c for c in snapshot['term_candidates']['items']};seen=set();reviewed=set();deferred=set();terms=[]
    for d in decisions:
        if not isinstance(d,dict) or set(d)!={'candidate_id','candidate_version','decision','reason','term'}:raise ValueError('詞語決策欄位不符')
        cid=d['candidate_id'];decision=d['decision']
        if not isinstance(d['reason'],str) or not 1<=len(d['reason'])<=1000:raise ValueError('請提供詞語判斷理由')
        if type(d['candidate_version']) is not int or d['candidate_version']!=1:raise ValueError('候選版本不符')
        if cid is not None:
            if not isinstance(cid,str) or cid not in candidates or cid in seen:raise ValueError('候選未知或重複')
            seen.add(cid)
        if decision=='propose_term':
            term=d['term']
            if not isinstance(term,dict) or (cid is not None and term.get('source')!=candidates[cid]['source']):raise ValueError('候選原表記不符')
            terms.append(term)
        elif decision in ('common_usage','defer'):
            if d['term'] is not None or cid is None:raise ValueError('非詞條提案不應附 term')
        else:raise ValueError('不支援的詞語決策')
        if cid is not None:(deferred if decision=='defer' else reviewed).add(cid)
    if seen!=set(candidates):raise ValueError('所有提供的候選都須判斷或明確暫緩')
    if not isinstance(coverage,dict) or set(coverage)!={'reviewed_ids','deferred_ids','needs_more_candidates'} or type(coverage['needs_more_candidates']) is not bool:raise ValueError('候選覆蓋資訊不符')
    for key,wanted in (('reviewed_ids',reviewed),('deferred_ids',deferred)):
        ids=coverage[key]
        if not isinstance(ids,list) or any(not isinstance(i,str) for i in ids) or len(ids)!=len(set(ids)) or set(ids)!=wanted:raise ValueError('候選覆蓋資訊不符')
    if snapshot['term_candidates']['omitted'] or snapshot['term_candidates']['scan_truncated']:coverage['needs_more_candidates']=True
    result['terms']=terms
    return result,{'decisions':decisions,'coverage':coverage}
