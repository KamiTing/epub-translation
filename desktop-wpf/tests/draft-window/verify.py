"""Run the compiled WPF editor against disposable copies of the G0 draft libraries.

python -B -X utf8 verify.py --app PUBLISH --dotnet SDK/dotnet.exe --cases G0 --work NEW
PUBLISH contains the WPF DLL and engine/core. Only the supplied engine is imported.
"""
import argparse
import hashlib
import json
import os
from pathlib import Path
import shutil
import sqlite3
import subprocess
import sys


HERE = Path(__file__).resolve().parent
ACTIVE, LATE = '未存的人工修改', '另一視窗的版本'
# input, operation expected to commit, chosen row, output text, editable after
TRIALS = {
    'clean': ('clean',None,None,None,True),
    'later': ('conflict',None,None,None,False),
    'adopt': ('conflict','adopt_draft','active',ACTIVE,True),
    'discard-active': ('conflict','discard_draft','active',None,True),
    'discard-copy': ('conflict','discard_draft','copy',None,False),
    'adopt-copy': ('conflict','adopt_draft','copy',LATE,False),
    'copy': ('copy','adopt_draft','copy',LATE,True),
    'race': ('conflict','adopt_draft','active',ACTIVE,True),
    'lost': ('conflict','adopt_draft','active',ACTIVE,True),
    'final': ('final',None,None,None,False),
    'reopen': ('final','reopen',None,None,False),
    'release': ('clean','release',None,None,False),
    'partial': ('partial',None,None,None,False),
}


def require(condition, step):
    if not condition:
        raise AssertionError(step)


def write(path, value):
    path.write_text(json.dumps(value,ensure_ascii=False,indent=2)+'\n',encoding='utf8')


def hash_file(path):
    return hashlib.sha256(path.read_bytes()).hexdigest()


def digest(rows):
    return hashlib.sha256(json.dumps(rows,default=str,sort_keys=True).encode()).hexdigest()


def inspect(path):
    # Read only the newly copied library. Never open a source case in SQLite.
    db = sqlite3.connect((path/'library.sqlite').as_uri()+'?mode=ro',uri=True)
    db.row_factory = sqlite3.Row
    try:
        require(db.execute('PRAGMA quick_check').fetchone()[0]=='ok' and
                not db.execute('PRAGMA foreign_key_check').fetchall(),'database integrity')
        def rows(table):
            return [dict(row) for row in db.execute('SELECT * FROM '+table+' ORDER BY rowid')]
        state = {table:rows(table) for table in (
            'units','revisions','workspace_drafts','draft_watermarks','draft_copies','desktop_commands_v1','human_decisions')}
        state['protected'] = {table:digest(rows(table)) for table in (
            'paragraph_drafts','jobs','requests','request_dispatches','edition_units','editions','edition_reading')}
        state['dispatches'] = len(rows('request_dispatches'))
        state['files'] = {p.relative_to(path).as_posix():hash_file(p)
                          for folder in ('editions','desktop-reading') for p in (path/folder).rglob('*') if p.is_file()}
        return state
    finally:
        db.close()


def prepare_partial(library):
    # The G0 core-only fixture uses book id 'example'. The production WPF
    # allow-list requires 32 hex digits. Exercise both IDs without relaxing it.
    import desktop_contract as api
    import drafts
    from store import Store
    store = Store(library)
    try:
        card = api.handle(store,'example','snapshot',dict(api_version=1,query=dict(chapter=0,include_text=True)))['data']['snapshot']
        require(card['paragraphs'][1]['partial_text']=='雲擋住了陽光。' and
                card['counts']['saved_paragraphs']==1,'unmodified G0 partial snapshot')
        key = card['units'][0]['id']
        original = inspect(library)['protected']['paragraph_drafts']
        bid = 'a'*32
        with store.atomic_write():
            store.db.execute('PRAGMA defer_foreign_keys=ON')
            store.db.execute("UPDATE books SET id=? WHERE id='example'",(bid,))
            for table in ('units','jobs','book_segmentation','project_sessions'):
                store.db.execute(f"UPDATE {table} SET book=? WHERE book='example'",(bid,))
            store.db.execute("DELETE FROM progress_versions WHERE book='example'")
        drafts.save(store,key,dict(version=0,data=dict(text=ACTIVE,version=0)))
        require(inspect(library)['protected']['paragraph_drafts']==original,'partial row changed in test setup')
    finally:
        store.db.close()


