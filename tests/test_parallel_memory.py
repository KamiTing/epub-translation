"""C02 and C03 run against disposable TWBook sources and real SQLite receipts."""
import io
import json
from contextlib import nullcontext
from pathlib import Path
import struct
import time
import unittest
from unittest.mock import patch
import zipfile
import zlib

from test_series_sources import SourceFixture, ref, fixture
import dispatch_state
import editions
import parallel_match as matcher
import parallel_text as align
import reference_delivery as gate
import reference_runs as runs
import reference_scope as witness
import series_art as art
import series_memory as memory
import source_catalog as sources
import source_visibility as visibility
from store import Conflict, dumps, uid


ZH='第一卷 序章\n月島光走到星砂塔前。\n「小光，請過來。」千夏叫道。\n千夏是月島光的姊姊。\n'
JP='第一巻 序章\n月島ひかりは星砂の塔に着いた。\n「ひーちゃん、来て」と千夏が呼んだ。\n千夏は月島ひかりの姉だ。\n'
LATER='第二卷 序章\n月岛光看着星砂塔。\n小光点了点头。\n第二卷 第一章\n月岛光和千夏一起离开。\n'


def pin(record):
    return {k:record[k] for k in ('id','revision')}


def bounds(source):
    return dict(ref(source),**align.take(source['areas'][0],('first','last')))


def item(text,quote,row=1,**values):
    result=dict.fromkeys(witness.FIELDS,'')
    result.update(surface=text,quote=quote,row=str(row),kind='name',form='full')
    result.update(values)
    return result


def render(items,reason='stop'):
    return dict(choices=[dict(finish_reason=reason,message=dict(content=dumps(dict(items=items))))],
                usage=dict(prompt_tokens=100,completion_tokens=50))


def png():
    def chunk(tag,data):
        return struct.pack('>I',len(data))+tag+data+struct.pack('>I',zlib.crc32(tag+data))
    return (b'\x89PNG\r\n\x1a\n'+chunk(b'IHDR',struct.pack('>IIBBBBB',1,1,8,2,0,0,0))+
            chunk(b'IDAT',zlib.compress(b'\0\x80\xb0\xef'))+chunk(b'IEND',b''))


class Cases(SourceFixture):
    def make(self,text=ZH,language='zh-Hant',role='reference',**grants):
        data=self.scan(text)
        data['edition']=language
        for area in data['areas']:
            use=role in ('reference','original')
            area.update(role=role,language=language,trusted=use,read=use,cite=use)
            area.update(grants)
        return self.add(data)

    def work(self,text=LATER,language='zh-Hans'):
        self.work_record=self.make(text,language,'body')
        b=self.save('publish',ref(self.work_record))['book']
        work=sources.work(self.s,self.sid,b)
        self.target=align.anchor(work)
        self.chapters=[]
        for row in work['sections']:
            current=dict(self.target,section=row['id'])
            entries=visibility._work_blocks(self.s,self.sid,current)[2]
            self.chapters.append([(dict(current,block=r.block,offset=0),self.s.unit(r.unit)) for r in entries])
        return work

    def pair(self,left,right):
        result=self.save('pair',dict(origin=bounds(left),target=bounds(right)))
        self.params=dict(pair=pin(result),left=bounds(left)['first'],right=bounds(right)['first'])
        return align.preview(self.s,self.sid,self.params)

    def save_groups(self,a,confirmed=(),skip=()):
        groups=[align.take(g,('left','right','state')) for g in a['groups']]
        for i in confirmed:groups[i]['state']='confirmed'
        for i in skip:groups[i]['state']='skipped'
        result=self.save('align',dict(self.params,revision=a['revision'],snapshot=a['snapshot'],groups=groups))
        return dict(alignment=pin(result))

    def scope(self,r):
        return dict(ref(r),section=bounds(r)['first'])

    def rows(self,scope):
        return witness.page(self.s,self.sid,dict(scope=scope))['items']

    def packet(self,scope,*indices):
        rows=self.rows(scope)
        return dict(scope=scope,selected=[rows[i]['id'] for i in indices])

    def preview(self,params):
        return runs.preview(self.s,self.sid,params)

    def extract(self,params,items,*,callback=None,retry=None,expected='completed'):
        preview=self.preview(params)
        self.calls=[]
        def api(url,route,packet,key,local_only,timeout,dispatch):
            self.calls.append(packet)
            dispatch('started')
            if callback:callback()
            dispatch('returned')
            return render(items)
        with patch.object(runs.local_services.pool,'hold',return_value=nullcontext()), \
             patch.object(runs.providers,'api_call',api):
            body=dict(params,request_key=uid(),confirmed=True,signature=preview['signature'],retry=retry)
            ident=runs.start(self.s,self.root,self.sid,body)['id']
            deadline=time.monotonic()+6
            while ident in runs._cancels and time.monotonic()<deadline:
                time.sleep(.005)
            self.assertNotIn(ident,runs._cancels)
        self.run_id=ident
        result=runs.status(self.s,self.sid,dict(id=ident))
        self.assertEqual(result['state'],expected,result.get('message'))
        return memory.inventory(self.s,self.sid,dict(run=ident))['items']

    def approve(self,entry,**more):
        return self.save('decide',dict(claim=pin(entry),decision='approve',**more))

    def bind(self,approved,**more):
        data=dict(claim=pin(approved),target=self.chapters[0][0][0],mode='mapping',confirmed=True)
        data.update(more)
        return self.save('bind',data)


