import io,json,sqlite3,sys,unittest,urllib.error
from pathlib import Path
from types import SimpleNamespace
sys.path.insert(0,str(Path(__file__).resolve().parents[1]/'core'))
import input_integrity as integrity
from mcp_errors import tool_failure

class InputIntegrityTests(unittest.TestCase):
    def test_unresolved_delivery_failure_cannot_become_semantic_approval(self):
        store=SimpleNamespace(db=sqlite3.connect(':memory:'))
        integrity.record(store,'r','source:0',integrity.InputBlocked('必要資料缺頁'))
        self.assertEqual(integrity.state(store,'r')['check_state'],'blocked_input')
        with self.assertRaises(integrity.InputBlocked):integrity.require_ready(store,'r')
        # Completing another operation cannot erase the failed required read.
        integrity.resolve(store,'r','other')
        with self.assertRaises(integrity.InputBlocked):integrity.require_ready(store,'r')
        integrity.resolve(store,'r','source:0');integrity.require_ready(store,'r')
        self.assertEqual(integrity.state(store,'r')['input_observability'],'no_known_delivery_failure')
        store.db.close()
    def test_http_and_direct_errors_keep_input_classification(self):
        error=integrity.InputBlocked('資料缺頁')
        encoded=json.dumps(integrity.error_payload(error)).encode()
        http=urllib.error.HTTPError('http://127.0.0.1',400,'bad',{},io.BytesIO(encoded))
        for e in (error,http):
            result=json.loads(tool_failure(e)['content'][0]['text'])
            self.assertEqual(result['error'],'blocked_input')
            self.assertEqual(result['input_state'],'incomplete')
            self.assertNotIn('approved',result.values())

if __name__=='__main__':unittest.main()
