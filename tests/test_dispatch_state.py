import json,sqlite3,sys,unittest,urllib.error
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch,MagicMock
sys.path.insert(0,str(Path(__file__).resolve().parents[1]/'core'))
import dispatch_state as dispatch,providers

class DispatchTests(unittest.TestCase):
 def setUp(self):
  db=sqlite3.connect(':memory:');db.row_factory=sqlite3.Row
  db.executescript('CREATE TABLE requests(id,job,unit,snapshot,receipt); CREATE TABLE jobs(id,book);')
  # Exercise the last pre-dispatch chapter gate as well as the transport ledger.
  db.executescript('''CREATE TABLE books(id,language,chapters);
                     CREATE TABLE units(id,book,chapter,ordinal,data);
                     CREATE TABLE unit_groups(member);
                     CREATE TABLE project_sessions(book,kind,data);
                     CREATE TABLE local_chapter_routes(book,chapter);''')
  db.execute('INSERT INTO books VALUES(?,?,?)',('book','ja',json.dumps([{'id':0}])))
  db.execute('INSERT INTO units VALUES(?,?,?,?,?)',('u','book',0,0,json.dumps({'source_text':'少女は窓を開けて、空を見上げました。'})))
  self.store=SimpleNamespace(db=db,rows=lambda sql,args=():[dict(r) for r in db.execute(sql,args)])
  db.execute('INSERT INTO jobs VALUES(?,?)',('job','book'))
  db.execute('INSERT INTO requests VALUES(?,?,?,?,NULL)',('request','job','u',json.dumps({'unit_id':'u'})))
 def tearDown(self):self.store.db.close()
 def event(self,phase,attempt=None):return dispatch.event(self.store,'request',phase,attempt)
 def test_unknown_blocks_same_scope_across_runs_but_receipt_wins(self):
  self.event('started')
  with self.assertRaises(dispatch.DeliveryUnknown):dispatch.require_job_ready(self.store,'job')
  with self.assertRaises(dispatch.DeliveryUnknown):dispatch.require_scope_ready(self.store,'book',{'unit_id':'u'},'u')
  dispatch.require_scope_ready(self.store,'other',{'unit_id':'u'},'u')
  dispatch.require_scope_ready(self.store,'book',{'unit_id':'v'},'v')
  self.store.db.execute("UPDATE requests SET receipt='{}'")
  dispatch.require_job_ready(self.store,'job')
  dispatch.require_scope_ready(self.store,'book',{'unit_id':'u'},'u')
 def test_second_dispatch_unknown_is_not_hidden_by_first_return(self):
  self.event('returned',self.event('started'));self.event('started')
  self.assertEqual(dispatch.job_state(self.store,'job')['unresolved_requests'],['request'])
 def test_timeout_records_before_network_open(self):
  def fail(*args,**kwargs):
   self.assertEqual(len(dispatch.unknown(self.store,'job')),1)
   raise TimeoutError('lost response')
  with patch('providers.urllib.request.build_opener') as opener:
   opener.return_value.open.side_effect=fail
   with self.assertRaises(TimeoutError):providers.api_call('http://localhost:11434/v1','chat/completions',{},dispatch=self.event)
  self.assertEqual(dispatch.job_state(self.store,'job')['dispatch_state'],'delivery_unknown')
 def test_known_invalid_response_is_not_unknown(self):
  response=MagicMock();response.__enter__.return_value.read.return_value=b'not json'
  with patch('providers.urllib.request.build_opener') as opener:
   opener.return_value.open.return_value=response
   with self.assertRaises(providers.ProviderError):providers.api_call('http://localhost/v1','chat',{},dispatch=self.event)
  self.assertEqual(dispatch.unknown(self.store,'job'),[])
 def test_http_error_is_known_and_bad_endpoint_never_dispatched(self):
  with patch('providers.urllib.request.build_opener') as opener:
   opener.return_value.open.side_effect=urllib.error.HTTPError('http://localhost',503,'unavailable',{},None)
   with self.assertRaises(providers.ProviderError):providers.api_call('http://localhost','chat',{},dispatch=self.event)
  self.assertEqual(dispatch.unknown(self.store,'job'),[])
  count=self.store.db.execute('SELECT COUNT(*) FROM request_dispatches').fetchone()[0]
  with self.assertRaises(providers.ProviderError):providers.api_call('invalid','chat',{},dispatch=self.event)
  self.assertEqual(self.store.db.execute('SELECT COUNT(*) FROM request_dispatches').fetchone()[0],count)

if __name__=='__main__':unittest.main()
