import json,pathlib,re,sqlite3,sys,tempfile,unittest
from types import SimpleNamespace
sys.path.insert(0,str(pathlib.Path(__file__).resolve().parents[1]/'core'))
import translation_fragments as fragments,sakura_wire,galtransl_wire
from providers import ProviderError
from usage import normalize

class FragmentTests(unittest.TestCase):
 def setUp(self):
  self.tmp=tempfile.TemporaryDirectory();self.path=pathlib.Path(self.tmp.name)/'state.db'
  self.db=sqlite3.connect(self.path);self.scope='run:one';self.request='first'
 def tearDown(self):self.db.close();self.tmp.cleanup()
 def checkpoint(self,key,value=None):
  with self.db:return fragments.access(SimpleNamespace(db=self.db),self.scope,self.request,key,value)
 def config(self):return {'model':'test','base_url':'http://localhost:11434/v1','_fragment_checkpoint':self.checkpoint}
 def source(self,module,body):
  marker='正文：\n' if module is galtransl_wire else '将下面的日文文本翻译成中文：'
  return body['prompt'].split(marker,1)[1].split('<|im_end|>',1)[0]
 def reply(self,text,reason='stop'):
  return {'done':True,'done_reason':reason,'response':text,'prompt_eval_count':2,'eval_count':1}
 def test_restart_only_calls_missing_child_and_preserves_known_usage(self):
  for module in (sakura_wire,galtransl_wire):
   with self.subTest(module=module.__name__):
    self.scope=module.__name__;calls=[];failed=[False]
    def call(*args,**kwargs):
     source=self.source(module,args[2]);calls.append(source)
     if '\n' in source:return self.reply('截斷半成品','length')
     if source=='後半' and not failed[0]:failed[0]=True;raise ProviderError('known HTTP 503')
     return self.reply(source)
    with self.assertRaises(ProviderError):module.translate(self.config(),{},'指示',['前半','後半'],call,re.compile('NEVER'))
    self.assertEqual(calls,['前半\n後半','前半','後半'])
    saved=[json.loads(r[0]) for r in self.db.execute('SELECT data FROM translation_fragments WHERE scope=?',(self.scope,))]
    self.assertNotIn('截斷半成品',str(saved))
    self.db.close();self.db=sqlite3.connect(self.path);self.request='resumed'
    result,usage=module.translate(self.config(),{},'指示',['前半','後半'],call,re.compile('NEVER'))
    self.assertEqual(result,'前半\n後半');self.assertEqual(calls[-1],'後半');self.assertEqual(len(calls),4)
    self.assertEqual(usage['calls'],1);self.assertEqual(usage['reused_fragments'],1)
    self.assertEqual(normalize(usage)['input_tokens'],2)
    result,usage=module.translate(self.config(),{},'指示',['前半','後半'],call,re.compile('NEVER'))
    self.assertEqual(len(calls),4);self.assertEqual(usage['calls'],0)
    self.assertEqual(normalize(usage)['input_tokens'],0);self.assertEqual(usage['reused_fragments'],2)
 def test_single_line_truncation_splits_only_source_and_merges_exactly(self):
  for module in (sakura_wire,galtransl_wire):
   self.scope=module.__name__;calls=[]
   def call(*args,**kwargs):
    source=self.source(module,args[2]);calls.append(source)
    return self.reply('不要採用' if len(source)>30 else source,'length' if len(source)>30 else 'stop')
   source='「'+('あいうえお'*30)+'」'
   result,usage=module.translate(self.config(),{},'指示',[source],call,re.compile('NEVER'))
   self.assertEqual(result,source);self.assertGreater(len(calls),1)
   self.assertEqual(usage['calls'],len(calls))
   complete=[json.loads(r[0]) for r in self.db.execute('SELECT data FROM translation_fragments WHERE scope=?',(self.scope,))]
   self.assertNotIn('不要採用',str(complete))
 def test_new_model_prompt_or_run_does_not_reuse_old_fragment(self):
  calls=[]
  def call(*args,**kwargs):calls.append(args[2]);return self.reply('正文')
  config=self.config()
  for cfg,assignment in [(config,{}),(dict(config,model='new'),{}),(config,{'book_guidance':'新指引'})]:
   sakura_wire.translate(cfg,assignment,'指示',['正文'],call,re.compile('NEVER'))
  self.assertEqual(len(calls),3)
  self.scope='new-run'
  sakura_wire.translate(config,{},'指示',['正文'],call,re.compile('NEVER'))
  self.assertEqual(len(calls),4)
 def test_invalid_leaf_is_never_checkpointed(self):
  with self.assertRaises(ProviderError):
   sakura_wire.translate(self.config(),{},'指示',['正文'],lambda *a,**k:self.reply('正文[[1234abcd:1]]'),re.compile(r'\[\[.*?\]\]'))
  self.assertEqual(self.db.execute('SELECT COUNT(*) FROM translation_fragments').fetchone()[0],0)
 def test_irreducible_truncation_does_not_repeat_on_resume(self):
  calls=[]
  def call(*args,**kwargs):calls.append(args);return self.reply('半成品','length')
  for _ in range(2):
   with self.assertRaises(ValueError):sakura_wire.translate(self.config(),{},'指示',['文'],call,re.compile('NEVER'))
  self.assertEqual(len(calls),1)

if __name__=='__main__':unittest.main()
