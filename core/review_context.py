"""One immutable, explicit public context for both model presentations."""
import hashlib,json

FIELDS={'human_checked_context','task','mode','source_language','target_language','draft_chapters','terms','book_guidance','automatic_flags','sample','lookup_limit','max_lookup_calls'}
CONTROL={'output_contract','context_contract','data_contract_version','output_contract_version','input_presentation','transport_version','_glossary','_book','_render','_candidate_occurrences'}

def canonical(value):return json.dumps(value,ensure_ascii=False,sort_keys=True,separators=(',',':'))
def digest(value):return hashlib.sha256(canonical(value).encode('utf8')).hexdigest()

def build_context(snapshot):
    unknown=set(snapshot)-FIELDS-CONTROL-{'_sources','term_candidates'}
    if unknown:raise ValueError('未定義的核對資料欄位：'+','.join(sorted(unknown)))
    blocks=[]
    def add(kind,path,payload,source=None):
        row={'id':'b'+str(len(blocks)),'kind':kind,'path':path,'payload':payload}
        if source:row['source']=source
        blocks.append(row)
    for key in sorted(FIELDS-{'draft_chapters'}):
        if key in snapshot:add('metadata',[key],snapshot[key])
    for ci,c in enumerate(snapshot['draft_chapters']):
        add('chapter',['draft_chapters',ci],{k:v for k,v in c.items() if k!='units'})
        for ui,u in enumerate(c['units']):
            p=['draft_chapters',ci,'units',ui]
            add('unit',p,{k:v for k,v in u.items() if k not in ('translation','source_text')})
            add('draft',p+['translation'],u['translation'])
            if 'source_text' in u:add('source',p+['source_text'],u['source_text'],{'unit_id':u['unit_id'],'source_sha256':snapshot['_sources'][u['unit_id']]['source_sha256']})
    if 'term_candidates' in snapshot:add('candidates',['term_candidates'],snapshot['term_candidates'])
    return {'blocks':blocks,'semantic_hash':digest(blocks)}
