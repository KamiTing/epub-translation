import re,sys,unittest
from pathlib import Path
sys.path.insert(0,str(Path(__file__).resolve().parents[1]/'core'))
from usage import OllamaUsage,normalize
import output_adapter,galtransl_wire,sakura_wire

class LocalUsageTests(unittest.TestCase):
    def test_missing_and_invalid_counters_are_not_zero(self):
        for invalid in (None,True,-1,'3'):
            usage=OllamaUsage().add({'prompt_eval_count':invalid,'eval_count':2})
            self.assertIsNone(usage['prompt_tokens']);self.assertIsNone(usage['total_tokens'])
            self.assertFalse(normalize(usage)['known'])
            self.assertEqual(normalize(usage)['unreported_calls']['prompt_tokens'],1)
    def test_retries_accumulate_and_missing_counter_remains_unknown(self):
        total=OllamaUsage()
        total.add({'prompt_eval_count':4,'eval_count':2})
        total.add({'prompt_eval_count':5})
        value=total.add({'prompt_eval_count':3,'eval_count':1})
        self.assertEqual(value['prompt_tokens'],12)
        self.assertIsNone(value['completion_tokens']);self.assertIsNone(value['total_tokens'])
        self.assertEqual(value['reported_subtotals']['completion_tokens'],3)
        self.assertEqual(value['calls'],3)
        self.assertEqual(normalize(value)['reported_subtotals'],value['reported_subtotals'])
    def test_real_zero_is_known_but_no_call_is_unknown(self):
        total=OllamaUsage();self.assertIsNone(total.value()['total_tokens'])
        value=total.add({'prompt_eval_count':0,'eval_count':0})
        self.assertEqual(value['total_tokens'],0);self.assertTrue(normalize(value)['known'])
    def test_native_structured_reply_does_not_fabricate_usage(self):
        config={'backend':'chat','model':'local','base_url':'http://localhost:11434/v1'}
        response=output_adapter.structured_local(config,{'task':'translate'},'正文',lambda *a,**k:{'done':True,'done_reason':'stop','message':{'content':'譯文'}})
        self.assertFalse(normalize(response['usage'])['known'])
        self.assertIsNone(response['usage']['total_tokens'])
    def test_failed_plain_calls_still_report_actual_usage(self):
        for wire in (galtransl_wire,sakura_wire):
            saved=[]
            config={'model':'local','base_url':'http://localhost:11434/v1','_usage_callback':saved.append}
            with self.assertRaises(ValueError):
                wire.translate(config,{},'指示',['原文'],lambda *a,**k:{'done':True,'done_reason':'length','response':'未完成','prompt_eval_count':5,'eval_count':3},re.compile('unused'))
            # The two-character parent is retried as one-character children;
            # the first child still truncates and cannot be split any further.
            self.assertEqual(saved[-1]['total_tokens'],16)
            self.assertEqual(saved[-1]['calls'],2)

if __name__=='__main__':unittest.main()
