"""Exercise the reader and desktop rewrite on the same temporary EPUB and job."""
import io
import json
from pathlib import Path
import sys
import tempfile
import unittest
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'core'))
import chapter_routes
import desktop_contract
import native_reader
import segmentation
import server
from store import Conflict, Store, dumps, uid
from test_source_coverage import book


FIRST = '山上開始下雪了。'
PREFIX = '𠮷野看著落雪，伸手接住'
BEFORE = '落雪'
AFTER = '一片雪花'


class ReaderSuggestion(unittest.TestCase):
    def setUp(self):
        self.path = self.enterContext(tempfile.TemporaryDirectory())
        self.s = Store(self.path)
        self.addCleanup(lambda: self.s.db.close())
        raw = book('<p>山に雪が降り始めた。</p><p>吉野は降る雪を見つめ、手を伸ばして雪を受け止めた。</p>')
        self.bid = self.s.import_book(raw, 'ja')
        with self.s.db:
            chapter_routes.record_choice(self.s, self.bid, {'0':'ja'}, {'0':'ja'})
        unit, = self.s.units(self.bid, 0)['items']
        self.text = segmentation.join_parts(unit, [FIRST, PREFIX + BEFORE + '。'])
        self.s.revision(unit, self.text, 'fixture', select=True)

        self.enterContext(patch.object(server, 'store', self.s))
        self.enterContext(patch.object(server, 'controls', {}))
        self.worker = self.enterContext(patch.object(server.threading, 'Thread'))
        opener = self.enterContext(patch('providers.urllib.request.build_opener'))
        self.transport = opener.return_value.open
        answer = dict(finish_reason='stop', message=dict(content=dumps(dict(text=AFTER))))
        self.transport.return_value = io.BytesIO(dumps(dict(choices=[answer])).encode())

    def call(self, operation, **body):
        return desktop_contract.handle(self.s, self.bid, operation,
            dict(api_version=desktop_contract.API, **body), launchers={'translate':server.start_job})['data']

    def reader(self, action='page', **body):
        return native_reader.handle(self.s, 'books', self.bid, dict(action=action, chapter=0, **body))

    def spec(self, before):
        row = self.reader()['items'][1]
        self.assertEqual(row['target'], PREFIX + before + '。')
        toc = native_reader.handle(self.s, 'books', self.bid, dict(action='toc'))
        selection = dict(revision=toc['revision'], paragraphs={toc['chapters'][0]['chapter_id']:[row['id']]})
        start = len(PREFIX.encode('utf-16-le')) // 2
        end = start + len(before.encode('utf-16-le')) // 2
        return dict(query=dict(chapter=0, selection=selection), paragraph_id=row['id'], selected=row['selected'],
                    version=row['version'], draft_version=row['draft_version'],
                    range_utf16=[start, end], before=before, instruction='調整第二處措辭',
                    profile=dict(backend='chat', model='fixture', local_only=True, base_url='http://127.0.0.1:1234/v1'))

    def suggest(self):
        spec = self.spec(BEFORE)
        plan = self.call('suggestion', spec=spec)
        self.worker.assert_not_called()
        self.assertFalse(self.s.rows('SELECT id FROM jobs'))
        command = dict(command_id=uid(), action='suggest', spec=spec, preview_revision=plan['preview_revision'])
        accepted = self.call('confirm', **command)
        self.assertEqual(accepted['state'], 'accepted')
        self.assertTrue(self.call('confirm', **command)['replayed'])
        self.worker.assert_called_once()
        self.transport.assert_not_called()
        work = self.worker.call_args.kwargs
        work['target'](*work['args'])
        self.transport.assert_called_once()
        status = self.call('suggestion')
        self.assertEqual((status['state'], status['dispatches'], status['unresolved']), ('ready', 1, 0))
        self.assertEqual((status['before'], status['after']), (BEFORE, AFTER))
        row, = self.s.rows('SELECT snapshot,receipt FROM requests WHERE job=?', (accepted['job_id'],))
        packet = json.loads(row['snapshot'])
        self.assertEqual(packet['task'], 'rewrite_selection')
        self.assertEqual(packet['selection']['start'], self.text.rindex(BEFORE))
        self.assertTrue(json.loads(row['receipt'])['saved'])
        self.assertEqual(self.reader()['items'][1]['selected'], spec['selected'])
        return dict(command_id=uid(), action='adopt', spec=dict(suggestion_id=accepted['command_id']),
                    preview_revision=status['preview_revision'])

    def test_adopted_text_survives_reopen_and_human_finalization_blocks_new_rewrite(self):
        adopt = self.suggest()
        saved = self.call('confirm', **adopt)
        self.assertFalse(saved['whole_unit_finalized'])
        self.s.db.close()
        self.s = server.store = Store(self.path)
        self.assertEqual(self.call('receipt', command_id=adopt['command_id']), saved)
        self.assertTrue(self.call('confirm', **adopt)['replayed'])
        self.assertEqual([row['target'] for row in self.reader()['items']], [FIRST, PREFIX + AFTER + '。'])
        self.assertIn(PREFIX + AFTER + '。', self.reader('document', op='open')['text'])
        self.assertEqual(self.call('suggestion')['state'], 'none')

        spec = self.spec(AFTER)
        plan = self.call('suggestion', spec=spec)
        query = dict(chapter=0)
        frame = self.call('snapshot', query=query)
        card, = frame['snapshot']['units']
        decision = dict(query=query, unit_id=card['id'], selected=card['selected'], version=card['version'],
                        verification_basis=card['verification_basis'])
        result = self.call('confirm', command_id=uid(), action='finalize', spec=decision,
                           preview_revision=frame['cursor']['revision'])
        self.assertTrue(result['whole_unit_finalized'])
        with self.assertRaises(Conflict):
            self.call('suggestion', spec=spec)
        with self.assertRaises(Conflict):
            self.call('confirm', command_id=uid(), action='suggest', spec=spec, preview_revision=plan['preview_revision'])
        self.worker.assert_called_once()
        self.transport.assert_called_once()

    def test_reader_edit_invalidates_received_candidate(self):
        adopt = self.suggest()
        doc = self.reader('document', op='open')
        spec = self.spec(BEFORE)
        span, = [row for row in doc['spans'] if row['id'] == spec['paragraph_id']]
        start, end = [span['start'] + offset for offset in spec['range_utf16']]
        self.reader('document', op='commit', command=uid(), expected=doc['version'],
                    edits=[dict(start=start, end=end, old=BEFORE, replacement='飛雪')])
        self.assertEqual(self.call('suggestion')['state'], 'stale')
        with self.assertRaises(Conflict):
            self.call('confirm', **adopt)
        self.assertEqual([row['target'] for row in self.reader()['items']], [FIRST, PREFIX + '飛雪。'])
        self.assertIn(PREFIX + '飛雪。', self.reader('document', op='open')['text'])
        self.worker.assert_called_once()
        self.transport.assert_called_once()