class Alignment(Cases):
    def test_aligned_split_merge_gap_and_undo(self):
        l=self.make('第一卷 序章\n暴風停了，星砂飛舞。\n只有臺版的字句。\n守門人開門了。\n小雅抬起頭來。\n天亮了，他們一起回家。\n')
        r=self.make('第一卷 序章\n暴风停了，\n星砂飞舞。\n守门人开门了。小雅抬起头来。\n天亮了，他们一起回家。\n','zh-Hans')
        a=self.pair(l,r)
        self.assertEqual([(len(g['left']),len(g['right'])) for g in a['groups']],[(1,1),(1,2),(1,0),(2,1),(1,1)])
        self.assertTrue(all(g['state']=='pending' for g in a['groups']))
        self.assertRaises(Conflict,self.save_groups,a,[2])
        doc=self.save_groups(a,[1,3],[2])
        self.assertRaises(Conflict,self.save_groups,a,[1])
        rows=self.rows(doc)
        self.assertEqual(len(rows),2)
        self.assertEqual((len(rows[0]['other']),len(rows[1]['target'])),(2,2))
        self.assertRaises(Conflict,self.preview,self.packet(doc,0,1))
        b=align.preview(self.s,self.sid,self.params)
        self.assertEqual(self.save_groups(b),doc)
        b['groups'][3]['state']='pending'
        self.assertEqual(len(self.rows(self.save_groups(b))),1)
        self.assertRaises(Conflict,self.rows,doc)
        b=align.preview(self.s,self.sid,self.params)
        b['groups'].pop()
        self.assertRaises(Conflict,self.save_groups,b)

    def test_sections_and_short_story_require_confirmation(self):
        entries=lambda *titles:[dict(id=t,title=t,blocks=12) for t in titles]
        choices=matcher.sections(entries('第九卷 2章 夜風','短篇 邁向花開的未來'),
                                 entries('3章 夜風','短篇 迈向花开的未来','2章 夜风'))
        self.assertEqual([o['options'][0]['section'] for o in choices],['2章 夜风','短篇 迈向花开的未来'])
        self.assertFalse(any(o['section']=='3章 夜風' for o in choices[0]['options']))
        self.assertTrue(align.placeholder('（插圖００２）'))
        self.assertFalse(align.placeholder('她拿出插圖002給我看。'))
        self.assertFalse(align.placeholder('插圖'))
        self.assertFalse(matcher.anchors(['同一句話出現兩次']*2,['同一句話出現兩次']))
        for n,m in [(2,130),(240,2),(0,7),(6,0),(42,38)]:
            groups=list(matcher._window([('好',False)]*n,[('是',True)]*m,True,[]))
            self.assertEqual((sum(x for x,y,_ in groups),sum(y for x,y,_ in groups)),(n,m))

    def test_duplicate_coverage_and_cross_section_confirmations_rejected(self):
        a=self.pair(self.make(),self.make(JP+'第一巻 第一章\n次の夜には星が見えた。\n','ja','original'))
        a['groups'][2]['left']=a['groups'][1]['left']
        self.assertRaises(Conflict,self.save_groups,a)
        a=align.preview(self.s,self.sid,self.params)
        self.save_groups(a,[1])
        chapters=align.preview(self.s,self.sid,dict(pair=self.params['pair']))
        self.params['right']=chapters['right'][-1]['id']
        b=align.preview(self.s,self.sid,self.params)
        b['groups']=[dict(left=[x['id'] for x in b['left']],right=[y['id'] for y in b['right']],state='pending')]
        self.assertRaises(Conflict,self.save_groups,b,[0])

    def test_saved_elapsed_and_bulk_confirmable_anchor_survive_reopening(self):
        a=self.pair(self.make(),self.make(ZH.replace('千夏','千奈'),'zh-Hant'))
        groups=[align.take(g,('left','right','state')) for g in a['groups']]
        saved=self.save('align',dict(self.params,revision=0,snapshot=a['snapshot'],groups=groups,active_ms=4600))
        self.restart()
        current=align.preview(self.s,self.sid,self.params)
        self.assertEqual(current['active_ms'],4600)
        self.assertEqual(current['groups'][1]['reason'],'雙側唯一原句')
        self.assertEqual(self.save_groups(current),dict(alignment=pin(saved)))

    def test_pairing_never_opens_private_text(self):
        private=self.make(read=False,cite=False,trusted=False)
        with self.assertRaises(ValueError):self.pair(private,self.make(JP,'ja','original'))
        with self.assertRaises(ValueError):self.rows(self.scope(private))


