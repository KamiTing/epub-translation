"""Synthetic GUI fixture only; no model calls or user library writes."""
import sys,pathlib,time,json
sys.path.insert(0,str(pathlib.Path(__file__).resolve().parent.parent/'core'))
import server,chapter_review as review,understanding
from store import Store,uid,dumps
from understanding_fixture import fixture
s=Store(sys.argv[1]);server.store=s;bid=s.import_book(fixture(),'ja','source')
chapters=[c['id'] for c in understanding.chapter_index(s,bid) if c['title']=='出発']
raw=understanding.prepare(s,bid,chapters,80000,[])
for c in raw['source_chapters']:
 for row in c['units']:
  u=s.unit(row['unit_id']);s.edit(u['id'],'初稿：'+u['source_text'],u['version'])
snap=review.prepare(s,bid,chapters,80000,[],mode='combined');id=next(iter(review.units(snap)));jid,rid=uid(),uid()
v={'contract_version':'entity-relations-v2','outline':'合併校對介面測試大綱','chapters':[{'chapter':c,'summary':'測試章節摘要'} for c in chapters], 'entities':[],'aliases':[],'relations':[],'uncertainties':['測試候選，未呼叫模型'], 'patches':[{'unit_id':id,'before':'初稿：','after':'修正候選：','reason':'人工合成的介面測試差異','evidence':snap['_sources'][id]['text'][:20]}]}
for key,source in snap['_sources'].items():
 if '春人' in source['text']:
  v['entities']=[{'id':'e1','kind':'person','canonical_source':'春人','target':'春人','description':'測試人物候選','evidence':{'unit_id':key,'quote':source['text'][:500]}}];break
with s.db:
 s.db.execute('INSERT INTO jobs(id,book,config,state,total,created) VALUES(?,?,?,?,?,?)',(jid,bid,dumps({'backend':'chat','model':'synthetic-test','task':review.TASK}),'running',1,time.time()))
 s.db.execute('INSERT INTO requests VALUES(?,?,?,?,?,NULL)',(rid,jid,0,id,dumps(snap)))
server.submit(rid,dumps(v))
with s.db:s.db.execute("UPDATE jobs SET state='completed' WHERE id=?",(jid,))
s.db.close();print(json.dumps({'book':bid,'unit':id}))
