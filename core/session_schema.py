"""Allowlisted persisted UI state. Does not validate or execute model requests."""
import math
import model_routes
from urllib.parse import urlsplit,parse_qsl

FIELDS={
 'workspace':set('mode chapter unit navOpen tool focusEditor query contentView paneWidths position chapterPositions termDraft toolDrafts'.split()),
 'setup':set('profiles chapters scope workflow language_overrides'.split()),
 'reader':set('position prefs'.split())}
PROFILE=set('backend model base_url local_only conversion_policy task max_source_chars input_presentation instruction_role term_analysis output_mode draft_policy reasoning_effort input_budget_tokens output_reserve_tokens context_window_tokens max_total_input_tokens max_integrity_rounds'.split()) | set(model_routes.FIELDS)
POSITION=set('chapter offset view positionVersion anchor part textOffsetUtf16 sourceHash selectedRevision'.split())
def obj(value,keys):
 if not isinstance(value,dict) or set(value)-keys:raise ValueError('工作狀態包含不支援的欄位')
def integer(v,minimum=0,maximum=100000000):
 if type(v) is not int or not minimum<=v<=maximum:raise ValueError('工作狀態數值無效')
def choice(v,values):
 if v not in values:raise ValueError('工作狀態選項無效')
def endpoint(value):
 if not isinstance(value,str):raise ValueError('服務網址必須是文字')
 if not value:return
 u=urlsplit(value)
 if u.scheme not in ('http','https') or not u.hostname:raise ValueError('服務網址必須是 HTTP 或 HTTPS')
 if u.username is not None or u.password is not None or u.fragment or any(any(word in key.lower() for word in ('key','token','auth','secret','password')) for key,_ in parse_qsl(u.query)):raise ValueError('服務網址不可包含憑證；請使用僅存記憶體的 API Key 欄位')
def validate(kind,data):
 obj(data,FIELDS[kind])
 if 'workflow' in data:
  from workflow_policy import normalize
  normalize(data['workflow'])
 for key in ('navOpen','focusEditor'):
  if key in data and type(data[key]) is not bool:raise ValueError('工作狀態布林值無效')
 for key in ('chapter',):
  if data.get(key) is not None:integer(data[key])
 for key in ('query','unit'):
  if data.get(key) is not None and (not isinstance(data[key],str) or len(data[key])>2000):raise ValueError('工作狀態文字無效')
 if 'mode' in data:choice(data['mode'],('read','edit'))
 if 'contentView' in data:choice(data['contentView'],('parallel','source','translation'))
 if 'tool' in data:choice(data['tool'],('','pipeline','translate','check','issues','catalog','understanding','discovery'))
 if 'scope' in data:choice(data['scope'],('chapter','selected','remaining','book','hierarchy'))
 if 'chapters' in data:
  if not isinstance(data['chapters'],list) or len(data['chapters'])>10000:raise ValueError('章節範圍無效')
  for c in data['chapters']:integer(c)
 if 'language_overrides' in data:
  from chapter_routes import validate_overrides
  validate_overrides(data['language_overrides'])
 if 'profiles' in data:
  obj(data['profiles'],set(model_routes.ROLES))
  for role,p in data['profiles'].items():
   obj(p,PROFILE)
   model_routes.validate(role,p)
   if 'base_url' in p:endpoint(p['base_url'])
   if 'draft_policy' in p:choice(p['draft_policy'],('reuse','reunderstand','retranslate'))
   if 'output_mode' in p:choice(p['output_mode'],('legacy','structured','plain','galtransl','sakura'))
   if 'backend' in p:choice(p['backend'],('codex','chat','responses','convert','external','antigravity'))
   # Provider catalogs own supported values; persistence only validates the shape.
   if 'reasoning_effort' in p and (not isinstance(p['reasoning_effort'],str) or not 1<=len(p['reasoning_effort'])<=100 or not p['reasoning_effort'].isascii() or any(not (c.isalnum() or c in '_-') for c in p['reasoning_effort'])):raise ValueError('思考程度設定格式無效')
   for k in ('model','task','conversion_policy','instruction_role','input_presentation'):
    if k in p and (not isinstance(p[k],str) or len(p[k])>500):raise ValueError('模型設定文字無效')
   for k in ('local_only','term_analysis'):
    if k in p and type(p[k]) is not bool:raise ValueError('模型設定布林值無效')
   if 'max_source_chars' in p:integer(p['max_source_chars'],1000,400000)
   for key in ('input_budget_tokens','output_reserve_tokens','context_window_tokens','max_total_input_tokens','max_integrity_rounds'):
    if key in p:integer(p[key],1,16000000)
 if 'paneWidths' in data:
  obj(data['paneWidths'],{'left','right'})
  for k,v in data['paneWidths'].items():integer(v,240,600)
 if data.get('position') is not None:
  pos=data['position'];obj(pos,{'id','start','end','top'} if kind=='workspace' else POSITION)
  for k,v in pos.items():
   if k in ('chapter','offset','start','end','positionVersion','textOffsetUtf16'):integer(v)
   elif k=='top':
    if type(v) not in (int,float) or not math.isfinite(v) or v<0:raise ValueError('捲動位置無效')
   elif v is not None and not isinstance(v,str):raise ValueError('定位資料無效')
 if 'prefs' in data:
  obj(data['prefs'],{'view','people','terms','size','vertical','bookmarks'})
  for k,v in data['prefs'].items():
   if k=='bookmarks':
    if not isinstance(v,list) or len(v)>200:raise ValueError('書籤數量無效')
    for bookmark in v:
     obj(bookmark,{'id','title','position','created'})
     if not isinstance(bookmark.get('id'),str) or not isinstance(bookmark.get('title'),str) or len(bookmark['title'])>1000:raise ValueError('書籤資料無效')
     integer(bookmark.get('created'),0,100000000000000)
     validate('reader',{'position':bookmark.get('position')})
   elif k=='view':choice(v,('source','translation','parallel','bilingual'))
   elif k=='size':integer(v,12,48)
   elif type(v) is not bool:raise ValueError('閱讀偏好無效')
 if 'chapterPositions' in data:
  if not isinstance(data['chapterPositions'],dict) or any(not str(k).isdigit() or not isinstance(v,str) for k,v in data['chapterPositions'].items()):raise ValueError('章節定位無效')
 if 'toolDrafts' in data:
  obj(data['toolDrafts'],{'catalog','understanding','discovery','issues'})
  allowed={'catalog':{'query','kind'},'understanding':{'selected','editing','draft'},'discovery':{'scope','chosen','editing','original'},'issues':{'scope','filter','notes'}}
  for k,v in data['toolDrafts'].items():obj(v,allowed[k])
 if data.get('termDraft') is not None and not isinstance(data['termDraft'],dict):raise ValueError('詞條草稿無效')
