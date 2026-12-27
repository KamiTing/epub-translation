"""逐項核對使用合成文本，不依賴本機書庫。"""
import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'core'))
import repair_obligations as issues
import check_targets
from reuse_evidence import fingerprint


class Obligations(unittest.TestCase):
    def setUp(self):
        self.mark = '[[abcd1234:0]]'
        self.unit = dict(id='u', source_text='そこで帰った。'+self.mark+'「雨だ。雨だ。」',
                         mapping={}, boundaries=[self.mark])
        self.base = '回家了。'+self.mark+'「下雪了。下雨了。」'
        self.fixed = '於是回家了。'+self.mark+'「下雨了。下雨了。」'
        version = check_targets.version('recheck','unit:u',self.base)
        self.vote = dict(id='unit:u', target_version=version, target_hash=fingerprint(self.base),
                         verdict='rejected', reason='「雨」誤譯為「雪」。此外「そこで」漏了因果。',
                         evidence=dict(unit_id='u', quote='そこで帰った。'))
        self.context = dict(current_translation='舊稿'+self.mark+'舊稿', candidate=self.base,
                            prior_checks={'audit':[dict(self.vote, verdict='approved')],
                                          'recheck':[self.vote]})

    def projection(self, text):
        self.context['obligations'] = issues.build(self.unit,self.context)
        return issues.project(self.unit,self.context,text)

    def receipt(self, items):
        rows = [dict(issue_id=x['issue_id'], verdict='approved', reason='已逐字對應',
                     source_quote=x['quote'], translation_quote=x['translation']) for x in items]
        return dict(verdict='approved', issue_verdicts=rows)

    def test_recheck_can_target_current_instead_of_candidate(self):
        current = self.context['current_translation']
        self.vote.update(target_hash=fingerprint(current),target_version=check_targets.version('recheck','unit:u',current))
        self.assertTrue(all(i['changed'] for i in self.projection(self.base)))
        self.assertTrue(all(i['changed'] is False for i in self.projection(current)))

    def test_multiple_locations_and_previously_omitted_meaning(self):
        items = self.projection(self.base.replace('雪','雨'))
        self.assertEqual([(x['part'],x['kind'],x['changed']) for x in items],
                         [(1,'omission',False),(2,'translation',True),(2,'translation',True)])
        self.assertEqual(len({x['issue_id'] for x in items}), 3)
        self.assertTrue(all('reason' not in x and 'verdict' not in x for x in items))
        with self.assertRaises(ValueError):
            issues.validate(items,self.receipt(items))
        updated = self.projection(self.fixed)
        self.assertEqual([x['issue_id'] for x in items],[x['issue_id'] for x in updated])
        issues.validate(updated,self.receipt(updated))
        self.vote['target_version'] = 'next'
        self.assertTrue(all(x['part'] is None for x in self.projection(self.fixed)))
        del self.vote['target_version']
        self.vote['target_hash'] = fingerprint(self.context['current_translation'])
        self.assertTrue(all(x['part'] is None for x in self.projection(self.fixed)))

    def test_many_matches_and_legacy_vote(self):
        self.unit['source_text'] = '雨'*10000+self.mark+'雨'
        self.vote.clear()
        self.vote.update(verdict='uncertain', reason='需核對', evidence={'quote':'雨'})
        items = self.projection(self.fixed)
        self.assertEqual(len(items),1)
        self.assertIsNone(items[0]['part'])
        self.vote['evidence']['start_cp'] = 9
        self.assertEqual(self.projection(self.fixed)[0]['source_cp'],[9,10])

    def test_fragments_and_separate_gaps(self):
        child = dict(self.vote,reason='需補譯',omissions=[{'quote':'そこで'},{'quote':'帰った'}])
        other = dict(self.vote,id='part:u:9-15:0-10',reason='不確定',verdict='uncertain',
                     evidence=dict(unit_id='u',quote='雨',start_cp=1))
        self.vote.update(child, fragment_decisions=[child,other,dict(child,verdict='approved')])
        items = self.projection(self.fixed)
        self.assertEqual([x['quote'] for x in items],['そこで','帰った','そこで帰った。','雨'])
        self.assertEqual(items[-1]['part'],2)
        self.assertEqual(items[-1]['source_cp'],[10,11])
        self.assertTrue(all('fragment_decisions' in x['path'] for x in self.context['obligations']))

    def test_separate_wording_does_not_receive_a_nearby_omission_flag(self):
        self.vote.update(reason='「そこで」有因果關係。漏了此處的連接，另將「雨」譯成冰雹。')
        self.assertEqual([x['kind'] for x in self.projection(self.fixed)],
                         ['omission','translation','translation'])

    def test_shared_sentence_does_not_hide_independent_phrases(self):
        self.vote['reason'] = '「そこで」漏譯。「帰った」時態不對。'
        items = self.projection(self.fixed)
        self.assertEqual([x['quote'] for x in items],['そこで帰った。','そこで','帰った'])
        self.assertEqual([x['kind'] for x in items],['omission','omission','translation'])

    def test_replay_and_evidence(self):
        items = self.projection(self.fixed)
        vote = self.receipt(items)
        stages = ['audit','recheck']
        self.assertEqual(issues.remaining(items,dict.fromkeys(stages,vote),stages),[])
        for change in [dict(issue_id=items[1]['issue_id']),dict(verdict='rejected'),
                       dict(source_quote='帰った'),dict(translation_quote='下雨了'),
                       dict(translation_quote='。'),dict(reason=' ')]:
            invalid = self.receipt(items)
            invalid['issue_verdicts'][0].update(change)
            with self.assertRaises(ValueError):
                issues.validate(items,invalid)
        for old in [{},dict(verdict='approved'),dict(vote,issue_verdicts=vote['issue_verdicts'][1:])]:
            self.assertEqual(issues.remaining(items,dict(audit=vote,recheck=old),stages),items)
        veto = self.receipt(items)
        veto['verdict'] = veto['issue_verdicts'][0]['verdict'] = 'rejected'
        self.assertEqual(issues.remaining(items,dict(audit=vote,recheck=veto),stages),items[:1])

    def test_unlocated_evidence_cannot_pass(self):
        self.vote.update(reason='引句不明',evidence=dict(unit_id='other',quote='雨'))
        items = self.projection(self.fixed)
        self.assertIsNone(items[0]['part'])
        vote = self.receipt(items)
        with self.assertRaises(ValueError):
            issues.validate(items,vote)
        vote['verdict'] = 'uncertain'
        vote['issue_verdicts'][0].update(verdict='uncertain',source_quote='')
        issues.validate(items,vote)
        self.assertEqual(issues.remaining(items,{'audit':vote},['audit']),items)