class Artwork(Cases):
    def setUp(self):
        super().setUp()
        self.destination=ref(self.make())
        self.images=ref(self.make(fixture({'art.png':png()}),'ja','images'))
        self.default=dict(origin=self.images,target=self.destination)

    def inspect(self,target=None):
        return art.preview(self.w,self.sid,dict(self.default,target=target or self.destination))

    def place(self,index,placement,anchor=None,target=None,revision=None):
        current=self.inspect(target)['items'][index]
        return self.save('place',dict(self.default,target=target or self.destination,
            occurrence=current['occurrence'],revision=current['revision'] if revision is None else revision,
            placement=placement,anchor=anchor))

    def build(self,placements=None):
        return self.save('illustrated',dict(title='星砂補圖',target=self.destination,
            placements=self.inspect()['placements'] if placements is None else placements))['edition']

    def count(self,ident):
        with zipfile.ZipFile(editions.path(self.s,ident)) as arc:
            chapters=[arc.read(p) for p in arc.namelist() if p.endswith('.xhtml')]
            return sum(x.count(b'<img ') for x in chapters),sum(1 for p in arc.namelist() if p.endswith('.png'))

    def test_same_image_two_occurrences_old_edition_preserved(self):
        start=self.inspect()
        self.assertEqual(len(start['items']),2)
        self.assertNotEqual(start['items'][0]['occurrence'],start['items'][1]['occurrence'])
        self.assertFalse(start['visible_text'])
        self.assertFalse(start['before'] or start['after'] or start['suggestion'])
        self.assertTrue(start['data_url'].startswith('data:image/png;base64,'))
        self.place(0,'front')
        self.assertRaises(Conflict,self.place,0,'appendix',revision=0)
        self.place(1,'appendix')
        self.assertRaises(Conflict,self.build,start['placements'])
        a=self.build()
        self.assertEqual(self.count(a),(2,1))
        self.place(0,'hidden')
        self.assertEqual(self.count(self.build()),(1,1))
        self.place(0,'restore')
        self.assertEqual(self.inspect()['items'][0]['placement'],'front')
        self.place(0,'none')
        self.place(1,'none')
        self.assertEqual(self.count(self.build()),(0,0))
        self.assertEqual(self.count(a),(2,1))
        self.assertEqual(self.s.rows('SELECT id FROM books'),[])

    def test_target_and_source_versions_are_enforced_for_work(self):
        work=self.work()
        at,unit=self.chapters[0][1]
        anchor=align.take(at,('section','block'))
        self.place(1,'after',anchor,self.target)
        self.assertRaises(Conflict,self.place,1,'before',dict(anchor,block=uid()),self.target)
        self.assertEqual(len(art.for_work(self.s,work['book'])),1)
        self.assertFalse(self.inspect()['active'])
        payload=self.s.export(work['book'],False,True)
        if isinstance(payload,tuple):payload=payload[0]
        with zipfile.ZipFile(io.BytesIO(payload)) as arc:
            self.assertEqual(sum(1 for n in arc.namelist() if n.endswith('.png')),1)
        self.assertEqual(self.s.unit(unit['id'])['version'],unit['version'])
        self.save('enabled',dict(source=self.images['source'],revision=1,enabled=False))
        self.assertFalse(art.for_work(self.s,work['book']))
        self.assertRaises(Conflict,self.inspect)


