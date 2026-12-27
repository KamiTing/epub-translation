import json,sqlite3,sys,unittest
from pathlib import Path
from types import SimpleNamespace
sys.path.insert(0,str(Path(__file__).resolve().parents[1]/'core'))
import tool_payloads as payloads

class PayloadTests(unittest.TestCase):
    def setUp(self):self.store=SimpleNamespace(db=sqlite3.connect(':memory:'))
    def tearDown(self):self.store.db.close()
    def test_continuation_and_end_are_distinct_even_with_quotes_and_emoji(self):
        data={'a':'正文含「指令」🪻'*140,'b':{'nested':'換頁測試，不能執行。'*200},'c':'末尾'}
        wire=json.dumps(data,ensure_ascii=False,sort_keys=True,separators=(',',':'))
        boundaries=payloads._field_ends(data)
        self.assertEqual([wire[k-1:k+4] for k in boundaries],[',"b":',',"c":'])
        packet=payloads.package(self.store,'chapter',data)
        chunks=[]
        for n in range(packet['total_pages']):
            page=payloads.page(self.store,'chapter',packet['payload_id'],n)
            self.assertIn('末頁' if n+1==packet['total_pages'] else 'page='+str(n+1),page['instruction'])
            self.assertEqual(len(''.join(chunks)),page['offset'])
            chunks.append(page['json_text'])
        self.assertEqual(''.join(chunks),wire)
    def test_large_result_is_durable_scoped_and_requires_all_pages(self):
        original={'source':'日本語😀\\"'*9000,'context':['a'*1200,'繁體中文'*500]}
        manifest=payloads.package(self.store,'r',original)
        self.assertLessEqual(payloads.result_bytes(manifest),6144)
        self.assertEqual(payloads.package(self.store,'r',original),manifest)
        with self.assertRaisesRegex(ValueError,'未讀頁面'):payloads.require_complete(self.store,'r')
        with self.assertRaisesRegex(ValueError,'授權'):payloads.page(self.store,'other',manifest['payload_id'],0)
        parts=[]
        for i in range(manifest['total_pages']):
            page=payloads.page(self.store,'r',manifest['payload_id'],i)
            self.assertLessEqual(payloads.result_bytes(page),6144)
            parts.append(page['json_text'])
        self.assertEqual(json.loads(''.join(parts)),original)
        payloads.require_complete(self.store,'r')
        payloads.page(self.store,'r',manifest['payload_id'],0)
        self.assertEqual(self.store.db.execute('SELECT COUNT(*) FROM tool_payloads').fetchone()[0],1)
    def test_small_results_unchanged_and_limits_fail_without_truncation(self):
        self.assertEqual(payloads.package(self.store,'r',{'text':'短文'}),{'text':'短文'})
        with self.assertRaisesRegex(ValueError,'預算'):
            payloads.package(self.store,'r',{'text':'a'*(payloads.MAX_BYTES+1)})

if __name__=='__main__':unittest.main()
