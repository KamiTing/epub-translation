"""Capability locked to the measured executable, tool, presentation and model.
Only the page calibration utility writes profiles. Unknown clients use 6 KiB.
"""
from functools import lru_cache
import hashlib
import json
from pathlib import Path
from mcp_wire import DEFAULT, LADDER, PAGE, VERSION

ROOT = Path(__file__).resolve().parents[1]


@lru_cache(maxsize=8)
def _stamp(path, size, modified):
    # A binary update must invalidate calibration even at the same path.
    with open(path,'rb') as stream:
        return hashlib.file_digest(stream,'sha256').hexdigest()


def client(backend, root):
    if backend=='codex':
        from codex_location import resolve_codex
        path=Path(resolve_codex())
    elif backend=='antigravity':
        from antigravity import executable
        path=Path(executable(root))
    else:
        return None
    stat=path.stat()
    return _stamp(path,stat.st_size,stat.st_mtime_ns)


def choose(records, identity):
    """Consecutive, complete, faster rungs only. Never trust a requested size."""
    if not isinstance(records,list):return DEFAULT
    limit=DEFAULT
    last=None
    for cap in LADDER:
        matches=[row for row in records if isinstance(row,dict) and row.get('identity')==identity and row.get('cap')==cap]
        if len(matches)!=1:break
        row=matches[0]
        if (row.get('verified') is not True or type(row.get('seconds')) not in (int,float)
                or not 0 < row['seconds'] < 86400 or type(row.get('pages')) is not int or row['pages']<1
                or not row.get('fixture') or row.get('written_pages')!=row['pages']):break
        if last and (last['fixture']!=row['fixture'] or row['seconds']>=last['seconds']
                     or row['pages']>=last['pages']):break
        limit,last=cap,row
    return limit


def identity(config,root=ROOT):
    return dict(backend=config['backend'], model=config['model'], binary=client(config['backend'],root),
                presentation=config.get('input_presentation') or config.get('presentation'),tool=PAGE,wire=VERSION)


def profile(config,root=ROOT):
    if config.get('backend') not in ('codex','antigravity'):return {}
    from model_runtime import runtime_dir
    path=runtime_dir(root)/'mcp-pages.json'
    if not path.is_file():return {}
    try:
        rows=json.loads(path.read_text('utf8'))
        key=identity(config,root)
        cap=choose(rows,key)
        if cap>DEFAULT:return dict(identity=key,cap=cap)
    except (ValueError,TypeError,KeyError,OSError,AttributeError):
        pass
    return {}


def render(snapshot,presentation,config):
    from review_render import render_bundle
    caps=profile(config) if snapshot.get('_transport_limits',{}).get('max_tool_result_bytes')==DEFAULT else {}
    if not caps:return render_bundle(snapshot,presentation)
    from context_plan import budgets
    cap=caps['cap']
    limit=min(65536,cap,config.get('max_source_chars',80000))
    if cap>budgets(config)['effective_input_budget_tokens'] or limit<800:
        return render_bundle(snapshot,presentation)
    bundle=render_bundle(snapshot,presentation,limit,page_limit=cap)
    bundle.update(page_limit=cap,capability=caps['identity'])
    return bundle


def verify(snapshot,root=ROOT):
    bundle=snapshot.get('_render',{})
    if bundle.get('page_limit',DEFAULT)==DEFAULT:return
    from input_integrity import InputBlocked
    identity=bundle.get('capability',{})
    # choose() only advances through consecutive verified rungs for one client.
    current=profile(identity,root) if isinstance(identity,dict) else {}
    cap=bundle['page_limit']
    if (type(cap) is not int or cap not in LADDER or current.get('identity')!=identity
            or current.get('cap',DEFAULT)<cap):
        raise InputBlocked('正文分頁驗證版本已變更，請先確認原工作回執，不可混讀不同版本',state='version_conflict')
