"""撤回的是歷史上那幾處，保留現在的其他文字及新輸入。"""
from contextlib import closing
from pathlib import Path
import tempfile
import unittest

from reader_session import Session
from reader_history import HistoryConflict


class WithdrawChecks(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.path = Path(tmp.name) / 'sample'
        with closing(Session(self.path)) as session:
            text = self.text = session.request('start')['page']['text']
            a, b = text.index('老人舉'), text.index('老人沒有')
            ident = session.request('termOffer', chapter=0, expected=0, start=a, end=a+2,
                                    replacement='老船長', selected=[a,b], scope='chapter', id='offer')
            session.request('adopt', chapter=0, expected=0, id=ident, command='write', confirmed=True)
            self.batch = session.request('page', chapter=0)['text']
        self.s = Session(self.path)
        self.addCleanup(self.s.close)

    def preview(self, when):
        return self.s.request('withdrawPreview', chapter=0, expected=when, batch=1)

    def withdraw(self, when, token, confirmed=True):
        return self.s.request('withdrawTerms', chapter=0, expected=when, batch=1,
                              token=token, command='withdraw', confirmed=confirmed)

    def test_immediate_undo_recovers_prior_protection(self):
        token = self.preview(1)['token']
        for confirmed, proof in ((False,token), (1,token), (True,'wrong')):
            with self.assertRaises(HistoryConflict):
                self.withdraw(1, proof, confirmed)
        self.assertEqual(self.withdraw(1,token)['kind'], 'undo')
        self.assertEqual(self.s.request('page',chapter=0)['text'],self.text)
        self.assertEqual(self.preview(2)['current'], [])
        self.assertEqual(self.s.request('resume', chapter=0, expected=2)['protected'], [])

    def test_surviving_occurrences_after_manual_edits(self):
        old = self.preview(1)['token']
        at = self.batch.index('老船長沒有')
        self.s.request('commit', chapter=0, change=dict(expected=1, command='other', edits=[
            dict(start=at, end=at+3, old='老船長', replacement='同行的人'),
            dict(start=0, end=0, old='', replacement='老船長在港口。')]))
        plan = self.preview(2)
        self.assertEqual(len(plan['current']),1)
        self.assertEqual(len(plan['skipped']),1)
        for v in (1,2):
            with self.assertRaises(HistoryConflict):
                self.withdraw(v,old)
        self.withdraw(2,plan['token'])
        expected='老船長在港口。'+self.text.replace('老人沒有','同行的人沒有')
        self.assertEqual(self.s.request('page',chapter=0)['text'], expected)
        self.assertEqual(self.preview(3)['current'], [])
        self.s.request('commit', chapter=0,change=dict(expected=3,command='again',kind='undo'))
        self.assertEqual(self.s.request('page',chapter=0)['text'], expected.replace('老人舉','老船長舉'))


if __name__ == '__main__':
    unittest.main()
