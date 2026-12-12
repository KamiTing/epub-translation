import json,sqlite3,sys,unittest
from pathlib import Path
from types import SimpleNamespace
sys.path.insert(0,str(Path(__file__).resolve().parents[1]/'core'))
import stage_windows
from input_integrity import InputBlocked
from store import Conflict

class WindowTests(unittest.TestCase):
    def setUp(self):
        units=[{'unit_id':str(i),'source_text':'原文。'*50,'translation':'譯文。'*50,'editable_translation':'譯文。'*50,'proposed_translation':'譯文。'*50,'revision':'r'+str(i),'version':1} for i in range(12)]
        self.snap={'check_stage':'audit','check_items':[{'id':'unit:'+u['unit_id'],'kind':'unit','unit_id':u['unit_id']} for u in units],
          'draft_chapters':[{'chapter':0,'units':units}], '_sources':{u['unit_id']:{'text':u['source_text'],'source_sha256':'h'+u['unit_id']} for u in units},
          'terms':[],'automatic_flags':[],'output_contract':'核對指定項目','max_lookup_calls':0,'_transport_limits':{'version':'bounded_legacy.1'}}
        self.config={'backend':'chat','model':'m','max_source_chars':5000}
        self.current={u['unit_id']:{'source_sha256':'h'+u['unit_id'],'selected':u['revision'],'version':1} for u in units}
        self.store=SimpleNamespace(db=sqlite3.connect(':memory:'),unit=lambda uid:self.current[uid])
    def tearDown(self):self.store.db.close()
    def test_partition_exact_coverage_and_unchanged_source(self):
        packets=stage_windows.plan(self.snap,self.config)
        self.assertGreater(len(packets),1)
        self.assertEqual([i['id'] for p in packets for i in p['check_items']],[i['id'] for i in self.snap['check_items']])
        for p in packets:
            self.assertTrue(stage_windows.fits(p,self.config))
            self.assertEqual(p['_sources'],self.snap['_sources'])
            self.assertIn('只核對',p['window_scope']['coverage'])
    def test_incomplete_or_duplicate_results_cannot_finish(self):
        pid=stage_windows.create(self.store,'run',0,'audit','review',self.snap,self.config)
        with self.assertRaises(InputBlocked):stage_windows.merged(self.store,pid)
        for ordinal,snapshot in self.store.db.execute('SELECT ordinal,snapshot FROM stage_tasks WHERE plan=?',(pid,)).fetchall():
            decisions=[{'id':i['id'],'verdict':'approved'} for i in reversed(json.loads(snapshot)['check_items'])]
            self.store.db.execute("UPDATE stage_tasks SET state='completed',result=? WHERE plan=? AND ordinal=?",(json.dumps({'decisions':decisions}),pid,ordinal))
        self.assertEqual([d['id'] for d in stage_windows.merged(self.store,pid)['decisions']],[i['id'] for i in self.snap['check_items']])
        self.store.db.execute("UPDATE stage_tasks SET result=? WHERE plan=? AND ordinal=0",(json.dumps({'decisions':[{'id':'unit:0'},{'id':'unit:0'}]}),pid))
        with self.assertRaises(InputBlocked):stage_windows.merged(self.store,pid)
    def test_resume_reuses_saved_plan_and_detects_changed_basis(self):
        pid=stage_windows.create(self.store,'run',0,'audit','review',self.snap,self.config)
        self.assertEqual(stage_windows.create(self.store,'run',0,'audit','review',{},self.config),pid)
        stage_windows.verify(self.store,pid);self.current['0']['version']=2
        with self.assertRaises(Conflict):stage_windows.verify(self.store,pid)
    def test_unsplittable_required_item_blocks_without_truncation(self):
        with self.assertRaises(InputBlocked):stage_windows.plan(self.snap,dict(self.config,max_source_chars=100))
    def test_empty_obligation_has_no_model_window(self):
        self.snap['check_items']=[]
        pid=stage_windows.create(self.store,'run',0,'audit','review',self.snap,self.config)
        self.assertEqual(self.store.db.execute('SELECT COUNT(*) FROM stage_tasks').fetchone()[0],0)
        self.assertEqual(stage_windows.merged(self.store,pid),{'decisions':[]})

    def test_fragment_receipts_keep_one_adverse_finding_and_full_target_hash(self):
        from reuse_evidence import fingerprint
        from check_fragments import candidate_edits
        import book_pipeline
        u=self.snap['draft_chapters'][0]['units'][0]
        self.snap['draft_chapters'][0]['units']=[u]
        self.snap['check_items']=self.snap['check_items'][:1]
        source=''.join(str(i)+'長原句。'*50 for i in range(15))
        for field in ('source_text','translation','editable_translation'):u[field]=source
        target=source.replace('10長原句','十段中的原句',1)
        u['proposed_translation']=target
        self.snap['_candidate_edits']={'0':candidate_edits(source,target,{'finding':{'patches':[{'before':'10長原句','after':'十段中的原句'}]}})}
        ends=[source.index(str(i)+'長原句', 0 if i==0 else len(str(i-1))+200*(i-1)) for i in range(15)]+[len(source)]
        self.snap['_sources']['0'].update(text=source,part_alignment={'spans':[{k:[a,b] for k in ('source_cp','draft_cp','editable_cp')} for a,b in zip(ends,ends[1:])]})
        for stage in ('audit','recheck'):
            self.snap['check_stage']=stage
            pid=stage_windows.create(self.store,'run',0,stage,'review',self.snap,dict(self.config,max_source_chars=4200))
            tasks=self.store.db.execute('SELECT ordinal,snapshot FROM stage_tasks WHERE plan=? ORDER BY ordinal',(pid,)).fetchall()
            self.assertGreater(len(tasks),1)
            reconstructed=[]
            for n,raw in tasks:
                p=json.loads(raw);row=p['draft_chapters'][0]['units'][0]
                reconstructed.append(row['proposed_translation'])
                result={'decisions':[{'id':p['check_items'][0]['id'],'verdict':'uncertain' if n==1 else 'approved','reason':'待確認','evidence':{'unit_id':'0','quote':row['source_text'][:3]}}]}
                stage_windows.complete(self.store,pid,n,book_pipeline.parse_check(p,result))
                if n==0:
                    self.assertEqual(stage_windows.progress(self.store,'run',0,stage)['check_remaining'],1)
                    self.assertEqual(stage_windows.create(self.store,'run',0,stage,'review',{},{}),pid)
            self.assertEqual(''.join(reconstructed),target)
            decision,=stage_windows.merged(self.store,pid)['decisions']
            self.assertEqual((decision['id'],decision['target_hash'],decision['verdict']),('unit:0',fingerprint(target),'uncertain'))
    def test_continuation_receipt_creates_exact_remaining_task_once(self):
        self.snap['output_contract_version']='check_output.v2'
        pid=stage_windows.create(self.store,'run',0,'audit','review',self.snap,dict(self.config,max_source_chars=100000))
        ids=[i['id'] for i in self.snap['check_items']]
        result={'decisions':[{'id':ids[0],'verdict':'approved'}],'remaining_ids':ids[1:]}
        with self.store.db:stage_windows.complete(self.store,pid,0,result)
        with self.store.db:stage_windows.complete(self.store,pid,0,result)
        self.assertEqual(self.store.db.execute('SELECT COUNT(*) FROM stage_tasks').fetchone()[0],2)
        with self.assertRaises(InputBlocked):stage_windows.merged(self.store,pid)
        child=json.loads(self.store.db.execute('SELECT snapshot FROM stage_tasks WHERE ordinal=1').fetchone()[0])
        self.assertEqual([i['id'] for i in child['check_items']],ids[1:])
        with self.store.db:stage_windows.complete(self.store,pid,1,{'decisions':[{'id':i,'verdict':'approved'} for i in ids[1:]]})
        self.assertEqual([d['id'] for d in stage_windows.merged(self.store,pid)['decisions']],ids)
    def test_partial_contract_cannot_drop_overlap_or_loop_and_legacy_is_unchanged(self):
        import book_pipeline
        snap=dict(self.snap,output_contract_version='check_output.v2')
        ids=[i['id'] for i in snap['check_items']]
        d={'id':ids[0],'verdict':'approved','reason':'符合原文','evidence':{'unit_id':'0','quote':'原文。'}}
        good={'decisions':[d],'remaining_ids':ids[1:]}
        self.assertEqual(book_pipeline.parse_check(snap,good),good)
        for value in ({'decisions':[d]},dict(good,remaining_ids=ids),dict(good,remaining_ids=ids[2:]),dict(good,decisions=[]),dict(good,remaining_ids=list(reversed(ids[1:])))):
            with self.assertRaises(ValueError):book_pipeline.parse_check(snap,value)
        with self.assertRaises(ValueError):book_pipeline.parse_check(self.snap,good)

if __name__=='__main__':unittest.main()
