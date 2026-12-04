"""Independent synthetic library with disputed model decisions; no network."""
import sys,json
from unittest.mock import patch
from test_book_pipeline import PipelineTests,server,review_provider,Store,flow,understanding,fixture
t=PipelineTests();t.setUp();t.store.db.close();t.store=Store(sys.argv[1]);server.store=t.store;flow.recover(t.store)
t.bid=t.store.import_book(fixture(),'ja','source');t.chapters=[c['id'] for c in understanding.chapter_index(t.store,t.bid) if c['title'] in ('出発','真相')]
t.reject_units=True;t.uncertain_entities=True
with patch.object(server,'translate_api',side_effect=t.initial),patch.object(review_provider,'api_call',side_effect=t.model):t.wait(t.launch([t.chapters[0]]))
print(json.dumps({'book':t.bid,'chapter':t.chapters[0]}));t.tearDown()