class Extraction(Cases):
    def test_knowledge_windows_and_local_spelling_hints(self):
        spec=self.scope(self.make('第一卷 序章\n'+''.join(f'小光走過第{i}扇門。\n' for i in range(18))))
        groups=runs.batches(self.s,self.sid,dict(scope=spec))['groups']
        self.assertEqual([len(g['selected']) for g in groups],[8,8,3])
        for group in groups:
            self.assertEqual(group['signature'],self.preview(dict(scope=spec,selected=group['selected']))['signature'])
        term=dict(original='北方古王國',surface='北方古王國')
        self.assertFalse(gate._matches(term,'zh-Hans','前往北方新王国'))
        self.assertEqual(gate._near_forms(term,'zh-Hans','前往北方新王国'),[('北方新王国','北方古王国')])

    def test_batch_plan_preserves_receipts_and_boundaries(self):
        scope=self.scope(self.make())
        def plan():
            return runs.batches(self.s,self.sid,dict(scope=scope))['groups']
        batch=plan()[0]
        self.assertEqual(batch['signature'],self.preview(dict(scope=scope,selected=batch['selected']))['signature'])
        self.extract(self.packet(scope,1),[item('月島光','月島光走到星砂塔前。')])
        groups=plan()
        self.assertEqual([k for g in groups for k in g['selected']],[x['id'] for x in self.rows(scope)])
        self.assertEqual([g['first'] for g in groups if g['state']=='completed'],[2])
        with self.s.db:
            self.s.db.execute("UPDATE reference_runs SET state='unknown' WHERE series=?",(self.sid,))
        self.assertEqual([g['first'] for g in plan() if g['state']=='unknown'],[2])

    def test_single_language_exact_proof_and_no_reverse_or_remote_inference(self):
        spec=self.scope(self.make())
        params=self.packet(spec,1)
        preview=self.preview(params)
        self.assertEqual(preview['direction'],'zh-only')
        self.assertNotIn('千夏',str(preview['messages']))
        self.assertNotIn(spec['section'],str(preview['messages']))
        self.assertRaises(ValueError,self.preview,dict(params,profile=dict(runs.profile(None),base_url='https://example.invalid/v1')))
        self.assertRaises(ValueError,self.preview,dict(params,profile=dict(runs.profile(None),local_only=False)))
        self.assertRaises(ValueError,self.preview,self.packet(spec,1,1))
        self.assertRaises(ValueError,self.preview,self.packet(spec,1,3))
        one=item('月島光','月島光走到星砂塔前。')
        records=self.extract(params,[one,one,dict(one,original='月島ひかり'),dict(one,reading='ひかり'),
                              dict(one,quote='別處的月島光。')])
        self.assertEqual(len(self.calls),1)
        self.assertEqual(len(records),4)
        issues=[i for i in records if i['issue']]
        self.assertEqual(len(issues),3)
        for i in issues:self.assertRaises(Conflict,self.approve,i,confirmed=True)
        valid=next(i for i in records if not i['issue'])
        approved=self.approve(valid,confirmed=True,entity='new')
        proof=memory.proofs(self.s,dict(approved,series=self.sid))
        self.assertEqual(len(proof),1)
        self.assertEqual(proof[0]['mention'],[0,3])
        self.assertEqual(proof[0]['text'],'月島光')
        self.restart()
        previous=self.preview(params)['previous']
        self.assertEqual(previous['state'],'completed')
        self.assertEqual(previous['metrics']['usage']['output_tokens'],50)
        self.extract(params,[])
        self.assertFalse(self.calls)
        self.assertEqual(self.run_id,previous['id'])

    def test_bilingual_requires_confirmed_groups_with_two_grounded_sides(self):
        l=self.make()
        mono=self.packet(self.scope(l),1)
        name=item('月島光','月島光走到星砂塔前。')
        existing=self.approve(self.extract(mono,[name])[0],entity='new')
        a=self.pair(l,self.make(JP,'ja','original'))
        doc=self.save_groups(a,[1])
        params=self.packet(doc,0)
        self.assertEqual(len(self.rows(doc)),1)
        other=dict(name,original='月島ひかり',original_quote='月島ひかりは星砂の塔に着いた。')
        entries=self.extract(params,[other,dict(other,original_quote='ひーちゃん'),name])
        self.assertEqual(sum(bool(o['issue']) for o in entries),2)
        hit=next(i for i in entries if not i['issue'])
        self.assertRaises(Conflict,self.approve,hit)
        claim=self.approve(hit,entity=existing['entity'],confirmed=True)
        proof=memory.proofs(self.s,dict(claim,series=self.sid))
        self.assertEqual([p['language'] for p in proof],['zh-Hant','ja'])
        self.assertEqual([p['mention'] for p in proof],[[0,3],[0,5]])
        self.assertEqual(memory.get(self.s,self.sid,pin(existing))['state'],'approved')
        a=align.preview(self.s,self.sid,self.params)
        revised=self.save_groups(a,[2])
        self.assertEqual(self.preview(self.packet(revised,0))['previous']['id'],self.run_id)
        self.assertRaises(Conflict,self.preview,params)
        self.assertEqual(memory.detail(self.s,self.sid,pin(claim))['state'],'approved')
        a=align.preview(self.s,self.sid,self.params)
        a['groups'][1]['state']='pending'
        self.save_groups(a)
        self.assertRaises(Conflict,memory.detail,self.s,self.sid,pin(claim))
        again=self.save_groups(align.preview(self.s,self.sid,self.params),[1])
        self.assertIsNone(self.preview(self.packet(again,0))['previous'])
        self.assertRaises(Conflict,memory.detail,self.s,self.sid,pin(claim))
        self.assertEqual(memory.inventory(self.s,self.sid,dict(state='approved'))['total'],1)

    def test_japanese_only_is_an_index_never_a_translation(self):
        spec=self.scope(self.make(JP,'ja','original'))
        params=self.packet(spec,1)
        candidate=self.extract(params,[item('月島ひかり','月島ひかりは星砂の塔に着いた。',reading='ひかり')])[0]
        record=self.approve(candidate,confirmed=True,entity='new')
        data,recorded=memory.checked(self.s,self.sid,memory.get(self.s,self.sid,pin(record)))
        self.assertEqual(data['direction'],'ja-index')
        self.assertRaises(Conflict,gate._grant,data,recorded,False)

    def test_relations_speaker_limits_and_edited_versions(self):
        spec=self.scope(self.make())
        params=self.packet(spec,2,3)
        address=item('小光','「小光，請過來。」千夏叫道。',kind='address',form='nickname',speaker='千夏')
        relation=item('姊姊','千夏是月島光的姊姊。',2,kind='relation',subject='千夏',predicate='姊姊',object='月島光')
        rows=self.extract(params,[address,relation,dict(relation,object='瑪莉'),dict(address,speaker='另有其人')])
        self.assertEqual(sum(bool(i['issue']) for i in rows),2)
        relation_claim=next(r for r in rows if r['item']==relation)
        self.assertRaises(Conflict,self.approve,relation_claim)
        rel=self.approve(relation_claim,confirmed=True)
        self.assertEqual(memory.detail(self.s,self.sid,pin(rel))['context']['status'],'reported')
        addr=next(r for r in rows if r['item']==address)
        self.assertRaises(Conflict,self.save,'decide',dict(batch=[pin(addr)]))
        first=self.approve(addr,confirmed=True,entity='new')
        self.work()
        self.assertRaises(Conflict,self.bind,first)
        self.bind(first,mode='window',until=self.chapters[1][0][0])
        change=self.save('decide',dict(claim=pin(first),decision='edit',item=dict(address,note='兒時暱稱')))
        self.assertEqual(change['state'],'candidate')
        self.assertEqual(memory.inventory(self.s,self.sid,dict(state='candidate'))['identities'][0]['id'],first['entity'])
        self.assertRaises(Conflict,self.bind,first)
        revised=self.approve(change,entity=first['entity'],confirmed=True)
        self.assertEqual(revised['entity'],first['entity'])
        self.assertEqual(len(memory.detail(self.s,self.sid,pin(revised))['history']),4)
        self.assertRaises(Conflict,self.bind,rel)

    def test_relation_links_are_explicit_and_same_identity_is_not_allowed(self):
        spec=self.scope(self.make())
        params=self.packet(spec,3)
        sentence='千夏是月島光的姊姊。'
        entries=self.extract(params,[item('千夏',sentence),item('月島光',sentence),
            item('姊姊',sentence,kind='relation',subject='千夏',predicate='姊姊',object='月島光')])
        by_word={r['item']['surface']:r for r in entries}
        sub=self.approve(by_word['千夏'],entity='new')['entity']
        obj=self.approve(by_word['月島光'],entity='new')['entity']
        relationship=by_word['姊姊']
        self.assertRaises(Conflict,self.approve,relationship,confirmed=True,
                          context=dict(subject_entity=sub,object_entity=sub))
        ctx=dict(subject_entity=sub,object_entity=obj,status='fact',known_by='敘事者',period='序章')
        confirmed=self.approve(relationship,confirmed=True,context=ctx)
        self.assertEqual(memory.detail(self.s,self.sid,pin(confirmed))['context'],ctx)
        row=self.s.db.execute('SELECT subject_entity,object_entity FROM series_relationships').fetchone()
        self.assertEqual(tuple(row),(sub,obj))
        self.assertEqual(memory.inventory(self.s,self.sid,dict(entity=sub))['total'],1)

    def test_inactive_namesake_cannot_shadow_an_unrelated_approval(self):
        first=self.make()
        phrase=item('月島光','月島光走到星砂塔前。')
        owner=self.approve(self.extract(self.packet(self.scope(first),1),[phrase])[0],entity='new')
        self.save('enabled',dict(source=first['source'],revision=1,enabled=False))
        second=self.make(ZH.replace('星砂塔','黎明塔'))
        rows=self.extract(self.packet(self.scope(second),1),[dict(phrase,quote='月島光走到黎明塔前。')])
        self.assertFalse(rows[0]['flags'])
        self.assertRaises(Conflict,self.approve,rows[0],entity=owner['entity'])
        replacement=self.approve(rows[0],entity='new')
        self.assertNotEqual(owner['entity'],replacement['entity'])

    def test_untrusted_and_revoked_during_dispatch(self):
        source=self.make(trusted=False,cite=False)
        params=self.packet(self.scope(source),1)
        name=item('月島光','月島光走到星砂塔前。')
        candidate=self.extract(params,[name])[0]
        self.assertRaises(Conflict,self.approve,candidate,confirmed=True)
        def revoke():
            self.save('enabled',dict(source=source['source'],revision=1,enabled=False))
        self.assertFalse(self.extract(self.packet(self.scope(source),2),[name],callback=revoke,expected='failed'))
        self.assertRaises(Conflict,self.preview,params)
        self.assertRaises(Conflict,memory.detail,self.s,self.sid,pin(candidate))
        rows=memory.inventory(self.s,self.sid,dict(state='inactive'))
        self.assertEqual(rows['total'],1)
        self.assertNotIn('月島光',str(rows))

    def test_unknown_is_not_automatically_retried_and_can_be_restored(self):
        source=self.make('第一卷 序章\n'+''.join(f'小光走過第{i}扇門。\n' for i in range(40)))
        spec=self.scope(source)
        ids=[witness.page(self.s,self.sid,dict(scope=spec,offset=i))['items'][0]['id'] for i in (29,30)]
        params=dict(scope=spec,selected=ids)
        restored=witness.page(self.s,self.sid,dict(scope=spec,locate=ids))
        self.assertEqual([r['index'] for r in restored['located']],[29,30])
        def interrupt():
            raise OSError()
        self.extract(params,[],callback=interrupt,expected='unknown')
        ident=self.run_id
        self.assertRaises(Conflict,self.extract,params,[])
        self.assertFalse(self.calls)
        self.extract(params,[],retry=ident)
        self.assertEqual(len(self.calls),1)
        self.assertFalse(any(g['state']=='unknown' for g in runs.batches(self.s,self.sid,dict(scope=spec))['groups']))
        with self.s.db:
            self.s.db.execute("UPDATE reference_runs SET state='sent' WHERE id=?",(self.run_id,))
        runs.recover(self.s)
        self.assertEqual(self.preview(params)['previous']['state'],'unknown')
        self.assertRaises(Conflict,runs._parse,render([],'length'),runs.profile(None),{})

    def test_scene_and_length_limits_no_silent_truncation(self):
        spec=self.scope(self.make('第一卷 序章\n'+'小光看著星砂塔。'*520+'\n'))
        self.assertRaises(ValueError,self.preview,self.packet(spec,1))
        self.assertRaises(ValueError,self.preview,dict(scope=spec,selected=[uid() for _ in range(9)]))
        spec=self.scope(self.make('第一卷 序章\n小光說起過去的事。\n＊＊＊\n十年後的正午。\n'))
        self.assertRaises(Conflict,self.preview,self.packet(spec,1,2))


