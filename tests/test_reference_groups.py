"""A visual stack must never become an identity, a grant, or a batch of approvals."""
import unittest
from test_parallel_memory import Cases, item, memory, Conflict, pin, uid


class Groups(Cases):
    def test_quoted_name_and_narrative_mention_are_not_bulk_approved(self):
        zh=self.make('第一卷 序章\n冬野泉回過頭。\n')
        ja=self.make('第一巻 序章\n「冬野いずみ、待って！」\n','ja','original')
        scope=self.save_groups(self.pair(zh,ja),[1])
        row,=self.extract(self.packet(scope,0),[
            item('冬野泉','冬野泉',original='冬野いずみ',original_quote='冬野いずみ')])
        self.assertFalse(row['issue'])
        self.assertFalse(row['bulk_eligible'])
        self.assertIn('同一次提及',row['flags'][0])
        self.assertEqual(row['flags'],memory.detail(self.s,self.sid,pin(row))['flags'])
        self.assertRaises(Conflict,self.save,'decide',dict(batch=[pin(row)]))
        self.assertRaises(Conflict,self.approve,row)
        self.assertEqual(self.approve(row,confirmed=True,entity='new')['state'],'approved')

    def test_narration_after_a_quote_stays_eligible_on_both_sides(self):
        zh=self.make('第一卷 序章\n「明天呢？」冬野泉問。\n')
        ja=self.make('第一巻 序章\n「明日は？」と冬野いずみが聞いた。\n','ja','original')
        scope=self.save_groups(self.pair(zh,ja),[1])
        row,=self.extract(self.packet(scope,0),[
            item('冬野泉','冬野泉',original='冬野いずみ',original_quote='冬野いずみ')])
        self.assertTrue(row['bulk_eligible'])

    def test_count_physical_witnesses_and_refuse_stale_group(self):
        source=self.make('第一卷 序章\n霜月明站著。\n霜月明離開。\n有人叫他小明。\n')
        where=self.scope(source)
        first=item('霜月明','霜月明站著。')
        self.extract(self.packet(where,1),[first])
        self.extract(self.packet(where,1,2,3),[first,item('霜月明','霜月明離開。',2),
            item('小明','有人叫他小明。',3,kind='address',form='nickname')])
        page=memory.inventory(self.s,self.sid,dict(fold=True))
        self.assertEqual((page['matches'],page['total']),(4,2))
        row,=[r for r in page['items'] if 'entries' in r]
        self.assertEqual((row['entries'],row['appearances'],row['repeated']),(3,2,1))
        self.assertFalse(any(r['bulk_eligible'] for r in page['items']))
        distinct=memory.inventory(self.s,self.sid,dict(group=pin(row)))['items']
        self.assertEqual(len({r['id'] for r in distinct}),3)
        self.approve(row,confirmed=True,entity='new')
        self.assertRaises(Conflict,memory.inventory,self.s,self.sid,dict(group=pin(row)))
        again=memory.inventory(self.s,self.sid,dict(fold=True))
        self.assertEqual((again['matches'],again['total'],again['counts']['approved']),(4,3,1))

    def test_approve_only_checked_names_and_commit_one_receipt(self):
        source=self.make('第一卷 序章\n東野海和清水蕾碰面。\n「小海！」\n')
        self.extract(self.packet(self.scope(source),1,2),[item(x,'東野海和清水蕾碰面。') for x in ('東野海','清水蕾')]+[
            item('小海','「小海！」',2,form='nickname')])
        page=memory.inventory(self.s,self.sid,dict(fold=True))
        eligible=[r for r in page['items'] if r['bulk_eligible']]
        self.assertEqual(len(eligible),2)
        self.assertTrue(all(r['evidence'][0]['quote']=='東野海和清水蕾碰面。' for r in eligible))
        key=uid()
        params=dict(batch=[pin(r) for r in eligible])
        result=self.save('decide',params,key=key)
        self.assertEqual(result['id'],key)
        self.assertEqual(len(set(r['entity'] for r in result['items'])),2)
        self.assertEqual(self.save('decide',params,key=key),result)
        after=memory.inventory(self.s,self.sid,dict(fold=True))
        self.assertEqual((after['counts']['approved'],after['counts']['candidate']),(2,1))
        self.assertFalse(any(r['bindings'] for r in after['items']))


if __name__=='__main__':
    unittest.main()
