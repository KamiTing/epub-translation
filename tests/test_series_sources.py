"""C01: real TWBook import, shelf separation, exact coordinates and permission revocation."""
import json
from pathlib import Path
import sqlite3
import sys
import tempfile
import time
import unittest
from unittest.mock import patch

sys.path.insert(0,str(Path(__file__).resolve().parents[1]/'core'))
import context_positions
import epub
import manuscript
import series_source
from series_workshop import Workshop
import source_catalog as sources
import source_visibility as visibility
from store import Store, uid, Conflict, dumps
from test_source_coverage import book
from test_series_workshop import fixture

TXT = ('第一卷 序章\r\n晨星塔的守門人帶著星砂來了。\r\n第一卷 第一章\r\n小雅說：「你好，月光使者。」\r\n'
       '短篇 雪國\r\n夜色裡的老朋友。\r\n短篇集 旅店\r\n水靈和他們道別。\r\n'
       '第十捲 序章\r\n眾人回到海邊。\r\n第十捲 插圖\r\n')
BODY = '<h1>第一章</h1><p>風が吹いた。旅人は町を出た。</p><h1>第二章</h1><p>少女は王女だった。星の笛を吹く。</p><h1>第三章</h1><p>みんなで城に戻った。</p>'


def wait(workshop, path):
    batch=workshop.start([str(path)])['id']
    end=time.monotonic()+12
    while time.monotonic()<end:
        data=workshop.get(batch)
        if data['stage']=='ready':
            entry=data['entries'][0]
            if entry['stage']!='ready':
                raise AssertionError(entry)
            return batch,entry['id']
        time.sleep(.01)
    raise AssertionError('scan timeout')


def editable(record):
    return dict(source=record['source'],revision=record['revision'],edition=record['edition'],
                areas=[{k:v for k,v in a.items() if k in ('role','language','kind','volume','first','last',
                          'trusted',*sources.GRANTS)} for a in record['areas']])


def ref(record,n=0):
    return dict(source=record['source'],revision=record['revision'],area=record['areas'][n]['id'])


class SourceFixture(unittest.TestCase):
    def setUp(self):
        self.temp=tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.root=Path(self.temp.name)
        self.restart()
        self.addCleanup(lambda:self.s.db.close())
        self.sid='new'

    def restart(self):
        if hasattr(self,'s'):
            self.s.db.close()
        self.s=Store(self.root/'shelf')
        self.w=Workshop(self.s)

    def scan(self,text=TXT):
        path=self.root/('原書 - 02.epub' if isinstance(text,bytes) else '星塔_正確.txt')
        path.write_bytes(text if isinstance(text,bytes) else text.encode('utf8'))
        batch,entry=wait(self.w,path)
        stage=sources.stage(self.w,batch,entry,{})
        return dict(entry=entry,batch=batch,snapshot=stage['snapshot'],areas=stage['areas'],edition='臺版',title='星塔')

    def save(self,action,body,series=None,key=None):
        result=sources.execute(self.w,series or self.sid,dict(action=action,data=body,request_key=key or uid()))
        if self.sid=='new': self.sid=result['series']
        return result

    def index(self):
        return sources.catalog(self.s,self.sid)

    def add(self,body):
        result=self.save('add',body)
        return sources.revision(self.s,self.sid,result['source'])

    def reference(self,**permissions):
        body=self.scan()
        for area in body['areas']:
            area.update(role='reference',language='zh-Hant',**permissions)
        return self.add(body)

    def body(self,text=None):
        body=self.scan(book(BODY) if text is None else text)
        body['edition']='Web 版'
        for area in body['areas']:
            area.update(role='body',language='ja')
        r=self.add(body)
        published=self.save('publish',ref(r))
        return sources.work(self.s,self.sid,published['book'])

    def proof(self,record,n=0,i=-1):
        first=record['areas'][n]['first']
        selected=dict(**ref(record,n),section=first)
        block=visibility.paragraphs(self.s,self.sid,selected)['items'][i]
        return dict(selected,block=block['id'],cp=[0,min(3,block['length'])])

    def point(self,work,chapter=1,offset=0):
        selected=dict(book=work['book'],version=work['version'],section=work['sections'][chapter]['id'])
        block=visibility.paragraphs(self.s,self.sid,selected)['items'][-1]
        return dict(selected,block=block['id'],offset=offset)


