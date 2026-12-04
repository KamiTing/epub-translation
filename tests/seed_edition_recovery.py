import sys,pathlib,json,hashlib
from unittest.mock import patch
from test_core import make_epub,Store
import editions

s=Store(sys.argv[1]);bid=s.import_book(make_epub('ja'),'ja','source')
ready=editions.create(s,bid,{'request_key':'orphan-edition','draft':True,'title':'來源已不存在的成品'})
with s.db:s.db.execute('UPDATE editions SET project=? WHERE id=?',('missing-project',ready['id']))
with patch.object(editions.os,'replace',side_effect=OSError('合成寫檔失敗')):
    try:editions.create(s,bid,{'request_key':'retry-edition','draft':True,'title':'等待重試的成品'})
    except OSError:pass
failed=next(e for e in editions.list_editions(s) if e['state']=='failed')
u=s.units(bid)['items'][0];s.edit(u['id'],'來源後來已修改',u['version'])
print(json.dumps({'ready':ready['id'],'failed':failed['id'],'sha256':failed['sha256']}));s.db.close()
