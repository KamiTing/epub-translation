"""Two synthetic chapters; saved final checkpoint, no remote model calls."""
import sys,json
from unittest.mock import patch
from test_book_pipeline import PipelineTests,Store,server,flow,review_provider
t=PipelineTests();t.setUp();t.store.db.close();t.store=Store(sys.argv[1]);server.store=t.store;flow.recover(t.store)
from understanding_fixture import fixture
import understanding
t.bid=t.store.import_book(fixture(),'ja','source');t.chapters=[c['id'] for c in understanding.chapter_index(t.store,t.bid) if c['title'] in ('出発','真相')]
t.profiles={'translation':{'backend':'chat','model':'small','base_url':'http://127.0.0.1:1234/v1','local_only':False,'conversion_policy':'taiwan_phrases'},'understanding':{'backend':'chat','model':'long','base_url':'http://127.0.0.1:1234/v1','local_only':False,'max_source_chars':80000,'input_presentation':'markdown','instruction_role':'system','term_analysis':True}}
def execute(run,row,profiles):
 result=server.pipeline_execute(run,row,profiles)
 if row['chapter']==t.chapters[-1] and row['stage']=='recheck':flow.action(t.store,run['id'],'pause')
 return result
with patch.object(server,'translate_api',side_effect=t.initial),patch.object(review_provider,'api_call',side_effect=t.model):
 id=flow.create(t.store,t.bid,t.profiles,t.chapters);flow.launch(t.store,id,t.profiles,execute);r=t.wait(id)
assert r['state']=='paused' and r['chapters'][-1]['stage']=='apply'
print(json.dumps({'book':t.bid,'profiles':t.profiles,'run':id}))
t.tearDown()
