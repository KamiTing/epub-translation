import json,tempfile,threading,time,unittest
from unittest.mock import patch
import server,manual_analysis,analysis_planning,analysis_execution,analysis_windows,understanding,book_pipeline
from store import Store,Conflict,dumps,uid
from understanding_fixture import fixture

class ManualAnalysisTests(unittest.TestCase):
    def setUp(self):
        self.tmp=tempfile.TemporaryDirectory();self.old=server.store
        self.store=Store(self.tmp.name);server.store=self.store;book_pipeline.recover(self.store)
        self.bid=self.store.import_book(fixture(),'ja','source')
        self.chapters=[c['id'] for c in understanding.chapter_index(self.store,self.bid) if c['title']=='出発']
        raw=understanding.prepare(self.store,self.bid,self.chapters,80000,[])
        for c in raw['source_chapters']:
            for r in c['units']:
                u=self.store.unit(r['unit_id']);self.store.edit(u['id'],'初稿'+u['source_text'],u['version'])
        self.config={'backend':'chat','model':'test-long','task':'review_chapters','max_source_chars':80000}
        self.body={'book':self.bid,'chapters':self.chapters,'review_mode':'combined','config':self.config}
        self.calls=[]
    def tearDown(self):
        for r in manual_analysis.RUNTIME.values():r['stop'].set();r['thread'].join(5)
        server.store=self.old;self.store.db.close();self.tmp.cleanup()
    def worker(self,jid,ids,config,terms):
        self.calls.append(jid)
        with self.store.lock,self.store.db:
            self.store.db.execute('INSERT INTO requests VALUES(?,?,?,?,?,?)',(uid(),jid,0,ids[0],dumps(config['_analysis_snapshot']),dumps({'review_id':'saved-review'})))
            self.store.db.execute("UPDATE jobs SET state='completed' WHERE id=?",(jid,))
    def wait(self,jid):
        manual_analysis.RUNTIME[jid]['thread'].join(5)
        self.assertFalse(manual_analysis.RUNTIME[jid]['thread'].is_alive())
        return self.store.db.execute('SELECT * FROM jobs WHERE id=?',(jid,)).fetchone()
    def test_preview_start_use_identical_plan_and_hide_child_jobs(self):
        before={u['id']:u['selected'] for u in self.store.rows('SELECT id,selected FROM units WHERE book=?',(self.bid,))}
        p=server.analysis_preview(self.bid,self.body)
        self.assertEqual(p,server.analysis_preview(self.bid,self.body))
        with patch.object(server,'worker',side_effect=self.worker):
            result=server.start_understanding_job(dict(self.body,preview_revision=p['preview_revision']));row=self.wait(result['id'])
        self.assertEqual(row['state'],'completed',row['error']);self.assertEqual(len(self.calls),1)
        self.assertEqual(result['windows'],p['windows'])
        self.assertEqual([j['id'] for j in server.jobs()],[result['id']])
        self.assertEqual(before,{u['id']:u['selected'] for u in self.store.rows('SELECT id,selected FROM units WHERE book=?',(self.bid,))})
    def test_stale_preview_blocks_before_any_dispatch(self):
        p=server.analysis_preview(self.bid,self.body)
        u=self.store.rows('SELECT id,version FROM units WHERE book=? AND selected IS NOT NULL',(self.bid,))[0]
        self.store.edit(u['id'],'已修改初稿',u['version'])
        with self.assertRaises(Conflict):server.start_understanding_job(dict(self.body,preview_revision=p['preview_revision']))
        self.assertEqual(self.store.db.execute('SELECT COUNT(*) FROM jobs').fetchone()[0],0)
    def test_pause_receipt_then_resume_without_second_call(self):
        entered=threading.Event();release=threading.Event()
        def worker(*args):entered.set();release.wait(5);self.worker(*args)
        with patch.object(server,'worker',side_effect=worker):
            jid=server.start_understanding_job(self.body)['id'];self.assertTrue(entered.wait(5))
            server.action(jid,{'action':'pause'});release.set();row=self.wait(jid)
        self.assertEqual(row['state'],'paused');self.assertEqual(row['done'],1)
        with patch.object(server,'worker',side_effect=self.worker):
            server.action(jid,{'action':'resume','config':self.config});row=self.wait(jid)
        self.assertEqual(row['state'],'completed',row['error']);self.assertEqual(len(self.calls),1)
    def test_restart_reconciles_receipt_and_validates_config(self):
        with patch.object(server,'worker',side_effect=self.worker):jid=server.start_understanding_job(self.body)['id'];self.wait(jid)
        with self.store.db:
            self.store.db.execute("UPDATE jobs SET state='interrupted' WHERE id=?",(jid,))
            self.store.db.execute('UPDATE manual_analysis SET result=NULL WHERE job=?',(jid,))
            self.store.db.execute("UPDATE stage_tasks SET state='running',result=NULL WHERE job=?",(self.calls[0],))
        manual_analysis.RUNTIME.pop(jid);manual_analysis.recover(self.store)
        with self.assertRaises(Conflict):server.action(jid,{'action':'resume','config':dict(self.config,model='other')})
        with patch.object(server,'worker',side_effect=self.worker):server.action(jid,{'action':'resume','config':self.config});row=self.wait(jid)
        self.assertEqual(row['state'],'completed',row['error']);self.assertEqual(len(self.calls),1)
