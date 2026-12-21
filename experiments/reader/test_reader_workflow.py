"""隔離副本的一條寫入路徑。全部文字與候選均在本機合成。"""
from dataclasses import replace
from pathlib import Path
import sqlite3
import sys
import tempfile
import unittest

ROOT = Path(__file__).resolve().parents[2]
sys.path[:0] = [str(ROOT / 'core' if (ROOT / 'core').is_dir() else ROOT / 'demo/core')]

from reader_document import ReaderDocument, Protected
from reader_history import ReaderHistory, HistoryConflict
from reader_workflow import Workflow


def patch(start, old, text):
    return dict(start=start, end=start+len(old), old=old, replacement=text)


class WorkflowChecks(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.db = Path(folder.name) / 'r.sqlite'
        self.open()
        self.addCleanup(lambda: self.h.close())

    def open(self):
        self.h = ReaderHistory(self.db)
        self.key = 'novel', 0
        self.w = Workflow(self.h, *self.key)

    def seed(self, rows, evidence=None, guards=()):
        doc = replace(ReaderDocument.from_paragraphs(rows), book='novel', protected=guards)
        self.h.init(doc, evidence)
        return doc

    def reopen(self):
        self.h.close()
        self.open()
        return self.w.resume()

    def commit(self, expected, edits, command='manual'):
        return self.h.commit(*self.key,command,expected,edits)

    def test_stage_resume_uses_the_new_text_and_only_affected_dependencies(self):
        rows = ['小雨。大風。', '燈滅了。']
        proofs = [
            dict(id='src',stage='understanding',start=0,end=6,sourceOnly=True),
            dict(id='u',stage='understanding',start=7,end=11,dependencies=[[0,3]]),
            dict(id='a',stage='audit',start=0,end=3),
            dict(id='b',stage='audit',start=3,end=6),
            dict(id='r',stage='recheck',start=0,end=6,precision='block'),
            dict(id='safe',stage='machine',start=7,end=11)]
        self.seed(rows,proofs)
        self.commit(0,[patch(6,'\n','')])
        state=self.w.resume(1)
        self.assertTrue(all(i['status']=='reuse' for i in state['checks']))
        self.commit(1,[patch(0,'小雨。大風。','綿綿細雨。大風。')],'edit')
        state=self.reopen()
        self.assertEqual({i['id'] for i in state['checks'] if i['status']=='pending'}, {'a','u','r'})
        self.assertEqual(self.w.stage_input(2,'a')['text'],'綿綿細雨。')
        self.assertEqual(self.w.stage_input(2,'b')['text'],'大風。')
        self.assertEqual(self.w.stage_input(2,'u')['context'],['綿綿細雨。'])
        self.assertEqual(self.w.stage_input(2,'src')['text'],'')
        self.assertEqual(state['dispatches'],0)
        self.h.commit(*self.key,'undo',2,kind='undo')
        self.assertTrue(all(i['status']=='reuse' for i in self.reopen()['checks']))

    def test_cross_chapter_checks_follow_only_translations_read_by_that_check(self):
        prev = ReaderDocument.from_paragraphs(['大風。', '漁火。'])
        self.h.init(replace(prev, book='novel', originals=tuple(
            replace(o, unit=u) for o,u in zip(prev.originals, ('wind','light')))))
        self.h.init(replace(ReaderDocument.from_paragraphs(['後文。']), book='novel', chapter=1),
                    [dict(id=u, stage='audit', start=0, end=3, externalUnits=[u])
                     for u in ('wind','light','outside')])
        def pending():
            return set(Workflow(self.h,'novel',1).resume(0)['stages']['audit']['pending'])
        self.commit(0,[patch(3,'\n','')])
        self.assertEqual(pending(), {'outside'})
        self.commit(1,[patch(0,'大風','大雨')],'change')
        self.reopen()
        self.assertEqual(pending(), {'wind','outside'})
        self.assertEqual(Workflow(self.h,'novel',1).stage_input(0,'wind')['status'], 'pending')
        self.h.commit(*self.key,'undo',2,kind='undo')
        self.assertEqual(pending(), {'outside'})

    def test_final_layout_and_explicit_revision_survive_replay(self):
        from reader_output import workspace
        self.seed(['老人來了。','星光。'],
            [dict(id='final', stage='human',start=0,end=5,precision='block')],
            (Protected(0,5,'定案稿',whole=True),Protected(5,6,'定案接縫')))
        self.commit(0,[patch(5,'\n',''),patch(2,'','\n')])
        self.assertTrue(all('定案稿' in row['protected'] for row in workspace(self.h.read(*self.key))))
        self.assertEqual(self.w.resume()['stages']['human']['reuse'],['final'])
        edit = patch(0,'老人','旅人')
        with self.assertRaises(ValueError):
            self.commit(1,[edit],'direct')
        self.w.revision(1,edit,'candidate')
        self.assertEqual(self.reopen()['version'],1)
        with self.assertRaises(HistoryConflict):
            self.w.adopt('candidate',1,'take')
        receipt=self.w.adopt('candidate',1,'take',confirmed=True)
        self.assertEqual(self.w.adopt('candidate',1,'take',confirmed=True),receipt)
        self.assertEqual(self.reopen()['stages']['human']['pending'],['final'])
        self.assertEqual(self.h.read(*self.key).text,'旅人\n來了。星光。')
        self.assertFalse(any('定案稿' in row['protected'] for row in workspace(self.h.read(*self.key))))
        with self.assertRaises(HistoryConflict):
            self.w.request_model(2,[(3,5)])
        self.h.commit(*self.key,'undo',2,kind='undo')
        self.assertEqual(self.reopen()['stages']['human']['reuse'],['final'])
        with self.assertRaises(ValueError):
            self.commit(3,[edit],'again')

    def test_late_replies_pending_edits_authority_and_reopen(self):
        self.seed(['甲。','乙。','丙。'])
        self.w.set_authority('name',dict(chapter=5,version=1))
        with self.assertRaises(HistoryConflict):
            self.w.request_model(0,[(0,2)],scope='name')
        self.w.set_authority('name',dict(chapter=0,version=1))
        stale = self.w.request_model(0,[(3,5)],context=[(0,2)])
        stable = self.w.request_model(0,[(3,5)],context=[(6,8)])
        by_rule = self.w.request_model(0,[(3,5)],scope='name')
        self.h.stage(*self.key,'more',0,[patch(0,'甲','甲方')])
        self.assertEqual(self.w.receive_model(stable,['乙方。'])['status'],'candidate')
        with self.assertRaises(HistoryConflict):
            self.w.adopt(stable,0,'bad',confirmed=True)
        self.commit(0,[patch(0,'甲','甲方')],'more')
        self.w.set_authority('name',None)
        self.assertEqual(self.w.receive_model(by_rule,['乙先生。'])['status'],'candidate')
        self.assertEqual(self.w.receive_model(stale,['乙生。'])['status'],'candidate')
        self.reopen()
        with self.assertRaises(HistoryConflict):
            self.w.adopt(stale,1,'write-stale',confirmed=True)
        self.assertEqual(self.w.inspect(stable)['edits'][0]['start'],4)
        self.w.adopt(stable,1,'write',confirmed=True)
        self.assertEqual(self.h.read(*self.key).text,'甲方。\n乙方。\n丙。')
        self.assertEqual(self.w.receive_model(stable,['乙方。'])['status'],'applied')
        with self.assertRaises(HistoryConflict):
            self.w.receive_model(stable,['改掉。'])
        self.assertEqual(self.h.state(*self.key)['version'],2)

    def test_terms_are_atomic_and_have_one_undo(self):
        doc=self.seed(['澪、澪小姐、澪、澪。'])
        rule = dict(version=3,chapter=0,old='澪',replacement='小澪')
        self.w.set_authority('t',rule)
        hits=[(i,i+1) for i,v in enumerate(doc.text) if v=='澪']
        token=self.w.terms(0,'t',hits,exceptions=hits[-1:])
        view=self.w.inspect(token)
        self.assertEqual((view['status'],len(view['exceptions'])),('confirm',2))
        with self.assertRaises(HistoryConflict):
            self.w.adopt(token,0,'apply')
        self.h._db.execute("""CREATE TRIGGER stop BEFORE UPDATE OF applied ON offers
            BEGIN SELECT RAISE(ABORT, 'write stopped'); END""")
        with self.assertRaises(sqlite3.IntegrityError):
            self.w.adopt(token,0,'apply',confirmed=True)
        self.assertEqual(self.reopen()['version'],0)
        self.assertIsNone(self.h.get_receipt('apply'))
        self.h._db.execute('DROP TRIGGER stop')
        self.w.adopt(token,0,'apply',confirmed=True)
        self.assertEqual(self.h.read(*self.key).text,'小澪、澪小姐、小澪、澪。')
        self.h.commit(*self.key,'back',1,kind='undo')
        self.assertEqual(self.reopen()['version'],2)
        self.assertEqual(self.h.read(*self.key).text,doc.text)
        self.assertFalse(self.w.resume()['protected'])

    def test_gap_resolution_history_and_evidence(self):
        self.seed(['天亮。日出。','鳥鳴。'])
        self.commit(0,[patch(3,'日出。','')])
        state=self.reopen()
        gap,=state['gaps']
        self.assertEqual(gap['status'],'missing')
        self.assertTrue('日出' in gap['sourceText'])
        self.assertFalse(state['stages']['initial']['missing'])
        with self.assertRaises(ValueError):
            self.w.resolve_gap(1,'no','gap-1','merged',reason='已合譯')
        self.w.resolve_gap(1,'merge',gap['id'],'merged',reason='已包含日出',start=0,end=3)
        self.assertEqual(self.reopen()['gaps'][0]['status'],'merged')
        self.commit(2,[patch(0,'天','晨')],'again')
        self.assertEqual(self.reopen()['gaps'][0]['status'],'missing')
        self.w.resolve_gap(3,'omit',gap['id'],'omitted',reason='自訂節錄')
        self.assertEqual(self.reopen()['gaps'][0]['status'],'omitted')
        self.h.commit(*self.key,'back',4,kind='undo')
        self.assertEqual(self.w.resume()['gaps'][0]['status'],'missing')


if __name__ == '__main__':
    unittest.main()
