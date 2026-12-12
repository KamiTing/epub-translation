import json,sqlite3,sys,unittest
from pathlib import Path
from types import SimpleNamespace
sys.path.insert(0,str(Path(__file__).resolve().parents[1]/'core'))
import evidence_visibility as visibility

class EvidenceVisibilityTests(unittest.TestCase):
    def setUp(self):
        self.db=sqlite3.connect(':memory:');self.db.row_factory=sqlite3.Row
        self.db.execute('CREATE TABLE review_access(request,kind,key,data)')
        self.db.execute('CREATE TABLE review_deliveries(request,render_hash,kind,key,data)')
        self.store=SimpleNamespace(rows=lambda sql,args:[dict(r) for r in self.db.execute(sql,args)])
        self.text='涼だ。😀途中。涼だ。'
        self.snap={'draft_chapters':[],'_sources':{'u':{'text':self.text,'source_sha256':'original'}}}
    def tearDown(self):self.db.close()
    def receipt(self,offset,text,kind='source'):
        part={'unit_id':'u','offset':offset,'source_text':text}
        self.db.execute('INSERT INTO review_access VALUES(?,?,?,?)',('r',kind,str(offset),json.dumps({'hits':[part]} if kind=='search' else part)))
    def evidence(self,start,end):return {'unit_id':'u','start_cp':start,'end_cp':end,'quote':self.text[start:end]}
    def test_duplicate_quote_does_not_authorize_other_position(self):
        self.receipt(0,'涼だ。','search')
        spans=visibility.spans(self.store,'r',self.snap)
        self.assertTrue(visibility.covers(self.snap,spans,self.evidence(0,3)))
        later=self.text.rindex('涼')
        self.assertFalse(visibility.covers(self.snap,spans,self.evidence(later,later+3)))
        self.receipt(later,'涼だ。')
        self.assertTrue(visibility.covers(self.snap,visibility.spans(self.store,'r',self.snap),self.evidence(later,later+3)))
    def test_adjacent_unicode_pages_merge_but_gap_does_not(self):
        self.receipt(0,self.text[:4]);self.receipt(5,self.text[5:])
        self.assertFalse(visibility.covers(self.snap,visibility.spans(self.store,'r',self.snap),self.evidence(0,len(self.text))))
        self.receipt(4,self.text[4:5])
        self.assertTrue(visibility.covers(self.snap,visibility.spans(self.store,'r',self.snap),self.evidence(0,len(self.text))))
    def test_report_evidence_grants_only_its_exact_range(self):
        reports=[{'evidence':[self.evidence(0,3)]}]
        visible=visibility.spans(self.store,'r',self.snap,reports)
        self.assertTrue(visibility.covers(self.snap,visible,self.evidence(0,3)))
        start=self.text.rindex('涼')
        self.assertFalse(visibility.covers(self.snap,visible,self.evidence(start,start+3)))
    def test_renderer_receipts_respect_hash_position_and_page_completion(self):
        self.snap.update(transport_version='review_text.1',_render={'render_hash':'h','pages':[{'page':0},{'page':1}]})
        def save(key,span):self.db.execute('INSERT INTO review_deliveries VALUES(?,?,?,?,?)',('r','h','page',str(key),json.dumps([span])))
        save(0,dict(self.evidence(0,3),text='涼だ。',source_sha256='original'))
        later=self.text.rindex('涼')
        # Complete quote delivery doesn't imply metadata in unread pages.
        reports=[{'evidence':[self.evidence(later,later+3)]}]
        self.assertFalse(visibility.covers(self.snap,visibility.spans(self.store,'r',self.snap,reports),self.evidence(later,later+3)))
        save(1,dict(self.evidence(0,3),text='涼だ。',source_sha256='wrong'))
        self.assertTrue(visibility.covers(self.snap,visibility.spans(self.store,'r',self.snap,reports),self.evidence(later,later+3)))
        self.db.execute('DELETE FROM review_deliveries WHERE key=?',('0',))
        self.assertEqual(visibility.spans(self.store,'r',self.snap),{})
    def test_ambiguous_legacy_receipt_and_invalid_coordinates_do_not_grant_coverage(self):
        self.db.execute('INSERT INTO review_access VALUES(?,?,?,?)',('r','source','old',json.dumps({'unit_id':'u','source_text':'涼だ。'})))
        self.receipt(True,'涼だ。');self.receipt(1,'改寫')
        self.assertEqual(visibility.spans(self.store,'r',self.snap),{})
        self.assertFalse(visibility.covers(self.snap,{'u':[[0,3]]},dict(self.evidence(0,3),start_cp=False)))
        self.db.execute('DELETE FROM review_access')
        self.snap['_sources']['u']['text']='aaaa'
        self.db.execute('INSERT INTO review_access VALUES(?,?,?,?)',('r','source','overlap',json.dumps({'unit_id':'u','source_text':'aaa'})))
        self.assertEqual(visibility.spans(self.store,'r',self.snap),{})

if __name__=='__main__':unittest.main()