def prepare_hold(library):
    import desktop_contract as api
    import manual_review
    import drafts
    from store import Store
    store = Store(library)
    try:
        bid, = store.db.execute("SELECT id FROM books WHERE title='月光信差'").fetchone()
        unit = api.handle(store,bid,'snapshot',dict(api_version=1,query=dict(chapter=0)))['data']['snapshot']['units'][0]
        manual_review.save(store,unit['id'],dict(action='hold',basis=unit['verification_basis']))
        for text in (ACTIVE,LATE):
            drafts.save(store,unit['id'],dict(version=unit['draft_version'],data=dict(version=unit['version'],text=text)))
    finally:
        store.db.close()


def setup(name, cases, work):
    source,action,target,new_text,editable = TRIALS[name]
    folder = work/name
    path = folder/'library'
    shutil.copytree(cases/source,path)
    if source=='partial':
        prepare_partial(path)
    elif name=='release':
        prepare_hold(path)
    before = inspect(path)
    if source=='partial':
        row = before['units'][0]
        original = '雲擋住了陽光。'
    else:
        require((path/'.wpf-preview').is_file() and len(before['files']) >= 1,'G0 synthetic marker and edition')
        original = '初雪那天清晨，全鎮的鐘都停了。' if source=='final' else '只有在無月的夜裡，郵局才會亮燈。'
        rid, = [r['id'] for r in before['revisions'] if r['text']==original]
        row, = [u for u in before['units'] if u['selected']==rid]
    items = 2 if name=='release' else {'clean':0,'copy':1,'conflict':2,'final':2,'partial':1}[source]
    require(len(before['draft_copies'])+len(before['workspace_drafts'])==items,'G0 draft count')
    trial = dict(Name=name,Folder=str(folder),Book=row['book'],Unit=row['id'],Original=original,
                 Expected=new_text or original,Items=items,Remaining=items-int(target is not None),
                 BeforeEditable=name in ('copy','clean'),AfterEditable=editable)
    write(folder/'expect.json',dict(source=source,operation=action,item=target,**trial))
    write(folder/'before.json',{k:digest(v) for k,v in before.items()})
    return trial,before


