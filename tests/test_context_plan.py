import re,sys,unittest,json,sqlite3,threading
from types import SimpleNamespace
from unittest.mock import patch
from pathlib import Path
sys.path.insert(0,str(Path(__file__).resolve().parents[1]/'core'))
from context_plan import sentence_windows,expand_lines,merge_lines
from input_integrity import InputBlocked
import galtransl_wire,sakura_wire
import context_plan,review_provider

class ContextPlanTests(unittest.TestCase):
    def test_delivery_diagnostics_count_rereads_without_storing_payload(self):
        store=SimpleNamespace(db=sqlite3.connect(':memory:'))
        result={'text':'不要額外保存這份原文'};args={'request_id':'r','query':'私人搜尋字串'}
        for _ in range(2):context_plan.charge_read(store,'r','epub_review_memory',args,result)
        context_plan.charge_read(store,'other','epub_review_memory',args,result)
        context_plan.blocked_read(store,'r','epub_review_source')
        context_plan.blocked_read(store,'r','epub_review_source')
        context_plan.blocked_read(store,'r','epub_submit_candidates')
        summary=context_plan.delivery_summary(store,'r')
        self.assertEqual(summary['blocked_calls'],2)
        self.assertEqual(summary['blocked_tools'],{'epub_review_source':2})
        self.assertEqual(summary['calls'],2);self.assertEqual(summary['repeated_calls'],1)
        self.assertEqual(summary['repeated_bytes'],(summary['argument_bytes']+summary['response_bytes'])//2)
        self.assertIsNone(summary['token_count']);self.assertFalse(summary['hidden_provider_context_included'])
        saved=store.db.execute('SELECT * FROM context_tool_reads').fetchall()
        self.assertNotIn(args['query'],str(saved));self.assertNotIn(result['text'],str(saved))
        self.assertEqual(context_plan.delivery_summary(store,'missing')['calls'],0)
        store.db.close()
    def test_budget_reports_unknown_capacity_and_reserves_explicit_window(self):
        default=context_plan.budgets({})
        self.assertIsNone(default['model_context_tokens'])
        self.assertEqual(default['context_limit_source'],'not_reported')
        self.assertEqual(default['estimate_method'],'utf8_byte_proxy_not_tokenizer')
        explicit=context_plan.budgets({'context_window_tokens':1000,'output_reserve_tokens':200,'input_budget_tokens':900})
        self.assertEqual(explicit['effective_input_budget_tokens'],800)
        with self.assertRaises(InputBlocked):context_plan.budgets({'context_window_tokens':100,'output_reserve_tokens':100})
    def test_total_conversation_and_cumulative_calls_are_bounded(self):
        payload={'messages':[{'role':'user','content':'日文'*20}]};n=context_plan.size(payload)
        budget=context_plan.ConversationBudget({'input_budget_tokens':n,'max_total_input_tokens':n*2})
        budget.before_call(payload);budget.before_call(payload)
        with self.assertRaises(InputBlocked):budget.before_call(payload)
        with self.assertRaises(InputBlocked):context_plan.ConversationBudget({'input_budget_tokens':n-1}).before_call(payload)
    def test_plan_keeps_mandatory_refs_and_does_not_claim_delivery(self):
        snap={'unit_id':'u','source_text':'本文','book_guidance':[{'text':'必要規則'}],'previous_chapter_summary':{'summary':'前情'},'_private':'秘密'}
        plan=context_plan.build(snap,{},request_id='r',book_id='b')
        fields={r['field']:r for r in plan['context_refs']}
        self.assertNotIn('_private',fields)
        self.assertEqual(fields['book_guidance']['requirement'],'mandatory')
        self.assertEqual(fields['previous_chapter_summary']['requirement'],'optional')
        self.assertEqual(plan['omitted_optional_refs'],[])
        self.assertEqual(plan['scope']['target_unit_ids'],['u'])
    def test_mcp_pages_are_charged_together_including_rereads(self):
        store=SimpleNamespace(db=sqlite3.connect(':memory:'));args={'request_id':'r'};result={'text':'來源文字'}
        from evidence_paging import envelope_bytes
        amount=envelope_bytes(result)+context_plan.size(['epub_get_review_text',args])
        plan=context_plan.build({}, {'input_budget_tokens':amount},request_id='r')
        context_plan.save(store,'r',plan)
        context_plan.charge_read(store,'r','epub_get_review_text',args,result)
        with self.assertRaises(InputBlocked):context_plan.charge_read(store,'r','epub_get_review_text',args,result)
        self.assertEqual(store.db.execute('SELECT calls FROM context_delivery_usage').fetchone()[0],1)
        store.db.close()
    def test_zero_exploration_still_allows_integrity_round_and_blocks_truncated_output(self):
        snap={'task':'review_chapters','max_lookup_calls':0,'_transport_limits':{'version':'bounded_legacy.1'},'output_contract':'測試','draft_chapters':[]}
        replies=[{'choices':[{'message':{'content':json.dumps({'need_source':[{'unit_id':'u','offset':0}]})}}]},
                 {'choices':[{'message':{'content':'{"done":true}'}}]}]
        with patch.object(review_provider,'api_call',side_effect=replies) as call:
            value=review_provider.review_api({'backend':'chat','model':'m'},snap,lambda *args:{'text':'完整原文','next_offset':None},lambda data:None,threading.Event())
        self.assertTrue(json.loads(value)['done']);self.assertEqual(call.call_count,2)
        reply={'choices':[{'message':{'content':'{"done":true}'},'finish_reason':'length'}]}
        with patch.object(review_provider,'api_call',return_value=reply),self.assertRaises(InputBlocked) as cm:
            review_provider.review_api({'backend':'chat','model':'m'},snap,None,lambda data:None,threading.Event())
        self.assertEqual(cm.exception.code,'OUTPUT_TRUNCATED')
    def test_input_overflow_stops_before_provider_call(self):
        snap={'max_lookup_calls':0,'output_contract':'必要指示'*100,'draft_chapters':[]}
        with patch.object(review_provider,'api_call') as call,self.assertRaises(InputBlocked):
            review_provider.review_api({'backend':'chat','model':'m','input_budget_tokens':100},snap,None,lambda data:None,threading.Event())
        call.assert_not_called()
    def test_windows_are_exact_and_do_not_redefine_original_lines(self):
        lines=['始まり。「次の文！」その次。'*20,'最後の行。']
        plan=expand_lines(lines,lambda t:len(t.encode('utf8'))<=100)
        self.assertGreater(len(plan['lines']),len(lines))
        self.assertEqual(merge_lines(plan,plan['lines']),lines)
        for i,line in enumerate(lines):
            cursor=0
            for row in (r for r in plan['mapping'] if r['line']==i):
                self.assertEqual(row['start_cp'],cursor)
                self.assertEqual(line[row['start_cp']:row['end_cp']],row['text'])
                cursor=row['end_cp']
            self.assertEqual(cursor,len(line))
    def test_mandatory_overflow_and_unsplittable_sentence_never_truncate(self):
        with self.assertRaises(InputBlocked):sentence_windows('本文。',lambda t:False)
        self.assertEqual(''.join(w['text'] for w in sentence_windows('長'*100,lambda t:len(t)<10)),'長'*100)
        with self.assertRaises(InputBlocked):sentence_windows('[[deadbeef:1234]]',lambda t:len(t)<10)
        with self.assertRaises(InputBlocked):merge_lines({'owners':[0,0],'original_lines':1},['一部'])
    def test_local_adapters_split_long_paragraph_and_restore_line_count(self):
        lines=['短い文章です。'*900,'終わり。'];config={'model':'test','base_url':'http://127.0.0.1:11434/v1'}
        for module in (galtransl_wire,sakura_wire):
            prompts=[]
            def call(*args,**kwargs):
                body=args[2];prompt=body['prompt'];prompts.append(prompt)
                marker='正文：\n' if module is galtransl_wire else '将下面的日文文本翻译成中文：'
                source=prompt.split(marker,1)[1].split('<|im_end|>',1)[0]
                return {'done':True,'done_reason':'stop','response':source,'prompt_eval_count':1,'eval_count':1}
            result,usage=module.translate(config,{},'指示',lines,call,re.compile('NEVER'))
            self.assertEqual(result,'\n'.join(lines))
            self.assertGreater(len(prompts),1)
            self.assertTrue(all(len(p.encode('utf8'))<=module.LIMIT for p in prompts))
            self.assertEqual(usage['total_tokens'],2*len(prompts))
    def test_fragment_offsets_preserve_approved_forms_tokens_and_unicode(self):
        from context_plan import safe_boundaries
        clusters=['か\u3099','👩\u200d👩\u200d👧\u200d👧','🇹🇼','👍🏽','\r\n']
        for cluster in clusters:self.assertEqual(safe_boundaries(cluster),[len(cluster)])
        text=('「赤い、シゲさんが'+''.join(clusters)+'[[deadbeef:12]]'+'長'*80+'」')*3
        plan=expand_lines([text,''],lambda t:len(t.encode('utf8'))<=110,['シゲさん'])
        self.assertEqual(merge_lines(plan,plan['lines']),[text,''])
        self.assertTrue(any(r['boundary_kind']=='fragment' for r in plan['mapping']))
        for token in clusters+['シゲさん','[[deadbeef:12]]']:
            self.assertEqual(sum(s.count(token) for s in plan['lines']),text.count(token))
        plan['mapping'][1]['start_cp']+=1
        with self.assertRaises(InputBlocked):merge_lines(plan,plan['lines'])
    def test_local_adapters_translate_single_long_sentence_without_truncation(self):
        config={'model':'test','base_url':'http://127.0.0.1:11434/v1'}
        source='「'+('長い言葉をつなぐ、シゲさんが歩く'*300)+'」'
        assignment={'source_text':source,'terms':[{'source':'シゲさん','target':'阿茂先生'}]}
        for module in (galtransl_wire,sakura_wire):
            prompts=[]
            def call(*args,**kwargs):
                prompt=args[2]['prompt'];prompts.append(prompt)
                marker='正文：\n' if module is galtransl_wire else '将下面的日文文本根据对应关系和备注翻译成中文：'
                text=prompt.split(marker,1)[1].split('<|im_end|>',1)[0]
                return {'done':True,'done_reason':'stop','response':text}
            result,_=module.translate(config,assignment,'逐行翻譯',[source],call,re.compile('NEVER'))
            self.assertEqual(result,source)
            self.assertGreater(len(prompts),1)
            self.assertTrue(all(len(p.encode('utf8'))<=module.LIMIT for p in prompts))

if __name__=='__main__':unittest.main()