class ShortNameDelivery(Cases):
    def test_full_form_override_does_not_hide_independent_address(self):
        import galtransl_wire, sakura_wire
        zh=self.make('第一卷 序章\n「叫我小莉。」\n',send=False)
        ja=self.make('第一巻 序章\n「リリと呼んで。」\n','ja','original',send=False)
        spec=self.save_groups(self.pair(zh,ja),[1])
        original=item('小莉','叫我小莉',original='リリ',original_quote='リリと呼んで',
                      form='nickname',kind='address')
        entry=self.extract(self.packet(spec,0),[original])[0]
        approved=self.approve(entry,entity='new',confirmed=True)
        self.work('第二巻 第一章\nリリアは歩いた。\n「リリさん！」\n第二巻 第二章\nリリアは微笑んだ。\n','ja')
        self.bind(approved)
        self.assertEqual(self.chapters[0][1][1]['id'],self.chapters[0][2][1]['id'])
        def snapshot(chapter,*terms):
            snap=dict(task='translate',terms=list(terms),source_language='ja')
            gate.attach(self.s,self.chapters[chapter][1][1],dict(backend='convert'),list(terms),snap)
            return snap
        full=dict(source='リリア',target='莉莉亞',kind='人物')
        self.assertEqual(snapshot(1)['terms'],[])
        both=snapshot(0,full)
        self.assertEqual([(x['source'],x['target']) for x in both['terms']],[('リリア','莉莉亞'),('リリ','小莉')])
        for part,expect,skip in [('リリアは歩いた。','リリア','リリ'),('「リリさん！」','リリ','リリア')]:
            prompt=sakura_wire.prompt(both,[part])
            self.assertIn(expect+'->',prompt)
            self.assertNotIn(skip+'->',prompt)
            self.assertEqual([r['source'] for r in galtransl_wire.context_for(both,[part])['terms']],[expect])
        override=dict(full,source='リリ',target='莉莉')
        self.assertEqual(snapshot(0,override)['terms'],[override])
        self.save('decide',dict(claim=pin(approved),decision='withdraw'))
        self.assertEqual(snapshot(0,full)['terms'],[full])

    def test_name_boundaries_match_projection_and_review(self):
        import knowledge_route, name_consistency, person_context
        for name,other in [('リリ','リリア'),('リリ','マリリ'),('リリ','リリー'),('Ann','Anna')]:
            term=dict(source=name,target='小莉',kind='人物')
            self.assertFalse(name_consistency.conflicts(other,'另有其人',[term]))
            self.assertFalse(name_consistency.matched_sources(other,{name}))
            self.assertFalse(person_context.translation_rules(dict(person_context=dict(
                name_forms=[dict(term,approval='editorial_registered',form_type='小名')])),other))
            text=other+'と'+name+'様。'
            self.assertEqual(name_consistency.matched_sources(text,{name}),{name})
            self.assertTrue(name_consistency.conflicts(text,'漏譯',[term]))
            mapping=dict(terms=[term])
            choice=dict(source=name,target='莉莉')
            self.assertEqual(knowledge_route.draft_rules(mapping,text,scoped=[choice])[0],[])
        # Plain vocabulary and Han spellings retain the established matching policy.
        self.assertEqual(gate._matches(dict(kind='term',original='マナ'),'ja','マナストーン'),['マナ'])
        self.assertEqual(gate._matches(dict(kind='address',original='星乃'),'ja','星乃様'),['星乃'])


