"""Synthetic fixtures. Real model trials and novel text stay outside this suite."""
import json
from pathlib import Path
import sys
import tempfile
import unittest
from unittest.mock import patch

sys.path.insert(0,str(Path(__file__).resolve().parents[1]/'core'))
import basalt_draft
import context_positions
import context_preview
import draft_signals
import draft_wire
import epub
import inline_draft
import inline_groups
from input_integrity import InputBlocked
import provider_projection
import providers
import segmentation
import series_source
from store import Store
from test_formatter import volume
from test_inline_groups import config, request, response, paragraph


def chat(text,reason='stop'):
    return dict(choices=[dict(message=dict(content=text),finish_reason=reason)],
                usage=dict(prompt_tokens=10,completion_tokens=6,
                           prompt_tokens_details=dict(cached_tokens=3),
                           completion_tokens_details=dict(reasoning_tokens=1)))


def translated(lines,start=1,**extras):
    return json.dumps(dict(translations=[dict(id=i,text=t) for i,t in enumerate(lines,start)],**extras),ensure_ascii=False)


def data(body):
    return json.loads((body.get('messages') or body.get('input'))[-1]['content'])


def scene(body,before='鍵はなくした。',after='扉が開いた。'):
    return f'<section><p>{before}</p></section><section>{body}</section><section><p>{after}</p></section>'