class RegistryTests(SourceFixture):
    def test_multi_volume_and_side_stories_are_not_projects(self):
        data=self.scan()
        self.assertEqual([(r['kind'],r['volume']) for r in data['areas']],
                         [('main',1),('extra',1),('extra',2),('main',10)])
        for a in data['areas']: a.update(role='reference',language='zh-Hant')
        key=uid()
        result=self.save('add',data,key=key)
        self.assertEqual(result,self.save('add',data,series='new',key=key))
        with self.assertRaises(Conflict):self.save('add',dict(data,title='其他'),series='new',key=key)
        self.assertEqual(self.s.books(),[])
        self.assertEqual(self.w.series()[0]['volumes'],0)
        self.assertEqual(self.w.series()[0]['sources'],1)
        source=self.index()['sources'][0]
        self.assertFalse(any(a['read'] or a['send'] or a['cite'] or a['trusted'] for a in source['areas']))
        self.assertEqual(sum(a['placeholders'] for a in source['areas']),1)
        self.assertEqual(self.index()['actual'],dict(extracted=0,sent=0,cited=0))
        self.assertNotIn('晨星塔',json.dumps(self.index(),ensure_ascii=False))
        with self.assertRaises(Conflict):self.proof(source)
        with self.assertRaises(ValueError):self.save('publish',ref(source))
        with self.assertRaises(ValueError):self.w.publish(data['batch'],dict(title='星塔',series=self.sid,request_key=uid(),
                                               entries=[dict(id=data['entry'],order=1)]))
        self.w.cancel(data['batch'])
        self.restart()
        self.assertEqual(self.w.get(data['batch'])['entries'][0]['stage'],'source')
        self.assertEqual(source,self.index()['sources'][0])
        self.assertEqual(self.s.db.execute('SELECT count(*) FROM units').fetchone()[0],0)
        self.assertEqual(self.s.db.execute('SELECT count(*) FROM jobs').fetchone()[0],0)

    def test_same_volume_different_roles_and_image_occurrences(self):
        text=self.reference(read=True)
        orig=self.scan(fixture())
        a=orig['areas'][0]
        a.update(volume=1,role='original',language='ja')
        orig['areas'].append(dict(a,role='images'))
        other=self.add(orig)
        self.assertEqual(len(self.index()['sources']),2)
        self.assertEqual(self.s.books(),[])
        img=sources.image(self.w,self.sid,dict(ref(other,1),index=0))
        self.assertTrue(img['data_url'].startswith('data:image/png'))
        self.assertTrue(img['occurrence'])
        self.assertIsInstance(img['inline'],bool)
        self.assertIn((img['section'],img['title']),[(a['id'],a['title']) for a in other['sections']])
        with self.assertRaises(ValueError):sources.image(self.w,self.sid,dict(ref(text),index=0))
        with self.assertRaises(Conflict):self.proof(other,1)
        with self.assertRaises(ValueError):self.save('publish',ref(other,1))
        with self.assertRaises(ValueError):self.save('publish',ref(other))
        self.save('enabled',dict(source=other['source'],revision=1,enabled=False))
        with self.assertRaises(Conflict):sources.image(self.w,self.sid,dict(ref(other,1),index=0))

    def test_recover_completed_source_copy_before_commit_without_overwriting(self):
        data=self.scan()
        path,scan=self.w._entry_source(data['batch'],data['entry'])
        snapshot=sources.asset_path(self.s,data['entry'],scan)
        snapshot.parent.mkdir(exist_ok=True)
        snapshot.write_bytes(b'incomplete')
        with self.assertRaises(Conflict):self.add(data)
        self.assertEqual(snapshot.read_bytes(),b'incomplete')
        snapshot.write_bytes(path.read_bytes())
        record=self.add(data)
        self.assertEqual(sources.files(self.s,record)[0],snapshot)
        self.assertEqual(len(self.index()['sources']),1)

    def test_long_paragraph_preview_only_returns_pinned_readable_page(self):
        text='旅人看見星砂。'*45+'𠮷野'
        data=self.scan(TXT.replace('晨星塔的守門人帶著星砂來了。',text))
        for a in data['areas']:a.update(language='zh-Hant',role='reference')
        data['areas'][0]['read']=True
        record=self.add(data)
        section=dict(**ref(record),section=record['areas'][0]['first'])
        page=visibility.paragraphs(self.s,self.sid,section)
        row=next(r for r in page['items'] if r['length']>180)
        self.assertEqual(row['excerpt'],text[:180])
        request=dict(section,focus=row['id'])
        # TWBook keeps the line break as LF. The original span must still
        # include both bytes of CRLF after the supplementary character.
        self.assertEqual(visibility.paragraphs(self.s,self.sid,request)['text'],text+'\n')
        proof=visibility.evidence(self.s,self.sid,dict(section,block=row['id'],cp=[0,row['length']]))
        lo,hi=proof['location']['bytes']
        original=sources.files(self.s,record)[0].read_bytes()
        self.assertEqual(original[lo:hi],(text+'\r\n').encode('utf8'))
        with self.assertRaises(Conflict):visibility.paragraphs(self.s,self.sid,dict(request,offset=page['total']))
        with self.assertRaises(Conflict):visibility.paragraphs(self.s,self.sid,dict(request,section=record['areas'][0]['last']))
        self.save('enabled',dict(source=record['source'],revision=1,enabled=False))
        with self.assertRaises(Conflict):visibility.paragraphs(self.s,self.sid,request)

    def test_bad_inputs_never_install_orphan_assets(self):
        data=self.scan()
        a=data['areas'][0]
        a.update(role='reference',language='zh-Hant')
        for patchset in [dict(areas=[a,a]),dict(areas=[dict(a,read=1)]),dict(areas=[dict(a,role='original')]),
                         dict(areas=[dict(a,role='images')]),dict(areas=[dict(a,volume=True)]),
                         dict(areas=[dict(a,last=uid())]),dict(areas=[dict(a,role='body',read=True)]),
                         dict(areas=[dict(a,first=a['last'],last=a['first'])]),dict(path='ignored')]:
            with self.subTest(args=patchset),self.assertRaises(ValueError):self.save('add',dict(data,**patchset))
        with self.assertRaises(Conflict):self.save('add',dict(data,snapshot='old'))
        with patch('source_catalog.remember',side_effect=RuntimeError('stop')),self.assertRaises(RuntimeError):
            self.save('add',dict(data,areas=[a]))
        self.assertEqual(self.w.series(),[])
        self.assertFalse(list((self.s.path/'.series-sources').glob('*')))
        self.assertEqual(self.w.get(data['batch'])['entries'][0]['stage'],'ready')

    def test_grants_scope_revisions_and_durable_source_evidence(self):
        row=self.reference(read=True,cite=True)
        proof=self.proof(row)
        info=visibility.evidence(self.s,self.sid,proof)
        path,_,_=sources.files(self.s,row)
        a,b=info['location']['bytes']
        self.assertEqual(path.read_bytes()[a:b].decode(),'晨星塔')
        edit=editable(row)
        edit['areas'][0]['volume']=6
        with self.assertRaises(ValueError):self.save('edit',edit)
        edit['areas'][0].update(read=False,cite=False)
        self.save('edit',edit)
        with self.assertRaises(Conflict):self.save('edit',edit)
        with self.assertRaises(Conflict):visibility.evidence(self.s,self.sid,proof)
        new=self.index()['sources'][0]
        self.assertEqual(new['areas'][0]['volume'],6)
        self.assertFalse(new['areas'][0]['read'])
        self.assertTrue(new['areas'][1]['read'])
        with self.assertRaises(Conflict):visibility.evidence(self.s,self.sid,dict(proof,**ref(new,1)))
        self.assertEqual(self.index()['sources'][0]['revision'],2)

    def test_replacement_keeps_old_file_and_revokes_authority(self):
        old=self.reference(read=True,send=True,trusted=True,cite=True)
        oldproof=self.proof(old)
        path,_,_=sources.files(self.s,old)
        data=self.scan(TXT.replace('晨星塔','晚星塔'))
        data.update(source=old['source'],revision=1)
        for a in data['areas']:a.update(role='reference',language='zh-Hant')
        self.save('add',data)
        self.restart()
        row=self.index()['sources'][0]
        self.assertEqual(row['revision'],2)
        self.assertEqual(len(row['history']),2)
        self.assertNotEqual(old['asset'],row['asset'])
        self.assertEqual(path.read_bytes(),TXT.encode())
        with self.assertRaises(Conflict):visibility.evidence(self.s,self.sid,oldproof)
        with self.assertRaises(Conflict):self.proof(row)
        self.assertEqual(self.s.rows('PRAGMA foreign_key_check'),[])

    def test_txt_body_snapshot_contains_only_its_range_and_preserves_byte_positions(self):
        data=self.scan()
        for a in data['areas']:a.update(language='zh-Hant',role='reference')
        data['areas'][1].update(role='body')
        rec=self.add(data)
        result=self.save('publish',ref(rec,1))
        bid=result['book']
        self.assertEqual(self.save('publish',ref(rec,1))['book'],bid)
        self.assertEqual(len(self.s.books()),1)
        info=self.s.books()[0]
        original=''.join(u['source_text'] for u in self.s.units(bid)['items'])
        self.assertNotIn('晨星塔',original)
        self.assertNotIn('水靈',original)
        self.assertIn('夜色',original)
        blocks=context_positions.load(self.s,bid,0)[2]
        self.assertTrue(blocks[-1].source_evidence(0,2)['bytes'])
        self.s.edit(blocks[-1].unit,'編輯過的譯稿',0)
        self.save('enabled',dict(source=rec['source'],revision=1,enabled=False))
        self.assertEqual(self.s.books()[0]['done'],1)
        self.assertEqual(self.s.units(bid)['items'][-1]['translation'],'編輯過的譯稿')
        self.assertEqual(info['id'],bid)

    def test_one_xhtml_shared_by_three_chapters_clips_both_sides(self):
        data=self.scan(book(BODY))
        sections=sources.stage(self.w,data['batch'],data['entry'],{})['sections']
        self.assertEqual(len(sections),3)
        data['areas']=[dict(a,first=c['id'],last=c['id'],role='body' if i==1 else 'original',language='ja')
                       for a in data['areas'][:1] for i,c in enumerate(sections)]
        rec=self.add(data)
        bid=self.save('publish',ref(rec,1))['book']
        units=self.s.units(bid)['items']
        self.assertEqual(len(json.loads(self.s.books()[0]['chapters'])),1)
        self.assertNotIn('旅人',dumps(units))
        self.assertNotIn('みんな',dumps(units))
        self.assertIn('王女',dumps(units))
        ch,_,blocks=context_positions.load(self.s,bid,0)
        self.assertTrue(blocks[-1].source_evidence(0,2)['slots'])
        raw,missing=self.s.export(bid,False,True)
        self.assertTrue(missing)
        files=epub.container(raw)
        text=' '.join(blob.decode() for key,blob in files.items() if key.endswith('xhtml'))
        self.assertIn('王女',text)
        self.assertNotIn('旅人',text)
        self.assertNotIn('みんな',text)
        self.assertNotIn('第一章',text)
        self.assertNotIn('第三章',text)
        self.assertEqual(ch['source_section'],sections[1]['id'])

