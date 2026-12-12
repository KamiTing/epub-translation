"""Local-only canary. No book writes or cloud fallback. Official Q8 weights required."""
import pathlib,sys,json,sqlite3,urllib.request,time,re
ROOT=pathlib.Path(__file__).resolve().parents[1];OUT=ROOT.parent;sys.path.insert(0,str(ROOT/'core'))
import providers,epub,draft_signals
from understanding import plain
MODEL='hf.co/SakanaAI/TinySwallow-1.5B-Instruct-GGUF:Q8_0';ALIAS='epub-tinyswallow-test:q8'
def api(route,body=None):
 req=urllib.request.Request('http://127.0.0.1:11434'+route,data=json.dumps(body).encode() if body is not None else None,headers={'Content-Type':'application/json'})
 with urllib.request.build_opener(urllib.request.ProxyHandler({})).open(req,timeout=180) as r:return json.load(r)
report={'model':MODEL,'alias':ALIAS,'remote_inference_calls':0,'tests':[],'started':time.time()}
def save(): (OUT/'tinyswallow-local-test.json').write_text(json.dumps(report,ensure_ascii=False,indent=2),encoding='utf8')
def call(label,messages,format=None):
 body={'model':ALIAS,'messages':messages,'stream':False,'keep_alive':'5m','options':{'num_ctx':8192,'num_predict':4096,'temperature':0,'seed':42}}
 if format:body['format']=format
 t=time.perf_counter();r=api('/api/chat',body);text=r['message']['content'];record={'label':label,'seconds':time.perf_counter()-t,'load_seconds':r.get('load_duration',0)/1e9,'input_tokens':r.get('prompt_eval_count'),'output_tokens':r.get('eval_count'),'eval_seconds':r.get('eval_duration',0)/1e9,'done_reason':r.get('done_reason'),'output':text};report['tests'].append(record);save();print(json.dumps({k:v for k,v in record.items() if k!='output'}),flush=True);return record
api('/api/create',{'model':ALIAS,'from':MODEL,'parameters':{'num_ctx':8192,'num_predict':4096,'temperature':0,'seed':42},'stream':False})
show=api('/api/show',{'model':ALIAS});report['model_details']=show.get('details');report['parameters']=show.get('parameters');report['ollama']=api('/api/version')
call('synthetic_translation',[{'role':'user','content':'次の日本語を台湾で使う繁体字中国語に翻訳してください。翻訳だけを出力してください。\nミナは春人の妹だった。彼女は「兄さん」と呼んだ。'}])
base=json.loads((OUT/'live-model-luna-first-attempt.json').read_text(encoding='utf8'));db=sqlite3.connect(pathlib.Path(base['data'],'library.sqlite').as_uri()+'?mode=ro',uri=True);db.row_factory=sqlite3.Row
rows=db.execute('SELECT r.snapshot,u.data,u.ordinal FROM requests r JOIN units u ON r.unit=u.id WHERE r.job=? ORDER BY u.ordinal',(base['stages'][0]['job']['id'],)).fetchall()
# Medium dialogue, longest ruby/name-rich unit, and the previous failed unit.
for index in (1,2,5):
 row=rows[index];assignment=json.loads(row['snapshot']);unit=json.loads(row['data']);record=call('existing_contract_'+str(row['ordinal']+1),[{'role':'user','content':providers.prompt(assignment)}]);record['source_chars']=len(plain(unit));record['ordinal']=row['ordinal'];record['source']=plain(unit)
 try:
  text,signals=draft_signals.parse(record['output'],unit);epub.validate_text(unit,text);record['format_valid']=True;record['signals_reported']=signals['reported']
 except Exception as e:record['format_valid']=False;record['validation_error']=str(e)
 save()
 # Strip structural burden for an independent language-capability check.
 simple=call('plain_translation_'+str(row['ordinal']+1),[{'role':'system','content':'あなたは日本語から台湾の繁体字中国語への小説翻訳者です。原文の人物関係、呼び方、話し方、事実を保ち、省略や追加をしないでください。翻訳文のみを出力してください。'},{'role':'user','content':plain(unit)}]);simple['source']=plain(unit);simple['source_chars']=len(simple['source']);save()
source='春人は星霧の都を出発した。賢者レイは春人の師だった。レイは「夜の支配者」と呼ばれるが、人間であり魔獣ではない。春人は普通の図書館で地図を借り、薬草を袋に入れた。星詠みの欠片は王都の封印を解く唯一の鍵だった。'
schema={'type':'object','properties':{'terms':{'type':'array','items':{'type':'object','properties':{'source':{'type':'string'},'kind':{'type':'string'},'evidence':{'type':'string'}},'required':['source','kind','evidence'],'additionalProperties':False}}},'required':['terms'],'additionalProperties':False}
r=call('term_extraction',[{'role':'user','content':'次の小説から重要な人物、固有地名、固有アイテムだけを抽出。図書館、地図、薬草、袋のような一般語は除外。sourceは原文の表記、kindは人物/地名/物品/称号、evidenceは原文の連続引用。JSON {"terms":[]} のみ。\n'+source}],schema)
try:
 terms=json.loads(r['output'])['terms'];r['evidence_valid']=all(t['source'] in t['evidence'] and t['evidence'] in source for t in terms);r['generic_false_positives']=[t['source'] for t in terms if t['source'] in ['図書館','地図','薬草','袋']];r['expected_found']=[x for x in ['春人','星霧の都','レイ','夜の支配者','星詠みの欠片'] if any(t['source']==x for t in terms)]
except Exception as e:r['parse_error']=str(e)
report['gpu']=api('/api/ps');report['finished']=time.time();save();db.close();print('Local canary finished',flush=True)
