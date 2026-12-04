import pathlib,sys,tempfile,unittest
from unittest.mock import patch
sys.path.insert(0,str(pathlib.Path(__file__).resolve().parent.parent/'core'))
from store import Store
import library
from test_core import make_epub

def seed(store):
    for i in range(61):
        bid=store.import_book(make_epub('ja'),'ja','source')
        with store.db:store.db.execute('UPDATE books SET title=?,created=? WHERE id=?',(f'測試書籍 {i:03d}',i,bid))

class LibraryTests(unittest.TestCase):
    def test_bounded_summary_and_stable_paging(self):
        with tempfile.TemporaryDirectory() as directory:
            store=Store(directory)
            try:
                seed(store)
                with patch.object(library.review_state,'overview',wraps=library.review_state.overview) as summary:
                    first=library.page(store);self.assertEqual(summary.call_count,24)
                second=library.page(store,offset=24);self.assertEqual(first['total'],61)
                self.assertFalse(set(r['id'] for r in first['items'])&set(r['id'] for r in second['items']))
                self.assertNotIn('chapters',first['items'][0]);self.assertEqual(library.page(store,query='060')['total'],1)
                self.assertEqual(library.page(store,offset=999)['offset'],48)
                self.assertEqual(library.page(store,filter='pending')['total'],0)
                with self.assertRaises(ValueError):library.page(store,limit=999)
            finally:store.db.close()

if __name__=='__main__':
    if len(sys.argv)>1:
        store=Store(sys.argv[1]);seed(store);store.db.close()
    else:unittest.main()
