import pathlib,sys,json
ROOT=pathlib.Path(__file__).resolve().parent.parent;sys.path.insert(0,str(ROOT/'core'))
from providers import Codex
with Codex(ROOT) as c:
 r=c.catalog();print(json.dumps(r,ensure_ascii=False))