class VisibilityTests(SourceFixture):
    def setUp(self):
        super().setUp()
        self.r=self.reference(read=True,cite=True,trusted=True)
        self.work=self.body()
        self.left=self.proof(self.r)
        self.start=self.point(self.work,1,3)

    def grant(self,mode='mapping',**kw):
        body=dict(origin=self.left,target=self.start,confirmed=True,mode=mode)
        return self.save('disclosure',dict(body,**kw))

    def check(self,rule,where=None,remote=False,usage='plot'):
        verdict=visibility.check(self.s,self.sid,dict(id=rule['id'],revision=rule['revision'],
                         at=where or self.start,remote=remote,usage=usage))
        self.assertFalse(verdict['dispatched'])
        return verdict['eligible']

    def test_map_visible_only_at_target_not_prior_book_or_character(self):
        rule=self.grant()
        self.assertFalse(self.check(rule,self.point(self.work,0)))
        self.assertFalse(self.check(rule,dict(self.start,offset=2)))
        self.assertTrue(self.check(rule))
        self.assertTrue(self.check(rule,self.point(self.work,2)))
        self.assertFalse(self.check(rule,remote=True))
        self.assertFalse(self.check(rule,usage='term'))
        self.restart()
        self.assertTrue(self.check(rule))
        self.save('withdraw',dict(id=rule['id'],revision=1))
        self.assertFalse(self.check(rule))
        self.assertEqual(self.index()['rules'],[])

    def test_earlier_later_and_withdrawn_mapping_reject_old_tokens(self):
        first=self.grant()
        late=self.grant(target=self.point(self.work,2),id=first['id'],revision=1)
        self.assertFalse(self.check(first))
        self.assertFalse(self.check(late))
        self.assertTrue(self.check(late,self.point(self.work,2)))
        early=self.grant(target=self.point(self.work,0),id=first['id'],revision=2)
        self.assertTrue(self.check(early))
        self.assertFalse(self.check(late,self.point(self.work,2)))
        with self.assertRaises(Conflict):self.save('withdraw',dict(id=first['id'],revision=1))
        self.assertEqual(self.index()['rules'][0]['revision'],3)
        self.save('withdraw',dict(id=first['id'],revision=3))
        self.assertFalse(self.check(early))

    def test_nonplot_terms_explicit_only_and_half_open_approval(self):
        term=self.grant('term')
        self.assertFalse(self.check(term))
        self.assertTrue(self.check(term,usage='term'))
        with self.assertRaises(ValueError):self.grant('window')
        with self.assertRaises(ValueError):self.grant('window',until=self.start)
        until=self.point(self.work,2)
        restricted=self.grant('window',until=until)
        self.assertTrue(self.check(restricted))
        self.assertFalse(self.check(restricted,until))
        self.assertFalse(self.check(restricted,dict(self.start,offset=0)))

    def test_source_replacement_disable_and_reenable_never_revive_permissions(self):
        rule=self.grant()
        changes=editable(self.r)
        changes['areas'][0]['send']=True
        self.save('edit',changes)
        self.assertFalse(self.check(rule))
        self.assertFalse(self.index()['rules'][0]['valid'])
        with self.assertRaises(Conflict):self.grant()
        self.left=self.proof(self.index()['sources'][0])
        newer=self.grant()
        self.assertTrue(self.check(newer,remote=True))
        self.save('enabled',dict(source=self.r['source'],revision=2,enabled=False))
        self.assertFalse(self.check(newer))
        self.save('enabled',dict(source=self.r['source'],revision=3,enabled=True))
        self.assertFalse(self.check(newer))
        self.assertFalse(any(self.index()['sources'][0]['areas'][0][k] for k in ('trusted',*sources.GRANTS)))
        self.assertEqual(self.index()['actual']['sent'],0)

    def test_cannot_cross_series_or_target_work_or_forge_proof(self):
        rule=self.grant()
        with self.assertRaises(ValueError):self.grant(confirmed=False)
        with self.assertRaises(ValueError):self.grant(origin=dict(self.left,cp=[0,999]))
        with self.assertRaises(ValueError):self.grant(origin=dict(self.left,cp=[False,1]))
        with self.assertRaises(Conflict):self.grant(origin=dict(self.left,block=uid()))
        with self.assertRaises(Conflict):self.grant(target=dict(self.start,version='stale'))
        other=self.body(book(BODY.replace('王女','光の騎士')))
        self.assertFalse(self.check(rule,self.point(other,2)))
        previous=self.sid
        self.sid='new'
        self.reference(read=True)
        with self.assertRaises(Conflict):visibility.evidence(self.s,self.sid,self.left)
        self.assertFalse(self.check(rule))
        with self.assertRaises(Conflict):self.grant()
        with self.assertRaises(Conflict):self.save('enabled',dict(source=self.r['source'],revision=1,enabled=False))
        self.sid=previous
        self.assertTrue(self.check(rule))

    def test_target_edition_change_expires_rules_without_writing_manuscript(self):
        rule=self.grant()
        before=self.s.units(self.work['book'])
        mark=dict(book=self.work['book'],version=self.work['version'],edition='文庫版',volume=3,kind='main')
        self.save('edition',mark)
        with self.assertRaises(Conflict):self.save('edition',mark)
        self.assertFalse(self.check(rule))
        self.assertFalse(self.index()['rules'][0]['valid'])
        self.assertEqual(self.s.units(self.work['book']),before)
        self.assertEqual(sources.work(self.s,self.sid,self.work['book'])['volume'],3)

    def test_repartitioning_target_chapters_invalidates_old_disclosure(self):
        import volume_plan
        rule=self.grant()
        self.assertTrue(self.check(rule))
        work=self.work['book']
        plan=volume_plan.view(self.s,work)
        starts=[dict(at=plan['anchors'][i],title=f'冊 {i+1}') for i in [0,1]]
        volume_plan.save(self.s,work,dict(revision=plan['revision'],starts=starts))
        self.assertFalse(self.index()['rules'][0]['valid'])
        self.assertFalse(self.check(rule))
        self.assertFalse(self.check(rule,self.point(sources.work(self.s,self.sid,work),1,3)))

    def test_work_shelf_labels_keep_real_order_and_do_not_change_results(self):
        key=self.work['book']
        before=self.s.units(key)
        order=self.w.series(self.sid)['books'][0]['order']
        self.save('edition',dict(book=key,version=self.work['version'],edition='增訂版',volume=7,kind='extra'))
        row=self.w.series(self.sid)['books'][0]
        self.assertEqual((row['order'],row['edition_name'],row['source_volume'],row['source_kind']),
                         (order,'增訂版',7,'extra'))
        self.assertEqual(before,self.s.units(key))

    def test_changed_original_target_rejects_even_if_structured_copy_survives(self):
        rule=self.grant()
        path=self.s.path/(self.work['book']+'.epub')
        self.assertTrue(self.check(rule))
        path.write_bytes(book(BODY.replace('星','海')))
        self.assertFalse(self.check(rule))
        self.assertFalse(visibility.check(self.s,self.sid,dict(id=rule['id'],revision=1,at=self.start))['dispatched'])

    def test_declarations_never_grant_story_visibility(self):
        left=dict(ref(self.r),first=self.r['areas'][0]['first'],last=self.r['areas'][0]['last'])
        right=dict(book=self.work['book'],version=self.work['version'],first=self.work['sections'][0]['id'],
                   last=self.work['sections'][-1]['id'])
        rule=self.save('pair',dict(origin=left,target=right))
        self.assertFalse(self.check(rule))
        item=self.index()['rules'][0]
        self.assertEqual((item['coverage'],item['direction'],item['aligned']),('full','ja-zh',False))
        self.save('pair',dict(origin=left,target=dict(right,last=right['first']),id=rule['id'],revision=1))
        self.assertEqual(self.index()['rules'][0]['coverage'],'partial')
        with self.assertRaises(ValueError):self.save('pair',dict(origin=left,target=left))
        self.assertEqual(self.index()['actual']['cited'],0)

    def test_epub_positions_are_original_xml_and_unverified_work_is_blocked(self):
        orig=self.scan(book(BODY.replace('王女','騎士')))
        for a in orig['areas']:a.update(role='original',language='ja',read=True)
        record=self.add(orig)
        ref1=visibility.evidence(self.s,self.sid,self.proof(record))
        self.assertEqual(ref1['location']['slots'][0]['slot'],'text')
        self.assertIn('xpath',ref1['location']['slots'][0])
        self.assertNotIn('working',ref1['location'])
        # Simulate an older target that only retained its working-tree cursor.
        with patch('context_positions.Block.source_evidence',side_effect=Conflict('舊工作')):
            with self.assertRaises(Conflict):visibility.point(self.s,self.sid,self.start)

    def test_version_five_backup_is_readable_and_unchanged_on_second_start(self):
        self.s.db.execute('DELETE FROM library_migrations')
        self.s.db.execute('INSERT INTO library_migrations VALUES(5,0,NULL)')
        self.s.db.commit()
        before=self.s.units(self.work['book'])
        self.restart()
        self.restart()
        files=list((self.s.path/'backups').glob('before-series-sources-*.sqlite'))
        self.assertEqual(len(files),1)
        check=sqlite3.connect(files[0])
        try:
            self.assertEqual(check.execute('SELECT MAX(version) FROM library_migrations').fetchone()[0],5)
            self.assertEqual(check.execute('PRAGMA integrity_check').fetchone()[0],'ok')
        finally:check.close()
        self.assertEqual(self.s.units(self.work['book']),before)
        self.assertEqual(self.s.db.execute('SELECT MAX(version) FROM library_migrations').fetchone()[0],__import__('migrations').SCHEMA)