def verify(trial, before):
    name = trial['Name']
    source,action,target,new_text,editable = TRIALS[name]
    folder = Path(trial['Folder'])
    after = inspect(folder/'library')
    write(folder/'after-data.json',{k:digest(v) for k,v in after.items()})
    require(before['protected']==after['protected'] and before['files']==after['files'],'protected work changed')
    require(before['dispatches']==after['dispatches']==0,'unexpected dispatch')
    receipts = after['desktop_commands_v1']
    require(len(receipts)==int(action is not None),'unexpected command count')
    receipt = json.loads(receipts[0]['result']) if action else None
    if action:
        require(receipt['action']==action and receipt['state']=='saved' and not receipt['resend'] and
                receipt['command_id']==receipts[0]['command_id'],'invalid command receipt')
    if target:
        original = before['workspace_drafts' if target=='active' else 'draft_copies'][0]
        require(receipt['unit_id']==trial['Unit'] and receipt['item_id']==original.get('id','active') and
                receipt['item_version']==original['version'],'wrong resolved item')
    if action in ('release','reopen'):
        prefix = 'attention:' if action=='release' else 'reopen:'
        require(after['human_decisions'][:-1]==before['human_decisions'] and
                after['human_decisions'][-1]['action']==action and
                after['human_decisions'][-1]['issue']==prefix+trial['Unit'],'decision on wrong unit')
    else:
        require(before['human_decisions']==after['human_decisions'],'human decisions changed')
    if new_text is not None:
        require(after['revisions'][:-1]==before['revisions'],'old revisions changed')
        new = after['revisions'][-1]
        require(new['unit']==trial['Unit'] and new['text']==new_text and
                new['author']=='人工' and new['id']==receipt['selected'],'wrong human revision')
        expected = [dict(row,selected=new['id'],version=row['version']+1,locked=1)
                    if row['id']==trial['Unit'] else row for row in before['units']]
        require(after['units']==expected,'selection or unrelated unit changed')
    else:
        require(before['units']==after['units'] and before['revisions']==after['revisions'],'unexpected revision')
    require(after['draft_copies']==([] if target=='copy' else before['draft_copies']),'wrong late copy removed')
    active = before['workspace_drafts']
    expected = [] if target=='active' else [dict(i,version=i['version']+int(bool(new_text))) for i in active]
    require(after['workspace_drafts']==expected,'unexpected active draft mutation')
    expected = [dict(i,version=i['version']+int(i['unit']==trial['Unit'] and bool(new_text or target=='active')))
                for i in before['draft_watermarks']]
    require(after['draft_watermarks']==expected,'unexpected draft watermark')
    ui = [json.loads((folder/file).read_text(encoding='utf8')) for file in ('after.json','reopened.json')]
    require(all(v['editable']==v['finalize']==editable and v['target']==trial['Expected'] for v in ui),
            'editor/review after reopening')
    return dict(case=name,source=source,passed=True,added_revisions=int(bool(new_text)),receipt=receipt,
                result=ui[0],reopened=ui[1],dispatches=0,evidence=name+'/')


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    for arg in ('app','dotnet','work','cases'):
        parser.add_argument('--'+arg,type=Path,required=True)
    parser.add_argument('--only', choices=tuple(TRIALS), action='append',
                        help='Recheck just one named case. Repeat for additional cases.')
    args = parser.parse_args()
    app,work,cases = args.app.resolve(),args.work.resolve(),args.cases.resolve()
    sdk = args.dotnet.resolve(strict=True)
    work.mkdir(parents=True,exist_ok=False)
    sys.dont_write_bytecode = True
    sys.path.insert(0,str(app/'engine/core'))
    import build_identity
    build = build_identity.build_core(app/'engine')
    build['desktop_sha256'] = hash_file(app/'譯本工房.dll')
    write(work/'build.json',build)
    windows = Path(os.environ['SystemRoot'])
    env = {k:v for k,v in os.environ.items() if k.upper() in {
        'SYSTEMROOT','WINDIR','COMSPEC','USERPROFILE','APPDATA','LOCALAPPDATA','PROGRAMFILES','PROGRAMFILES(X86)',
        'PATHEXT','PROCESSOR_ARCHITECTURE','NUMBER_OF_PROCESSORS'}}
    env.update(PATH=os.pathsep.join(map(str,(sdk.parent,windows/'System32',windows))),
               DOTNET_ROOT=str(sdk.parent),DOTNET_CLI_HOME=str(work),DOTNET_NOLOGO='1',
               DOTNET_CLI_TELEMETRY_OPTOUT='1',DOTNET_CLI_WORKLOAD_UPDATE_NOTIFY_DISABLE='1',
               DOTNET_ADD_GLOBAL_TOOLS_TO_PATH='0',UseSharedCompilation='false',MSBUILDDISABLENODEREUSE='1',
               TEMP=str(work),TMP=str(work),PYTHONUTF8='1',PYTHONDONTWRITEBYTECODE='1')
    selected = list(dict.fromkeys(args.only)) if args.only else list(TRIALS)
    prepared = [setup(name,cases,work) for name in selected]
    write(work/'plan.json',[trial for trial,_ in prepared])
    runner = work/'tester'
    subprocess.run([sdk,'build',HERE/'DraftWindowCheck.csproj','-c','Release','--artifacts-path',work/'obj',
                    '-o',runner],check=True,env=env,cwd=work)
    with (work/'run.log').open('w',encoding='utf8') as log:
        subprocess.run([sdk,runner/'DraftWindowCheck.dll',app,sys.executable,build['core_build_id'],work/'plan.json'],
                       env=env,cwd=work,stdout=log,stderr=subprocess.STDOUT,check=True,timeout=300)
    results = []
    for trial,before in prepared:
        try:
            results.append(verify(trial,before))
        except Exception as error:
            raise AssertionError(trial['Name']+': '+str(error)) from error
    write(work/'results.json',dict(build=build,api=1,library=9,results=results))
    print(f"PASS {len(results)}/{len(selected)} selected WPF editor, review, host restart and SQLite checks. {work}")


if __name__=='__main__':
    main()
