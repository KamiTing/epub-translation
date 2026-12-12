import copy,sys,unittest,json,sqlite3
from types import SimpleNamespace
from unittest.mock import patch
from pathlib import Path
sys.path.insert(0,str(Path(__file__).resolve().parents[1]/'core'))
import analysis_windows,chapter_review,combined_review,review_context,stage_windows
from input_integrity import InputBlocked
from store import Conflict
from test_entity_contract_v3 import fixture

class AnalysisWindowTests(unittest.TestCase):
    def test_report_partitions_keep_identity_and_summary_dependencies(self):
        from report_partition import components
        report={'window_id':'w','deferred_claim_count':2,'uncertainties':'同名待確認','patch_units':['u'],
            'entities':[{'id':'person','claim_refs':['c1']}],
            'claims':[{'id':'c1','evidence_refs':['q1']},{'id':'c2','evidence_refs':['q2']}],
            'evidence':[{'id':'q1'},{'id':'q2'}],
            'aliases':[{'entity_id':'person','identity_claim_ref':'c1'}],'relations':[],
            'summary_sentences':[{'id':'s','claim_refs':['c2']}]}
        a,b=components(report)
        self.assertEqual((a['claims'][0]['id'],a['evidence'][0]['id'],a['aliases']),('c1','q1',report['aliases']))
        self.assertEqual((b['claims'][0]['id'],b['evidence'][0]['id'],b['summary_sentences']),('c2','q2',report['summary_sentences']))
        self.assertEqual(a['deferred_claim_count']+b['deferred_claim_count'],2)
        from report_partition import by_claim
        report['claims'][1]['subject']='person'
        a,b=by_claim(report)
        self.assertEqual([p['claims'][0]['id'] for p in (a,b)],['c1','c2'])
        self.assertEqual(b['readonly_claims'],[report['claims'][0]])
        self.assertEqual(b['evidence'],report['evidence'])
        self.assertEqual(a['aliases']+b['aliases'],report['aliases'])
    def test_one_unit_sliced_by_confirmed_alignment_and_merged_by_position(self):
        import analysis_fragments
        uid='u1';snap=analysis_windows.scope(self.snap,[uid],include_neighbors=False)
        unit=chapter_review.units(snap)[uid]
        for field in ('source_text','translation','editable_translation'):unit[field]='天地人'*6
        spans=[{key:[n,n+3] for key in analysis_fragments.KEYS} for n in range(0,18,3)]
        snap['_sources'][uid].update(text=unit['source_text'],part_alignment={'spans':spans})
        with patch.object(stage_windows,'fits',side_effect=lambda p,c:len(chapter_review.units(p)[uid]['translation'])<=6):
            packets=analysis_windows.plan(snap,{})
        self.assertEqual([p['_analysis_fragment']['source_cp'] for p in packets],[[0,6],[6,12],[12,18]])
        retry=analysis_fragments.packets(snap,uid,{},bisect_range=packets[1]['_analysis_fragment'])
        self.assertEqual([p['_analysis_fragment']['source_cp'] for p in retry],[[6,9],[9,12]])
        windows=[(p,{'candidates':[]}) for p in packets]
        windows[1][1]['candidates']=[{'unit_id':uid,'text':'甲乙','finding':{'patches':[{'before':'天地人天地人','evidence':'天地人'}]}}]
        merged=analysis_windows.collect_candidates(snap,list(reversed(windows)))
        self.assertEqual(merged[0]['text'],'天地人天地人甲乙天地人天地人')
        with self.assertRaises((Conflict,InputBlocked)):analysis_windows.collect_candidates(snap,windows[1:])
    def setUp(self):
        value,sources=fixture()
        units=[{'unit_id':uid,'source_text':text,'translation':text,'editable_translation':text,
                'revision':'r'+uid,'version':1} for uid,text in sources.items()]
        self.snap={'mode':'combined','draft_chapters':[{'chapter':0,'units':units}],
            '_sources':{uid:{'text':text,'source_sha256':uid} for uid,text in sources.items()},
            'terms':[],'automatic_flags':[],'output_contract':'契約',
            '_transport_limits':{'version':'bounded_legacy.1'}}
        self.result=combined_review.parse(None,self.snap,value)
    def test_local_retry_only_renders_immediate_neighbors_and_keeps_lookup_sources(self):
        import review_reuse
        snap=copy.deepcopy(self.snap)
        unit=snap['draft_chapters'][0]['units'][0]
        ids=[f'u{i}' for i in range(6)]
        snap['draft_chapters'][0]['units']=[dict(unit,unit_id=k) for k in ids]
        snap['_sources']={k:copy.deepcopy(snap['_sources']['u1']) for k in ids}
        snap=review_reuse.scope(snap,{k:{} for k in ids if k!='u3'})
        packet=analysis_windows.scope(snap,['u3'])
        self.assertEqual(packet['analysis_window']['readonly_unit_ids'],['u2','u4'])
        self.assertEqual(set(packet['_sources']),set(ids))
        self.assertFalse(analysis_windows.scope(snap,['u3'],include_neighbors=False)['readonly_context'])

    def test_readonly_neighbors_do_not_grant_write_access(self):
        first=analysis_windows.scope(self.snap,['u1']);second=analysis_windows.scope(self.snap,['u2'])
        self.assertEqual(first['analysis_window']['readonly_unit_ids'],['u2'])
        self.assertEqual(first['sample']['coverage'],0.5)
        review_context.build_context(first) # Both renderers must accept the same scope.
        candidates=analysis_windows.collect_candidates(self.snap,[(first,{'candidates':[{'unit_id':'u1','text':'甲'}]}),(second,{'candidates':[]})])
        self.assertEqual(candidates,[{'unit_id':'u1','text':'甲'}])
        with self.assertRaises(Conflict):
            analysis_windows.collect_candidates(self.snap,[(first,{'candidates':[{'unit_id':'u2','text':'越界'}]})])
        with self.assertRaises(InputBlocked):analysis_windows.collect_candidates(self.snap,[(first,{'candidates':[]})])
        with self.assertRaises(Conflict):analysis_windows.collect_candidates(self.snap,[(first,{'candidates':[]}),(first,{'candidates':[]})])
    def test_changed_source_or_draft_cannot_be_merged(self):
        for field in ('revision','version','editable_translation'):
            part=analysis_windows.scope(self.snap,['u1','u2'])
            part['draft_chapters'][0]['units'][0][field]='changed'
            with self.assertRaises(Conflict):analysis_windows.collect_candidates(self.snap,[(part,{'candidates':[]})])
        part=analysis_windows.scope(self.snap,['u1','u2']);part['_sources']['u1']['text']='變更'
        with self.assertRaises(Conflict):analysis_windows.collect_candidates(self.snap,[(part,{'candidates':[]})])
    def test_output_replan_preserves_completed_sibling_and_exact_leaf_order(self):
        parent=copy.deepcopy(self.snap)
        first=parent['draft_chapters'][0]['units'][0]
        parent['draft_chapters'][0]['units'].append(dict(first,unit_id='u3',revision='ru3'))
        parent['_sources']['u3']=dict(parent['_sources']['u1'],source_sha256='u3')
        db=sqlite3.connect(':memory:');db.row_factory=sqlite3.Row
        current={key:{'source_sha256':parent['_sources'][key]['source_sha256'],'selected':u['revision'],'version':u['version']} for key,u in chapter_review.units(parent).items()}
        store=SimpleNamespace(db=db,unit=lambda key:current[key],rows=lambda sql,args:[dict(r) for r in db.execute(sql,args)])
        packets=[analysis_windows.scope(parent,['u1']),analysis_windows.scope(parent,['u2','u3'])]
        with patch.object(analysis_windows,'plan',return_value=packets):pid=analysis_windows.create(store,'run',0,parent,{'max_source_chars':80000})
        db.execute("UPDATE stage_tasks SET state='completed',job='saved-job',result=? WHERE ordinal=0",(json.dumps({'review_id':'saved-review'}),))
        before=dict(db.execute('SELECT * FROM stage_tasks WHERE ordinal=0').fetchone())
        with db:self.assertTrue(analysis_windows.split_failed(store,pid,1))
        self.assertEqual(dict(db.execute('SELECT * FROM stage_tasks WHERE ordinal=0').fetchone()),before)
        data=json.loads(db.execute('SELECT data FROM stage_window_plans').fetchone()[0])
        self.assertEqual(data['source_ordinals'],[0,3,4])
        actual=[]
        for ordinal in data['source_ordinals']:
            packet=json.loads(db.execute('SELECT snapshot FROM stage_tasks WHERE ordinal=?',(ordinal,)).fetchone()[0])
            actual.extend(chapter_review.units(packet))
        self.assertEqual(actual,['u1','u2','u3'])
        self.assertFalse(analysis_windows.split_failed(store,pid,1))
        self.assertFalse(analysis_windows.split_failed(store,pid,3))
        db.close()
    def test_report_namespaces_ids_but_preserves_quotes_and_text(self):
        before=copy.deepcopy(self.result)
        a=analysis_windows.report('window1',self.snap,self.result)
        b=analysis_windows.report('window2',self.snap,self.result)
        self.assertNotEqual(a['entities'][0]['id'],b['entities'][0]['id'])
        self.assertEqual(a['entities'][0]['canonical_source'],b['entities'][0]['canonical_source'])
        self.assertEqual(a['claims'][0]['subject'],a['entities'][0]['id'])
        self.assertEqual(a['claims'][0]['object'],'三原涼')
        self.assertEqual(a['aliases'][0]['identity_claim_ref'],a['claims'][1]['id'])
        self.assertEqual(a['claims'][0]['evidence_refs'],[a['evidence'][0]['id']])
        self.assertEqual(a['evidence'][0]['quote'],self.result['fact_graph']['evidence'][0]['quote'])
        self.assertEqual(a['approval'],'unreviewed_window_proposal')
        self.assertEqual(self.result,before)
        old=dict(self.result);old.pop('fact_graph')
        with self.assertRaises(InputBlocked):analysis_windows.report('old',self.snap,old)
    def test_partition_covers_exact_units_without_truncation(self):
        rows=self.snap['draft_chapters'][0]['units']
        rows[:]=[dict(rows[0],unit_id=str(i),source_text='原文。'*100,translation='譯文。'*100,editable_translation='譯文。'*100) for i in range(10)]
        self.snap['_sources']={r['unit_id']:{'text':r['source_text'],'source_sha256':r['unit_id']} for r in rows}
        config={'max_source_chars':7000}
        packets=analysis_windows.plan(self.snap,config)
        self.assertGreater(len(packets),1)
        self.assertEqual([uid for p in packets for uid in chapter_review.units(p)],list(chapter_review.units(self.snap)))
        for p in packets:
            self.assertTrue(stage_windows.fits(p,config))
            self.assertEqual(p['_sources'],self.snap['_sources'])
        with self.assertRaises(InputBlocked):analysis_windows.plan(self.snap,{'max_source_chars':50})
    def test_durable_synthesis_preserves_reports_and_requires_delivered_evidence(self):
        db=sqlite3.connect(':memory:');db.row_factory=sqlite3.Row
        current={key:{'source_sha256':key,'selected':'r'+key,'version':1} for key in chapter_review.units(self.snap)}
        store=SimpleNamespace(db=db,unit=lambda key:current[key],rows=lambda sql,args:[dict(r) for r in db.execute(sql,args)])
        db.execute('CREATE TABLE chapter_reviews(id TEXT,data TEXT)')
        db.execute('CREATE TABLE review_access(request TEXT,kind TEXT,key TEXT,data TEXT)')
        config={'max_source_chars':80000}
        packets=[analysis_windows.scope(self.snap,[key]) for key in current]
        with patch.object(analysis_windows,'plan',return_value=packets):pid=analysis_windows.create(store,'run',0,self.snap,config)
        self.assertEqual(analysis_windows.create(store,'run',0,{},config),pid)
        with self.assertRaises(InputBlocked):analysis_windows.synthesis(store,pid,config)
        child=copy.deepcopy(self.result)
        # Reports disclose only narrow exact evidence, not the whole source.
        for evidence in child['fact_graph']['evidence']:
            text='三原涼' if evidence['unit_id']=='u1' else '涼'
            start=self.snap['_sources'][evidence['unit_id']]['text'].index(text)
            evidence.update(quote=text,start_cp=start,end_cp=start+len(text))
        for ordinal in range(2):
            rid='review'+str(ordinal)
            db.execute('INSERT INTO chapter_reviews VALUES(?,?)',(rid,json.dumps(child)))
            db.execute("UPDATE stage_tasks SET state='completed',result=? WHERE plan=? AND ordinal=?",(json.dumps({'review_id':rid}),pid,ordinal))
        packet=analysis_windows.synthesis(store,pid,config)
        review_context.build_context(packet)
        self.assertEqual(chapter_review.units(packet),{})
        self.assertEqual(len(packet['analysis_reports']),2)
        with self.assertRaises(InputBlocked):analysis_windows.finish(store,'req',packet,copy.deepcopy(self.result))
        for key,source in self.snap['_sources'].items():
            db.execute('INSERT INTO review_access VALUES(?,?,?,?)',('req','source',key,json.dumps({'unit_id':key,'source_text':source['text']})))
        original,result=analysis_windows.finish(store,'req',packet,copy.deepcopy(self.result))
        self.assertEqual(original,self.snap)
        self.assertEqual(len(result['analysis_provenance']['window_reports']),2)
        with self.assertRaises(InputBlocked):analysis_windows.synthesis(store,pid,{'max_source_chars':20})
        self.assertEqual(db.execute("SELECT COUNT(*) FROM stage_tasks WHERE state='completed'").fetchone()[0],2)
        current['u1']['version']=2
        with self.assertRaises(Conflict):analysis_windows.synthesis(store,pid,config)
        db.close()

    def test_coverage_requires_every_claim_and_real_output_references(self):
        reports=[analysis_windows.report('a',self.snap,self.result)]
        packet=analysis_windows.synthesis_packet(self.snap,'p',reports,{'level':1,'final':True,'children':[0],'leaves':[0]})
        value,_=fixture()
        coverage=[{'source_claim_id':c['id'],'disposition':'carried','claim_refs':['c1'],'reason':'本次對應主張'} for c in reports[0]['claims']]
        valid=dict(value,analysis_coverage=coverage)
        stripped,saved=analysis_windows.parse_coverage(packet,valid)
        self.assertEqual(stripped,value);self.assertEqual(saved,coverage)
        for change in ('missing','duplicate','unknown_ref','defer_with_ref','empty_reason'):
            bad=copy.deepcopy(valid)
            if change=='missing':bad['analysis_coverage'].pop()
            elif change=='duplicate':bad['analysis_coverage'][1]=bad['analysis_coverage'][0]
            elif change=='unknown_ref':bad['analysis_coverage'][0]['claim_refs']=['missing']
            elif change=='defer_with_ref':bad['analysis_coverage'][0]['disposition']='deferred'
            else:bad['analysis_coverage'][0]['reason']=' '
            with self.assertRaises(ValueError):analysis_windows.parse_coverage(packet,bad)

    def test_hierarchy_persists_each_level_and_keeps_all_leaf_ownership(self):
        db=sqlite3.connect(':memory:');db.row_factory=sqlite3.Row
        parent=copy.deepcopy(self.snap)
        rows=parent['draft_chapters'][0]['units']
        rows.extend(dict(rows[0],unit_id='u'+str(i),revision='ru'+str(i)) for i in range(3,7))
        parent['_sources'].update({u['unit_id']:{'text':u['source_text'],'source_sha256':u['unit_id']} for u in rows})
        current={u['unit_id']:{'source_sha256':u['unit_id'],'selected':u['revision'],'version':u['version']} for u in rows}
        store=SimpleNamespace(db=db,unit=lambda key:current[key],rows=lambda sql,args:[dict(r) for r in db.execute(sql,args)])
        db.execute('CREATE TABLE chapter_reviews(id TEXT,data TEXT)')
        db.execute('CREATE TABLE review_access(request TEXT,kind TEXT,key TEXT,data TEXT)')
        packets=[analysis_windows.scope(parent,[key]) for key in current]
        config={'max_source_chars':11000}
        with patch.object(analysis_windows,'plan',return_value=packets):pid=analysis_windows.create(store,'run',0,parent,config)
        child=copy.deepcopy(self.result);child['context']['uncertainties']='待查背景。'*400
        for ordinal in range(6):
            db.execute('INSERT INTO chapter_reviews VALUES(?,?)',(str(ordinal),json.dumps(child)))
            db.execute("UPDATE stage_tasks SET state='completed',result=? WHERE plan=? AND ordinal=?",(json.dumps({'review_id':str(ordinal)}),pid,ordinal))
        seen=[]
        while True:
            task=analysis_windows.next_task(store,pid,config)
            if task is None:break
            packet=json.loads(task['snapshot']);node=packet['_analysis_node'];seen.append(node)
            self.assertTrue(stage_windows.fits(packet,config))
            self.assertEqual(analysis_windows.next_task(store,pid,config)['snapshot'],task['snapshot'])
            # A compact, evidence-bearing intermediate answer; actual semantic
            # judgment remains a model responsibility, not this scheduler test.
            answer=copy.deepcopy(self.result)
            rid='node'+str(task['ordinal'])
            db.execute('INSERT INTO chapter_reviews VALUES(?,?)',(rid,json.dumps(answer)))
            db.execute("UPDATE stage_tasks SET state='completed',result=? WHERE plan=? AND ordinal=?",(json.dumps({'review_id':rid}),pid,task['ordinal']))
            self.assertLess(len(seen),10)
        self.assertGreater(max(n['level'] for n in seen),1)
        self.assertEqual(sorted(seen[-1]['leaves']),list(range(6)))
        self.assertTrue(seen[-1]['final'])
        self.assertEqual(len(seen[-1]['leaves']),len(set(seen[-1]['leaves'])))
        self.assertEqual(db.execute('SELECT COUNT(*) FROM chapter_reviews').fetchone()[0],6+len(seen))
        # If only singleton reports fit and a model returns equally large
        # reports, stop after the first attempted reduction, not eight loops.
        with patch.object(analysis_windows,'plan',return_value=packets):stuck=analysis_windows.create(store,'stuck',0,parent,config)
        for ordinal in range(6):
            db.execute("UPDATE stage_tasks SET state='completed',result=? WHERE plan=? AND ordinal=?",(json.dumps({'review_id':str(ordinal)}),stuck,ordinal))
        with patch.object(stage_windows,'fits',side_effect=lambda packet,cfg:len(packet.get('analysis_reports',[]))<=1):
            for n in range(6):
                task=analysis_windows.next_task(store,stuck,config)
                rid='unchanged'+str(n)
                db.execute('INSERT INTO chapter_reviews VALUES(?,?)',(rid,json.dumps(child)))
                db.execute("UPDATE stage_tasks SET state='completed',result=? WHERE plan=? AND ordinal=?",(json.dumps({'review_id':rid}),stuck,task['ordinal']))
            with self.assertRaisesRegex(InputBlocked,'未減少'):analysis_windows.next_task(store,stuck,config)
        self.assertEqual(db.execute('SELECT COUNT(*) FROM analysis_levels WHERE plan=?',(stuck,)).fetchone()[0],1)
        db.close()

if __name__=='__main__':unittest.main()