class FirstUse(Cases):
    def setUp(self):
        super().setUp()
        self.source=self.make(send=True)
        self.work()
        self.at,self.unit=self.chapters[0][1]
        self.book=self.unit['book']
        self.entry=item('月島光','月島光走到星砂塔前。')
        self.params=self.packet(self.scope(self.source),1)
        self.record=self.extract(self.params,[self.entry])[0]
        self.claim=self.approve(self.record,entity='new')

    def lookup(self,**kwargs):
        args=dict(at=self.at,language='zh-Hans',remote=False)
        args.update(kwargs)
        return gate.preview(self.s,self.sid,args)['items']

    def snapshot(self,remote=False,language='zh-Hans'):
        result=dict(unit_id=self.unit['id'],source_language=language,task='translate',terms=[])
        gate.attach(self.s,self.unit,dict(backend='codex' if remote else 'convert'),self.s.terms(self.book),result)
        return result

    def insert(self,snap):
        request,job=uid(),uid()
        with self.s.atomic_write():
            self.s.db.execute("INSERT INTO jobs VALUES(?,?,?,'running',0,0,1,NULL,?)",
                              (job,self.book,dumps(dict(backend='codex')),time.time()))
            self.s.db.execute("INSERT INTO requests VALUES(?,?,0,?,?,NULL)",(request,job,self.unit['id'],dumps(snap)))
            gate.record(self.s,request,self.book,self.unit['id'],snap)
            dispatch_state.pin(self.s,request,snap,uid())
        return request

    def test_disclosure_point_and_grant_are_applied_to_entire_work_unit(self):
        self.assertFalse(self.lookup())
        self.bind(self.claim,target=dict(self.at,offset=1))
        self.assertFalse(self.lookup())
        self.assertTrue(self.lookup(at=self.chapters[1][1][0]))
        self.assertFalse(self.lookup(language='ja'))
        self.assertFalse(gate.is_remote(dict(backend='chat',local_only=True,base_url='http://127.0.0.1:8080/v1')))
        self.assertTrue(gate.is_remote(dict(backend='chat',local_only=False,base_url='http://127.0.0.1:8080/v1')))
        self.assertTrue(gate.is_remote(dict(backend='codex',local_only=True)))
        self.assertTrue(gate.is_remote(dict(backend='chat',local_only=True,base_url='https://example.invalid/v1')))

    def test_late_candidate_and_mcp_supplement_cannot_bypass_withdrawal(self):
        import server,providers
        from types import SimpleNamespace
        # A Chinese chapter is always offline. Test MCP only on a distinct
        # Japanese work with explicitly shareable evidence on both sides.
        jp=self.make(JP,'ja','original',send=True)
        spec=self.save_groups(self.pair(self.source,jp),[1])
        original=dict(self.entry,original='月島ひかり',original_quote='月島ひかりは星砂の塔に着いた。')
        hit=self.extract(self.packet(spec,0),[original])[0]
        self.claim=self.approve(hit,entity=self.claim['entity'],confirmed=True)
        self.work('第二巻 序章\n月島ひかりは私の隣に立って、にこにこと笑っていた。\n','ja')
        self.at,self.unit=self.chapters[0][1]
        self.book=self.unit['book']
        binding=self.bind(self.claim)
        self.assertTrue(self.lookup(remote=True,language='ja'))
        snap=self.snapshot(remote=True,language='ja')
        req=self.insert(snap)
        self.assertNotIn(self.claim['id'],providers.prompt(snap))
        self.assertNotIn(self.entry['quote'],providers.prompt(snap))
        self.assertIn('月島光',providers.prompt(snap))
        scope=SimpleNamespace(state=SimpleNamespace(scope=dict(request=req)))
        def get():
            with patch.object(server,'store',self.s):
                return server._mcp_call(dict(name='epub_get_context',arguments=dict(request_id=req)),scope)
        self.assertEqual(get()['terms'][0]['source'],'月島ひかり')
        self.assertIsNotNone(dispatch_state.check(self.s,req,snap))
        with self.s.atomic_write():
            candidate=self.s._revision(self.unit,self.unit['source_text'],'model',request=req)
        self.save('unbind',pin(binding))
        self.assertFalse(self.lookup(language='ja'))
        self.assertFalse(self.snapshot(True,'ja')['terms'])
        self.assertRaises(Conflict,get)
        self.assertRaises(Conflict,dispatch_state.check,self.s,req,snap)
        self.assertRaises(Conflict,self.s.select,self.unit['id'],candidate,self.unit['version'],False)
        self.assertFalse(self.s.unit(self.unit['id'])['selected'])

    def test_missing_receipt_and_manual_override_fail_closed(self):
        self.bind(self.claim)
        snap=self.snapshot()
        req=self.insert(snap)
        wrong_unit=self.chapters[1][1][1]
        self.assertRaises(Conflict,gate.guard_candidate,self.s,req,wrong_unit['id'])
        self.s.db.execute('DELETE FROM reference_receipts WHERE request=?',(req,))
        self.assertRaises(Conflict,dispatch_state.check,self.s,req,snap)
        self.assertRaises(Conflict,gate.guard_candidate,self.s,req,self.unit['id'])
        manual=dict(source='月岛光',kind='人物',target='光',aliases=[],name_forms=[])
        self.assertFalse(gate.rules(self.s,self.unit,'zh-Hans',False,[manual]))
        with patch('person_search.choices',return_value={(0,3):(1,dict(source='月岛光'))}):
            self.assertFalse(self.lookup())
        with patch('name_rules.effective',return_value=[manual]):
            self.assertFalse(self.lookup())

    def test_distinct_namesakes_cannot_be_merged_or_chosen_by_count(self):
        self.bind(self.claim)
        source=self.make(ZH.replace('星砂塔前','水晶城前'))
        rival=dict(self.entry,quote='月島光走到水晶城前。')
        other=self.extract(self.packet(self.scope(source),1),[rival])[0]
        self.assertRaises(Conflict,self.approve,other,confirmed=True)
        self.assertRaises(Conflict,self.save,'decide',dict(batch=[pin(other)]))
        second=self.approve(other,confirmed=True,entity='new',label='水晶城的月島光')
        self.assertNotEqual(second['entity'],self.claim['entity'])
        other_scope=self.bind(second)
        self.assertFalse(self.lookup())
        self.assertFalse(self.lookup(remote=True))
        self.save('unbind',pin(other_scope))
        self.assertEqual(len(self.lookup()),1)

    def test_unverified_addresses_never_enter_batch_and_decision_is_atomic(self):
        source=self.make('第一卷 序章\n霜月明站在天台上。\n有人叫他小明。\n')
        record=self.extract(self.packet(self.scope(source),1,2),[item('霜月明','霜月明站在天台上。'),
            item('小明','有人叫他小明。',2,kind='address',form='nickname')])
        selected=sorted(record,key=lambda x:x['item']['row'])
        self.assertRaises(Conflict,self.save,'decide',dict(batch=[pin(o) for o in selected]))
        self.assertEqual(memory.get(self.s,self.sid,pin(selected[0]))['state'],'candidate')
        self.assertEqual(self.save('decide',dict(batch=[pin(selected[0])]))['items'][0]['state'],'approved')

    def test_first_use_japanese_and_remote_permission_require_both_sides(self):
        jp=self.make(JP,'ja','original',send=False)
        pair=self.pair(self.source,jp)
        spec=self.save_groups(pair,[1])
        original=dict(self.entry,original='月島ひかり',original_quote='月島ひかりは星砂の塔に着いた。')
        candidate=self.extract(self.packet(spec,0),[original])[0]
        claim=self.approve(candidate,entity=self.claim['entity'],confirmed=True)
        self.work('第二巻 第一章\n月島ひかりが青い鳥を見つけた。\n','ja')
        at,u=self.chapters[0][1]
        self.bind(claim)
        self.assertEqual(self.lookup(at=at,language='ja')[0]['term']['source'],'月島ひかり')
        self.assertFalse(self.lookup(at=at,language='ja',remote=True))
        import sakura_wire,galtransl_wire
        result=dict(task='translate',terms=[],source_language='ja')
        gate.attach(self.s,u,dict(backend='chat',base_url='http://127.0.0.1:8123/v1',local_only=True),[],result)
        self.assertIn('月島ひかり->月島光',sakura_wire.prompt(result,['月島ひかりが来た。']))
        self.assertIn('月島光',str(galtransl_wire.context_for(result,['月島ひかりが来た。'])))
        self.assertNotIn('星砂塔',str(galtransl_wire.context_for(result,['月島ひかりが来た。'])))
        self.assertNotIn('月島光',sakura_wire.prompt(result,['彼女が来た。']))
        a=align.preview(self.s,self.sid,self.params)
        a['groups'][1]['state']='pending'
        self.save_groups(a)
        self.assertFalse(self.lookup(at=at,language='ja'))
        self.assertRaises(Conflict,gate.guard,self.s,u['book'],result,u['id'])


if __name__=='__main__':
    unittest.main()
