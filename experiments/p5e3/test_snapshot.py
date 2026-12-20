"""One synthetic WPF-4 copy, no model, GUI or production library."""
import json
import sys
import tempfile
import unittest

from snapshot import VALIDATION, ENGINE, Store, capture
sys.path.insert(0,str(ENGINE / 'tests'))
from test_pre_snapshot import reviewed_pair


class Capture(unittest.TestCase):
    def test_retained_selection(self):
        base = VALIDATION / 'capture'
        base.mkdir(parents=True,exist_ok=True)
        with tempfile.TemporaryDirectory(dir=base) as work:
            root = base / work
            folder = root / 'library'
            s = Store(folder)
            try:
                bid, key, _ = reviewed_pair(s)
                # A synthetic unresolved attempt, separate from the two review receipts.
                with s.db:
                    packet = dict(task='translate',person_context=dict(name_policy=dict(units={
                        key:dict(positions=[dict(start_cp=0,end_cp=1,source='木',target='風',
                                                 rule_id='synthetic',state='registered')])})))
                    s.db.execute("INSERT INTO jobs VALUES('draft',?,'{}','paused',0,0,1,NULL,1)",(bid,))
                    s.db.execute("INSERT INTO requests VALUES('draft','draft',0,?,?,NULL)",(key,json.dumps(packet)))
                    s.db.execute("INSERT INTO request_dispatches VALUES('attempt','draft','started',1,2)")
            finally:
                s.db.close()
            (folder / '.wpf-preview').write_text('wpf-preview-v1')
            (folder / '.library.lock').touch()
            def files():
                return {p.name:(p.stat().st_size,p.stat().st_mtime_ns) for p in folder.iterdir()}
            initial = files()
            first = root / 'first'
            summary = capture(folder,first,bid,[0],blind=True)
            self.assertEqual(initial,files())
            self.assertEqual(summary['chapters'][0]['valid'],2)
            self.assertEqual(summary['usage']['k09_literal'],1)
            self.assertEqual(summary['usage']['unresolved_requests'],1)
            self.assertIsNone(summary['usage']['reported_input'])
            self.assertIsNone(summary['usage']['reported_cached_input'])
            self.assertEqual(sum(b['requests'] for b in summary['usage']['by_provider_stage'].values()),
                             summary['usage']['requests'])
            self.assertIsNone(summary['usage']['reader_wait_seconds'])
            master = first / 'supervisor.json'
            rows = json.loads(master.read_text('utf-8'))
            self.assertEqual(rows['population']['rejected'],1)
            retained = next(u for u in rows['units'] if u['id']==key)
            blind = json.loads((first / 'blind.json').read_text('utf-8'))
            self.assertEqual(len(blind),2)
            self.assertTrue(all(set(pair)=={'id','source','target'} for pair in blind))
            pair = next(b for b in blind if b['id']==retained['sample'])
            self.assertIn('風吹過',pair['target'])
            self.assertNotIn('樹搖晃了',pair['target'])
            second = capture(folder / 'library.sqlite',root / 'second',before=master)
            self.assertEqual(second['delta']['new_dispatches'],0)
            self.assertEqual(second['delta']['new_receipts'],0)
            self.assertEqual(initial,files())
            with self.assertRaises(ValueError):
                capture(folder,root / 'data' / 'forbidden')
            with self.assertRaises(ValueError):
                capture(folder,first)


if __name__ == '__main__':
    unittest.main()