class DraftDelivery(unittest.TestCase):
    def setUp(self):
        tmp=tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.store=Store(Path(tmp.name)/'books')
        self.addCleanup(self.store.db.close)
        self.book=self.store.import_book(volume(scene('<p>「ルナ？」</p><p>「はい。」</p>')),'ja')
        self.units=[self.store.unit(x['id']) for x in self.store.units(self.book)['items']]
        self.u=self.units[1]

    def run_wire(self,answers,mode='structured',unit=None,*,settings=None,**kw):
        unit=unit or self.u
        cfg=dict(config(mode),**(settings or {}))
        self.inputs=[]
        self.traces=[]
        self.usage=[]
        cfg.update(_usage_callback=self.usage.append,_artifact_callback=lambda k,v:self.traces.append((k,v)))
        cfg=inline_draft.bind(self.store,unit,cfg) if unit.get('book') else dict(cfg,_format_unit=unit)
        answers=iter(answers)

        def one(base,route,payload,*args,**kwargs):
            self.inputs.append((base,route,payload))
            self.assertNotRegex(json.dumps(payload,ensure_ascii=False),segmentation.MARKER)
            result=next(answers)
            if isinstance(result,Exception):
                raise result
            return result(payload) if callable(result) else result

        with patch.object(providers,'api_call',new=one):
            result=providers.translate_api(cfg,request(unit,**kw))
        self.inline=dict(self.traces)['aligned_output']['inline']
        return result

    def test_scoped_ids_schema_and_readonly_source_only(self):
        store=self.store
        store.revision(self.units[0],'這是舊譯，不能給模型。','機器',select=True,expected=0)
        for mode in ('structured','legacy'):
            with self.subTest(mode=mode):
                result=self.run_wire([chat(translated(['「露娜？」','「是的。」']))],mode)
                self.assertEqual(segmentation.split_parts(self.u,result),['「露娜？」','「是的。」'])
                body=self.inputs[0][2]
                self.assertEqual('response_format' in body,mode=='structured')
                obj=data(body)
                self.assertEqual([obj['before'],obj['after']],['鍵はなくした。','扉が開いた。'])
                self.assertEqual(obj['targets'],[dict(id=1,text='「ルナ？」'),dict(id=2,text='「はい。」')])
                self.assertNotIn('舊譯',str(body))
                self.assertNotIn(self.u['id'],str(body))
                self.assertEqual(self.usage[-1]['prompt_tokens_details'],{'cached_tokens':3})
                self.assertEqual(self.usage[-1]['completion_tokens_details'],{'reasoning_tokens':1})

    def test_plain_never_sends_readonly_and_uses_same_local_cap(self):
        settings=dict(base_url=basalt_draft.BASE,model=basalt_draft.MODEL,output_reserve_tokens=300)
        text=self.run_wire([chat('「露娜？」\n「是的。」')],'plain',settings=settings)
        self.assertEqual(segmentation.split_parts(self.u,text),['「露娜？」','「是的。」'])
        body=self.inputs[0][2]
        self.assertNotIn('鍵は',str(body))
        self.assertNotIn('扉が',str(body))
        self.assertFalse(body['enable_thinking'])
        self.assertEqual(body['max_tokens'],300)
        self.assertNotIn('response_format',body)

    def test_neighbours_do_not_cross_locked_rows_scenes_or_reveals(self):
        unit=self.u
        with self.store.db:
            self.store.db.execute('UPDATE units SET locked=1 WHERE id=?',(self.units[0]['id'],))
        cfg=inline_draft.bind(self.store,unit,config('structured'))
        import draft_context
        def relevant(near):
            return draft_context.for_group(near,inline_groups.plan(unit).groups[0])
        self.assertEqual(set(relevant(cfg['_format_near'])),{'after'})
        following=dict(self.units[2],hard_break_before=True)
        self.assertFalse(relevant(draft_context.neighbours(unit,[following],[])))
        for after in ('＊　＊　＊','実は彼は王子だった。'):
            other=dict(self.units[2],source_text=after,source_sha256=epub.digest(after.encode()))
            self.assertFalse(relevant(draft_context.neighbours(unit,[other],[])))
        rule=dict(eligible_mentions=[dict(unit_id=unit['id'],minimum_cp=len(unit['source_text']))])
        self.assertFalse(relevant(draft_context.neighbours(unit,[self.units[2]],[rule])))

    def test_only_complete_ordered_targets_can_be_saved(self):
        good=translated(['好。','好的。'])
        for value in (good.replace('"id": 2','"id": 1'),good.replace('"id": 1','"id": true'),
                      good.replace('"id": 1','"id": 3'),good.replace('"id": 1','"id": 9,"id": 1'),
                      good[:-1],translated(['譯文']),translated(['鍵はなくした。','是。']),
                      translated(['額外\n一行','是。']),translated(['<think>123','是。']),
                      translated(['一','二','三']),translated(['  ','是。']),
                      translated(['一','二'],before='注入')):
            with self.subTest(value=value),self.assertRaises(InputBlocked):
                self.run_wire([chat(value)])
            self.assertNotIn('aligned_output',dict(self.traces))
        for reason in ('content_filter','tool_calls','unknown'):
            with self.subTest(reason=reason),self.assertRaises(InputBlocked):
                self.run_wire([chat(good,reason)])
        self.assertFalse(self.store.revisions(self.u['id']))

    def test_only_truncated_suffix_is_sent_and_resume_does_not_retranslate(self):
        state={}
        def save(key,value=None):
            if value is None:
                return state.get(key)
            state[key]=value
        opts={'_fragment_checkpoint':save}
        cut='{"translations":[{"id":1,"text":"「露娜？」"},{"id":2,"text":"缺'
        with self.assertRaisesRegex(RuntimeError,'暫停'):
            self.run_wire([chat(cut,'length'),RuntimeError('暫停')],settings=opts)
        self.assertEqual(data(self.inputs[1][2])['targets'],[dict(id=2,text='「はい。」')])
        self.assertNotIn('aligned_output',dict(self.traces))
        result=self.run_wire([chat(translated(['「是的。」'],2))],settings=opts)
        self.assertEqual(len(self.inputs),1)
        self.assertEqual(segmentation.split_parts(self.u,result),['「露娜？」','「是的。」'])
        self.assertEqual(self.usage[-1]['reused_fragments'],1)
        self.assertEqual(self.run_wire([],settings=opts),result)
        self.assertFalse(self.inputs)
        self.assertEqual(self.usage[-1]['calls'],0)

    def test_incomplete_trailer_is_not_a_complete_reply(self):
        for item in ('{"translations":[{"id":2,"text":"錯了。"},',
                     translated(['翻譯一','翻譯二'])[:-1]):
            with self.assertRaises(InputBlocked):
                self.run_wire([chat(item,'length')])
            self.assertEqual(len(self.inputs),1)

    def test_plain_replans_only_the_failed_window_and_persists_siblings(self):
        state={}
        def save(key,value=None):
            if value is None:
                return state.get(key)
            state[key]=value
        opts={'_fragment_checkpoint':save}
        with self.assertRaises(TimeoutError):
            self.run_wire([chat('不能採用','length'),chat('「露娜？」'),TimeoutError()],'plain',settings=opts)
        self.assertNotIn('aligned_output',dict(self.traces))
        self.assertEqual(self.usage[-1]['calls'],3)
        self.assertIsNone(self.usage[-1]['total_tokens'])
        result=self.run_wire([chat('「是。」')],'plain',settings=opts)
        self.assertNotIn('ルナ',str(self.inputs))
        self.assertEqual(segmentation.split_parts(self.u,result),['「露娜？」','「是。」'])
        self.assertEqual(self.usage[-1]['reused_fragments'],1)

    def test_native_schema_fits_before_dispatch_and_merges_multiple_windows(self):
        unit=paragraph('静かな夜でした。'*310)
        def answer(body):
            self.assertEqual(body['options']['num_ctx'],8192)
            self.assertEqual(body['options']['num_predict'],1024)
            self.assertFalse(body['think'])
            self.assertLessEqual(len(draft_wire.dump(body['messages']).encode()),6800)
            row=data(body)['targets'][0]
            return dict(done=True,done_reason='stop',message=dict(content=translated(
                            [row['text'].replace('静かな夜でした。','夜色寂靜。')],row['id'],doubts=[],names=[])),
                        prompt_eval_count=101,eval_count=41)
        out=self.run_wire([answer]*12,unit=unit,settings={'base_url':'http://127.0.0.1:11434/v1'},draft_signals_requested=True)
        self.assertGreater(len(self.inputs),1)
        self.assertEqual(json.loads(out)['text'],'夜色寂靜。'*310)
        self.assertTrue(all(r=='chat' for _,r,_ in self.inputs))
        self.assertEqual(self.usage[-1]['prompt_tokens'],101*len(self.inputs))

    def test_evidence_must_be_grounded_in_the_same_translated_row(self):
        name=dict(source='ルナ',target='露娜',evidence='「ルナ？」')
        doubt=dict(kind='稱呼',reason='親疏未明',evidence='ルナ')
        text=translated(['「露娜？」','「是。」'],names=[name,name,dict(name,target='是'),
            dict(name,source='鍵',target='鎖匙',evidence='鍵はなくした。')],doubts=[doubt,doubt])
        value=self.run_wire([chat(text)],draft_signals_requested=True)
        _,signals=draft_signals.parse(value,self.u)
        self.assertEqual(signals,dict(reported=True,doubts=[doubt],names=[name]))
        self.assertNotIn('親疏未明',json.loads(value)['text'])

    def test_responses_schema_and_usage_and_explicit_truncation(self):
        def reply(text,complete=True):
            return dict(status='completed' if complete else 'incomplete',
                        incomplete_details=None if complete else dict(reason='max_output_tokens'),
                        output=[dict(content=[dict(type='output_text',text=text)])],
                        usage=dict(input_tokens=10,output_tokens=5))
        result=self.run_wire([reply('{"translations":[{"id":1,"text":"「露娜？」"},',False),
                              reply(translated(['「好。」'],2))],settings=dict(backend='responses'))
        self.assertEqual(segmentation.split_parts(self.u,result),['「露娜？」','「好。」'])
        self.assertEqual([r for _,r,_ in self.inputs],['responses','responses'])
        self.assertEqual(self.inputs[0][2]['text']['format']['type'],'json_schema')
        self.assertEqual(self.usage[-1]['total_tokens'],30)

    def test_unknown_usage_and_remote_refusal_are_not_retried(self):
        with self.assertRaises(InputBlocked):
            self.run_wire([dict(choices=[dict(message=dict(refusal='拒絕'),finish_reason='stop')])])
        self.assertEqual(len(self.inputs),1)
        self.assertIsNone(self.usage[-1]['total_tokens'])
        self.assertFalse(self.store.revisions(self.u['id']))

    def test_no_space_for_required_rules_never_sends_partial_prompt(self):
        with self.assertRaises(InputBlocked):
            self.run_wire([],settings=dict(input_budget_tokens=500),book_guidance=['必要要求'*1000])
        self.assertFalse(self.inputs)

    def test_adjacent_phonetic_kanji_keep_complete_sentence_without_fake_alignment(self):
        original=('<p><ruby>親<rt>した</rt></ruby><ruby>友<rt>ゆう</rt></ruby>が来た。</p>'
                  '<p>遠くの<ruby>雲<rt>くも</rt></ruby>を見ていた。</p>')
        bid=self.store.import_book(volume(original),'ja')
        unit=self.store.unit(self.store.units(bid)['items'][0]['id'])
        for mode in ('sakura','galtransl','plain','legacy','structured'):
            expected=['好朋友來了。','看著遠處的白雲。']
            if mode in ('sakura','galtransl'):
                answer=response('好朋友来了。\n看着远处的白云。')
            else:
                answer=chat('\n'.join(expected) if mode=='plain' else translated(expected))
            value=self.run_wire([answer],mode,unit)
            self.assertEqual(len(self.inputs),1)
            self.assertEqual(self.inline['local_retries'],[])
            self.assertEqual([n['draft_cp'] for n in self.inline['annotations']],[None,None,[6,7]])
            self.assertEqual([context_positions.inline_text(s,p['mapping'])[0] for s,p in
                              zip(segmentation.split_parts(unit,value),unit['parts'],strict=True)],expected)
        with self.store.db:
            provider_projection.save(self.store,'rid','aligned_output',dict(self.traces)['aligned_output'])
        self.store.revision(unit,value,'機器','rid',select=True,expected=0)
        a,b=context_positions.load(self.store,bid,0)[2]
        self.assertIsNone(a.aligned(0,1))
        self.assertEqual(b.draft_at(b.aligned(3,4)),'雲')
        rows=context_preview.preview(self.store,bid,dict(stage='understand',unit=unit['id'],chapter=0))['targets']
        self.assertTrue(rows[0]['ruby'][0]['source_only'])
        for bilingual in (False,True):
            data,missing=self.store.export(bid,bilingual,False)
            self.assertFalse(missing)
            files=epub.container(data)
            _,root=series_source.content(files,series_source.package(files)[3][0]['path'])
            ruby=[x for x in root.iter() if epub.local(x)=='ruby']
            self.assertFalse(any(not series_source.text(x).strip() for x in ruby))
            self.assertIn('好朋友來了。',series_source.text(root))
            self.assertEqual(sum(epub.local(x)=='rt' for x in root.iter()),3 if bilingual else 0)

    def test_no_generalization_to_emphasis_semantic_ruby_or_links(self):
        for inner in ('<ruby>王<rt>・・</rt></ruby>','<ruby>王<rt>アーク</rt></ruby>',
                      '<ruby class="special">王<rt>おう</rt></ruby>',
                      '<a href="#n"><ruby>王<rt>おう</rt></ruby></a>'):
            u=paragraph('あの'+inner+'だ。')
            plan=inline_groups.plan(u)
            self.assertFalse(inline_groups.phonetic_only(plan.lines[0],u,plan.annotations))

    def test_source_truncation_is_never_an_output_retry(self):
        for mode in ('sakura','galtransl','structured','legacy','plain'):
            with self.subTest(mode=mode):
                answer=(response('「露娜？」\n「好。」') if mode in ('sakura','galtransl') else
                        chat(translated(['「露娜？」','「好。」'])))
                with self.assertRaises(InputBlocked) as e:
                    self.run_wire([dict(answer,truncated=True)],mode)
                self.assertEqual(e.exception.input_state,'known_truncated')
                self.assertEqual(len(self.inputs),1)
                self.assertNotIn('aligned_output',dict(self.traces))

    def test_cut_before_signal_tail_does_not_claim_full_evidence(self):
        registered=[]
        first=chat('{"translations":[{"id":1,"text":"「露娜？」"},{"id":2,','length')
        second=chat(translated(['「好。」'],2,doubts=[dict(kind='語氣',reason='尚待確認',evidence='はい')],names=[]))
        text=self.run_wire([first,second],settings={'_signals_incomplete':lambda:registered.append(True)},
                           draft_signals_requested=True)
        self.assertEqual(registered,[True])
        self.assertEqual(self.inline['signal_coverage'],dict(fragments=2,unreported=1))
        reply,signals=draft_signals.parse(text,self.u)
        self.assertEqual(signals['doubts'][0]['evidence'],'はい')
        self.assertFalse(signals['reported'])
        self.assertEqual(segmentation.split_parts(self.u,reply),['「露娜？」','「好。」'])

    def test_context_drop_is_optional_and_never_cuts_the_targets(self):
        answer=chat(translated(['「露娜？」','「好。」']))
        self.run_wire([answer])
        budget=draft_wire.context_plan.size(self.inputs[0][2])-1
        self.run_wire([answer],settings={'input_budget_tokens':budget})
        body=self.inputs[0][2]
        self.assertNotIn('after',data(body))
        self.assertEqual([r['text'] for r in data(body)['targets']],['「ルナ？」','「はい。」'])
        self.assertLessEqual(draft_wire.context_plan.size(body),budget)

    def test_basalt_accounts_to_the_app_runtime_only(self):
        work=Path(self.store.path).parent/'app'
        work.mkdir()
        with patch.object(basalt_draft,'_process',None),patch.object(basalt_draft,'_health',return_value=None), \
                patch.object(basalt_draft,'_wait_ready'),patch.object(Path,'is_file',return_value=True), \
                patch.object(basalt_draft.subprocess,'Popen') as launch:
            basalt_draft.ensure(work)
            argv=launch.call_args.args[0]
            stats=Path(argv[argv.index('--totals-file')+1])
            self.assertEqual(stats.parent,(work/'.runtime/basalt-draft').resolve())
            self.assertNotEqual(stats.parent,Path(argv[argv.index('--config')+1]).parent)
            self.assertEqual(stats.name,'usage.totals.json')

    def test_llama_limit_is_not_a_normal_stop(self):
        first=dict(stop=True,content='省略。',stop_type='limit')
        value=self.run_wire([first,response('「露娜？」'),response('「好。」')],'sakura')
        self.assertNotIn('省略',value)
        self.assertEqual(len(self.inputs),3)


if __name__=='__main__':
    unittest.main()
