"""K06. No model process, external services, or user books."""
from test_parallel_memory import Cases, JP, ZH, align, item, runs, Conflict, uid, memory, pin, witness
from test_source_coverage import book
from unittest.mock import patch


class ReferenceVolume(Cases):
    def plan(self,scope):
        return runs.batches(self.s,self.sid,dict(scope=scope,whole=True))

    def attempt(self,packet,**values):
        body=dict(packet,confirmed=True,request_key=uid(),signature=self.preview(packet)['signature'],**values)
        with patch.object(runs.threading,'Thread',side_effect=AssertionError('must not dispatch')):
            self.assertRaises(Conflict,runs.start,self.s,self.root,self.sid,body)

    def test_volume_partition_resume_and_stale_start(self):
        source=self.make(ZH+'第一卷 第一章\n'+'\n'.join(f'這是第{i}次來。' for i in range(9))+
                         '\n＊＊＊\n天色暗了。\n第二卷 序章\n此卷未選。')
        scope=self.scope(source)
        initial=self.plan(scope)
        self.assertEqual(initial['included'],[13])
        self.assertEqual(initial['eligible'],[13])
        self.assertNotIn('此卷未選',str(initial))
        self.assertEqual([len(g['selected']) for c in initial['chapters'] for g in c['groups']],[3,8,1,1])
        self.assertNotIn('天色暗了',str(initial))
        self.assertEqual(self.s.db.execute('SELECT count(*) FROM reference_runs').fetchone()[0],0)
        first=initial['chapters'][0]['groups'][0]
        self.extract(self.packet(scope,1),[])
        self.restart()
        reopened=self.plan(scope)
        self.assertEqual(reopened['counts'],dict(completed=1,ready=4))
        self.assertEqual(reopened['chapters'][0]['groups'][0]['metrics']['candidates'],0)
        self.assertEqual(reopened['coverage']['zero'],1)
        self.assertEqual(reopened['coverage']['saved'],[1])
        self.assertEqual(reopened['coverage']['by_state']['ready'],[12])
        self.attempt(dict(scope=scope,selected=first['selected']),planned=True)
        for c in reopened['chapters']:
            for group in c['groups']:
                if group['state']=='ready':
                    params=dict(scope=c['scope'],selected=group['selected'])
                    self.assertEqual(self.preview(params)['signature'],group['signature'])

    def test_manual_selection_with_heading_keeps_its_body_receipt(self):
        scope=self.scope(self.make())
        self.extract(self.packet(scope,0,1),[])
        self.restart()
        plan=self.plan(scope)
        self.assertEqual(plan['coverage']['saved'],[1])
        self.assertEqual(plan['coverage']['by_state']['ready'],[2])
        self.assertEqual(plan['excluded_headings'],1)
        self.assertEqual(plan['chapters'][0]['groups'][0]['id'],self.run_id)
        self.attempt(self.packet(scope,1,2,3),planned=True)

    def test_stale_partial_overlap_outside_preview_stops_dispatch(self):
        scope=self.scope(self.make())
        self.extract(self.packet(scope,1,2),[])
        # A narrower old preview omits the first row of this receipt.
        self.attempt(self.packet(scope,2,3),planned=True)
        self.assertEqual(self.plan(scope)['coverage']['saved'],[2])

    def test_ruby_is_local_evidence_only_at_its_actual_occurrences(self):
        epub=book('<h1>第一巻 序章</h1><p>星の<ruby>鏡<rt>かがみ</rt></ruby>は鏡だ。</p>'
                  '<p>もう一枚も<ruby>鏡<rt>ミラー</rt></ruby>だ。</p>')
        src=self.make(epub,'ja','original')
        scope=self.scope(src)
        notes=[n for r in self.rows(scope) for n in r.get('local_readings',[])]
        self.assertEqual([(n['base'],n['reading'])for n in notes],[('鏡','かがみ'),('鏡','ミラー')])
        self.assertEqual((notes[0]['start_cp'],notes[0]['end_cp']),(2,3))
        self.assertNotEqual(notes[0]['block'],notes[1]['block'])
        group=self.plan(scope)['chapters'][0]['groups'][0]
        self.assertEqual(group['reading_count'],2)
        self.assertNotIn('ミラー',str(group))
        part=self.packet(scope,1)
        preview=self.preview(part)
        self.assertEqual(preview['local_readings'],notes[:1])
        self.assertNotIn('かがみ',str(preview['messages']))
        self.assertNotIn('ミラー',str(preview))
        rec,=self.extract(part,[item('星の鏡','星の鏡は鏡だ。',kind='term')])
        detail=memory.detail(self.s,self.sid,pin(rec))
        self.assertEqual(detail['rows'][0]['local_readings'],notes[:1])
        self.assertEqual(detail['item']['reading'],'')
        self.assertEqual(detail['state'],'candidate')
        self.assertNotIn('かがみ',str(detail['proof']))

    def test_clipped_and_non_japanese_annotations_do_not_leak(self):
        from types import SimpleNamespace
        notes=[dict(kind='ruby',cp=[1,3],reading='outside'),dict(kind='ruby',cp=[3,4],reading='つき')]
        b=SimpleNamespace(block='b',unit='',text='星月',ordinal=0,attachments=notes,origin_start=2)
        row=dict(other=[b],target=[])
        self.assertEqual(witness.local_readings(row,['zh-Hant','zh-Hans']),[])
        def visible():
            return [n['base']for n in witness.local_readings(row,['zh-Hant','ja'])]
        self.assertEqual(visible(),['月'])
        b.unit='work'
        notes[1]['cp']=[1,2]
        self.assertEqual(visible(),['月'])

    def test_alignment_revisions_keep_independent_receipts_not_withdrawn_ones(self):
        pairing=self.pair(self.make(),self.make(JP,'ja','original'))
        one=self.save_groups(pairing,[1])
        self.extract(self.packet(one,0),[])
        initial=self.plan(one)
        self.assertEqual((initial['included'],initial['eligible']),([1,1],[3,3]))
        self.assertEqual(initial['coverage']['unmatched'],[2,2])
        self.assertEqual(initial['coverage']['saved'],[1,1])
        other=self.save_groups(align.preview(self.s,self.sid,self.params),[2])
        self.assertEqual(self.plan(other)['counts'],dict(completed=1,ready=1))
        self.assertRaises(Conflict,self.plan,one)
        row=align.preview(self.s,self.sid,self.params)
        row['groups'][1]['state']='pending'
        self.save_groups(row)
        restored=self.save_groups(align.preview(self.s,self.sid,self.params),[1])
        self.assertEqual(self.plan(restored)['counts'],dict(ready=1))

    def test_unknown_remains_held_even_on_partial_reselection_and_merge(self):
        doc=self.save_groups(self.pair(self.make(),self.make(JP,'ja','original')),[1,2,3])
        def lost():
            raise OSError()
        self.extract(self.packet(doc,0,1),[],callback=lost,expected='unknown')
        self.attempt(self.packet(doc,0))
        self.attempt(self.packet(doc,1,2),planned=True)
        groups=align.preview(self.s,self.sid,self.params)
        first=groups['groups'][1]
        second=groups['groups'].pop(2)
        for side in ('left','right'):
            first[side]=first[side]+second[side]
        merged=self.save_groups(groups)
        self.assertEqual(self.plan(merged)['counts'],dict(unknown=1,ready=1))
        self.assertEqual(self.plan(merged)['coverage']['by_state']['unknown'],[2,2])
        self.assertEqual(self.plan(merged)['coverage']['saved'],[0,0])
        self.attempt(self.packet(merged,0))

    def test_full_candidate_batch_retained_and_oversized_row_visible(self):
        text='第一卷 序章\n'+'、'.join(f'星砂塔{i}' for i in range(8))+'。\n'+'星'*3601+'\n'
        scope=self.scope(self.make(text))
        self.extract(self.packet(scope,1),[item(f'星砂塔{i}',f'星砂塔{i}',kind='term')for i in range(8)])
        self.assertEqual(self.plan(scope)['counts'],dict(limit=1,blocked=1))
        self.assertEqual(self.plan(scope)['coverage']['saturated'],1)
        self.assertEqual(self.plan(scope)['coverage']['by_state']['blocked'],[1])
