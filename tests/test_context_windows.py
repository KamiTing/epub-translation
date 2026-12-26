"""Stage A. Reproducible with the included fixtures and no service credentials."""
from pathlib import Path
import json
import sys
import tempfile
import unittest
from unittest.mock import patch

sys.path.insert(0,str(Path(__file__).resolve().parents[1]/'core'))
import context_access as access
import context_boundaries as boundaries
import context_positions as pos
import context_preview as preview
import book_pipeline
import dispatch_state
import drafts
import epub
import finalization
import memory_context
import memory_pages
import review_state
import segmentation
import server
from store import Conflict,Store,dumps
from understanding_fixture import fixture


def unit(i,text,**change):
    u=dict(id=f'{i:08x}'+'a'*24,ordinal=i,source_sha256=pos.sha(text),source_text=text,
           resource='page',mapping={},chapter=0,node=i,tag='p',block_id='b'+str(i))
    u.update(change)
    return u


def sample(*strings):
    return pos.project([unit(i,text) for i,text in enumerate(strings)],'source','chapter')


class Positions(unittest.TestCase):
    def test_normalization_and_utf16(self):
        text=' Ａ　ｶﾞ 👩🏽\u200d💻 e\u0301ﬁ　'
        view=pos.search_view(text)
        self.assertEqual(view.text,'aガ👩🏽\u200d💻éfi')
        self.assertEqual(view.source(0,2),(1,5))
        self.assertEqual(view.offsets(1,5),(0,2))
        self.assertIsNone(view.offsets(0,5))
        self.assertIsNone(view.offsets(3,4))
        with self.assertRaises(ValueError):view.source(len(view.text)-1,len(view.text))
        with self.assertRaises(ValueError):view.offsets(0,len(text)+1)
        self.assertEqual(pos.utf16_range('水🌠光',1,2),[1,3])
        self.assertEqual(pos.codepoints('水🌠光',1,3),[1,2])
        with self.assertRaises(ValueError):pos.codepoints('水🌠光',1,2)

    def test_ruby_and_markup(self):
        node=epub.xml('<p>走<ruby>王<em>都</em><rp>(</rp><rt>ルミナ</rt><rp>)</rp></ruby><br/>へ<img src="a"/>。</p>'.encode())
        raw,mapping=epub.tokenize(node,'a'*32)
        text,offsets=pos.inline_text(raw,mapping)
        self.assertEqual(text,'走王都へ。')
        self.assertEqual(''.join(raw[k] for k in offsets),text)
        runs,marks=pos.node_map(node)
        self.assertEqual(marks[0],dict(kind='ruby',cp=[1,3],reading='ルミナ'))
        self.assertEqual([p['kind'] for p in marks],['ruby','br','img'])
        b=pos.project([unit(0,raw,mapping=mapping)],'abc','s')[0]
        b.runs=runs;b.attachments=marks;b.origin={'path':'page','xpath':'/p'}
        for a,z in [(0,5),(1,3),(2,4)]:
            loc=b.locate(a,z)
            self.assertEqual(b.from_source(loc),(a,z))
            self.assertEqual(''.join(raw[x:y] for x,y in loc['editable']),text[a:z])
        loc['slots'][0]['slot']='hidden'
        with self.assertRaises(Conflict):b.from_source(loc)
        self.assertNotIn(2,[s.end for s in boundaries.index([b],limit=3)])

    def test_different_work_units_same_anchors_and_target_versions(self):
        parts=[unit(0,'涼。'),unit(1,'明日も。')]
        joined=segmentation.group_units(parts)[0]
        joined.update(selected='r',selected_text=segmentation.join_parts(joined,['小涼。','明天也會來。']),protection='finalized')
        a,b=pos.project([joined],'sha','s')
        p,q=pos.project(parts,'sha','s')
        self.assertEqual((a.ref(),b.ref()),(p.ref(),q.ref()))
        self.assertEqual(b.protection,'finalized')
        self.assertEqual(b.at(q.ref(0,2)),'明日')
        self.assertEqual(b.draft_at(b.aligned(0,len(b.text))),'明天也會來。')
        self.assertIsNone(b.aligned(0,2))
        self.assertEqual(b.draft_at(b.target_ref(0,2)),'明天')
        with self.assertRaises(Conflict):b.at(p.ref())
        with self.assertRaises(Conflict):b.at(dict(q.ref(),source='modified'))
        with self.assertRaises(Conflict):b.draft_at(dict(b.target_ref(0,2),revision='other'))
        damaged=pos.project([dict(joined,selected_text='遺失段落位置')],'sha','s')
        self.assertEqual([s.alignment for s in damaged],['unavailable']*2)
        self.assertTrue(all(s.target is None for s in damaged))

    def test_verified_alignment_does_not_interpolate(self):
        raw=unit(0,'朝。夜。',selected='r',selected_text='早晨。晚上。',_verified_cuts=((2,3),(4,6)))
        b=pos.project([raw],'s','c')[0]
        self.assertEqual(b.draft_at(b.aligned(2,4)),'晚上。')
        self.assertIsNone(b.aligned(1,3))
        self.assertIsNone(b.aligned(0,1))

    def test_txt_physical_positions(self):
        for enc in ['utf-16-le','utf-16-be','utf-8','big5','gb18030']:
            prefix='文'.encode(enc)
            raw=prefix+'星河\r\n'.encode(enc)
            origin={'bytes':[len(prefix),len(raw)],'line':2,'column_cp':0}
            b=sample('星河\n')[0]
            b.origin=origin
            b.bytes_at=pos.byte_map(b.text,origin,raw,enc)
            loc=b.locate(1,3)
            self.assertEqual(raw[slice(*loc['bytes'])].decode(enc),'河\r\n')
            self.assertEqual(b.from_source(loc),(1,3))
            loc['bytes'][0]+=1
            with self.assertRaises((ValueError,Conflict)):b.from_source(loc)

    def test_immutable_basis_and_duplicate_detection(self):
        u=unit(0,'あ。')
        with self.assertRaises(Conflict):pos.project([u,u],'sha','s')
        with self.assertRaises(Conflict):pos.project([dict(u,source_text='別')],'sha','s')


class Boundaries(unittest.TestCase):
    def test_question_reply_attribution_and_soft_blank(self):
        blocks=sample('前夜。','「誰？」','「私だ」','と涼は答えた。','◆◆◆','翌朝、出発した。')
        blocks[2].gap=True
        rows=boundaries.index(blocks)
        self.assertIn('可能回答',rows[2].flags)
        self.assertIn('說話者提示',rows[3].flags)
        self.assertEqual(boundaries.speaker_hint(rows[3].text),'涼')
        self.assertEqual(boundaries.speaker_hint('露娜問：「要走了嗎？」'),'露娜')
        self.assertEqual(rows[1].scope,rows[3].scope)
        self.assertEqual(rows[4].protect,'scene')
        self.assertNotEqual(rows[3].scope,rows[5].scope)
        plan=list(boundaries.windows(rows,1000,max_items=3))
        self.assertIn([1,2,3],plan)
        self.assertEqual([i for w in plan for i in w],list(range(len(rows))))

    def test_physical_newlines_are_not_dialogue_turns(self):
        rows=boundaries.index(sample('「誰ですか？」\n','「ルナです」\n','とルナは答えた。\n'))
        self.assertEqual(len(rows),3)
        self.assertNotIn('可能回答',rows[0].flags)
        self.assertIn('可能回答',rows[1].flags)
        self.assertIn('說話者提示',rows[2].flags)
        self.assertEqual(''.join(s.text for s in rows),'「誰ですか？」\n「ルナです」\nとルナは答えた。\n')

    def test_names_numbers_and_emoji_are_atomic(self):
        phrase='星霧の都殿下'
        for token in [phrase,'シゲさん','👩🏽\u200d💻','e\u0301','１２.６公里','1,000kg','🇹🇼','[[abc12345:2]]']:
            text='空。'+token+'。'
            rows=boundaries.index(sample(text),terms=['星霧の都'],limit=2)
            self.assertIn(token,[r.text for r in rows])
            self.assertEqual(''.join(r.text for r in rows),text)
            self.assertTrue(all(r.protect=='unsafe' for r in rows if len(r.text.encode())>2))

    def test_chapter_scene_lock_and_reveal_fences(self):
        blocks=sample('誰？','米娜。正体は姫だ。','王宮へ。','翌日。')
        blocks[2].protection='locked'
        blocks[-1].section='other'
        rows=boundaries.index(blocks)
        self.assertIn('可能揭露',rows[2].flags)
        self.assertNotEqual(rows[1].scope,rows[2].scope)
        for ids in boundaries.windows(rows,10000):
            self.assertEqual(len({(rows[i].scope,rows[i].protect) for i in ids}),1)
        self.assertEqual(rows[-2].protect,'locked')
        self.assertIn('章首',rows[-1].flags)

    def test_confirmed_reveal_inside_a_unit(self):
        b=sample('私、レイは王だ。レイ様。')[0]
        markers=boundaries.rule_edges([b],[dict(eligible_mentions=[dict(unit_id=b.unit,minimum_cp=8)])])
        rows=boundaries.index([b],reveals=markers)
        self.assertEqual(rows[0].end,8)
        self.assertNotEqual(rows[0].scope,rows[1].scope)
        self.assertIn('揭露分界',rows[1].flags)
        unsafe=boundaries.index([b],reveals={b.key:[3]})
        self.assertTrue(any(r.protect=='unsafe' for r in unsafe))

    def test_disclosure_evidence_and_grant_on_unit_end(self):
        u=unit(0,'朝になった。彼は王子。')
        b,c=pos.project([u,unit(1,'王子が来た。')],'s','one')
        ev=dict(unit_id=b.unit,start_cp=6,end_cp=len(b.text))
        rules=[dict(evidence=[ev],revealed_at=ev,
                    eligible_mentions=[dict(unit_id=b.unit,minimum_cp=len(b.text))])]
        markers=boundaries.rule_edges([b,c],rules,{b.unit:u})
        rows=boundaries.index([b,c],reveals=markers)
        self.assertEqual(len({s.epoch for s in rows}),3)
        self.assertEqual(len(list(boundaries.windows(rows,10000))),3)

    def test_split_oversize_clause_then_grapheme(self):
        blocks=sample('「林中傳來低鳴，天空綻放星光。」')
        rows=boundaries.index(blocks,limit=21)
        self.assertEqual(''.join(s.text for s in rows),blocks[0].text)
        self.assertIn('分句',[f for s in rows for f in s.flags])
        self.assertTrue(all(len(s.text.encode())<=21 for s in rows))
        self.assertTrue(any(s.depth for s in rows))


class WindowAccess(unittest.TestCase):
    def setUp(self):
        tmp=tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.store=Store(tmp.name)
        self.addCleanup(self.store.db.close)
        self.book=self.store.import_book(fixture(),'ja','source')
        self.units=self.store.units(self.book,0)['items']
        self.second=self.store.units(self.book,1)['items']
        self.u=self.units[1]
        self.other=self.second[1]

    def request(self,stage='translate',**changes):
        body=dict(stage=stage,chapter=0,unit=self.u['id'],profile=dict(backend='codex',model='demo'))
        body.update(changes)
        return preview.preview(self.store,self.book,body)

    def record(self,chapter,name,target,**changes):
        entity=dict(canonical_source=name,target=target,id='e',kind='person')
        g=dict(entities=[entity],aliases=[],relations=[],claims=[])
        data=dict(chapter=chapter,graph=g)
        data.update(changes)
        self.store.db.execute('INSERT INTO pipeline_memory VALUES(?,?,?,?,?)',
            ('r'+str(chapter),chapter,self.book,dumps(g),'[]'))
        return data

    def test_prior_only_first_packet_lookup_and_restored_snapshot(self):
        before=self.record(0,'レイ','先前譯名')
        self.record(1,'レイ','後章揭密')
        def attach(chapter):
            s={'mode':'combined','draft_chapters':[{'chapter':chapter,'units':[dict(unit_id='one')]}],
               '_sources':{'one':{'text':'村裡有レイ。'}}}
            memory_context.attach(self.store,self.book,s)
            return s
        early,later=attach(0),attach(1)
        self.assertEqual(early['machine_reviewed_context'],[])
        self.assertEqual(later['machine_reviewed_context'][0]['chapter'],0)
        self.assertNotIn('後章揭密',dumps([early,later]))
        self.assertEqual(len(book_pipeline.memory(self.store,self.book)),2)
        self.assertNotEqual(early['_memory_catalog']['id'],later['_memory_catalog']['id'])
        page=memory_pages.read(self.store,'r',early,'先前譯名')
        self.assertEqual(json.loads(page['json_text'])['matches'],[])
        page=memory_pages.read(self.store,'q',later,'レイ')
        self.assertIn('先前譯名',page['json_text'])
        self.assertNotIn('後章揭密',page['json_text'])
        access.check_snapshot(self.store,self.book,later)
        forged=dict(early,_memory_catalog=later['_memory_catalog'])
        with self.assertRaises(Conflict):memory_pages.read(self.store,'f',forged,'レイ')
        with self.assertRaises(Conflict):access.check_snapshot(self.store,self.book,forged)
        with self.assertRaises(Conflict):access.check_snapshot(self.store,self.book,dict(early,human_checked_context={'items':[before]}))
        self.store.db.execute('DELETE FROM pipeline_memory WHERE chapter=0')
        with self.assertRaises(Conflict):access.check_snapshot(self.store,self.book,later)
        with self.assertRaises(Conflict):memory_pages.require_complete(self.store,'q',later)

    def test_legacy_catalog_is_not_an_ordered_work_grant(self):
        snap=dict(_book=self.book,draft_chapters=[dict(chapter=0,units=[])])
        snap['_memory_catalog']=memory_pages.pin(self.store,self.book,[self.record(1,'レイ','後章')])
        with self.assertRaises(Conflict):memory_pages.read(self.store,'r',snap,'後章')
        with self.assertRaises(Conflict):access.check_snapshot(self.store,self.book,snap)

    def test_filter_before_reading_invalid_future_data(self):
        self.store.db.execute('INSERT INTO pipeline_memory VALUES(?,?,?,?,?)',('x',1,self.book,'bad-json','bad-json'))
        self.assertEqual(book_pipeline.memory(self.store,self.book,access=access.scope(self.store,self.book,[0])),[])
        self.request('understand')
        self.assertEqual(access.approved_summaries({'0':dict(scope_chapters=[0,1])},
                         access.scope(self.store,self.book,[1])),{})

    def test_short_story_not_made_earlier_by_display_order(self):
        meta=json.loads(self.store.db.execute('SELECT chapters FROM books WHERE id=?',(self.book,)).fetchone()[0])
        meta[0]['role']='extra'
        self.store.db.execute('UPDATE books SET chapters=? WHERE id=?',(dumps(meta),self.book))
        self.record(0,'レイ','別時間線')
        scope=access.scope(self.store,self.book,[1])
        self.assertFalse(access.allowed(scope,0))
        self.assertEqual(book_pipeline.memory(self.store,self.book,access=scope),[])
        self.assertEqual(access.scope(self.store,self.book,[1,0])['before'],0)

    def test_approved_spelling_does_not_publish_other_forms(self):
        self.store.save_term(self.book,dict(source='レイ',target='蕾',kind='人物',aliases=['後章身分'],
            name_forms=[dict(source='レイ様',target='蕾大人',kind='敬稱')],note='秘密不公開'))
        data=self.request()
        self.assertTrue(any(e['target']=='蕾' for e in data['evidence']))
        for future in ['後章身分','秘密不公開','蕾大人','銀の夜明け']:
            self.assertNotIn(future,dumps(data))

    def test_unknown_dispatch_and_working_draft_are_protected(self):
        drafts.save(self.store,self.u['id'],dict(version=0,data=dict(version=0,text='絕不外送的草稿')))
        result=self.request()
        self.assertFalse(result['proposable'])
        self.assertNotIn('絕不外送',dumps(result))
        dispatch_state.setup(self.store)
        anchor=self.units[2]['id']
        self.store.db.execute("INSERT INTO jobs(id,book,config,state,total,created) VALUES('j',?,'{}','interrupted',1,0)",(self.book,))
        self.store.db.execute("INSERT INTO requests VALUES('r','j',0,?,'{}',NULL)",(anchor,))
        self.store.db.execute("INSERT INTO request_dispatches VALUES('a','r','started',0,0)")
        data=self.request(unit=anchor)
        self.assertFalse(data['proposable'])
        self.assertIn('未確認',data['blocked'][0])

    def test_stable_anchor_and_real_human_protection(self):
        uid=self.u['id']
        self.store.edit(uid,'人工核對的正確句。',0)
        self.assertIn('人工鎖定',self.request()['blocked'][0])
        basis=review_state.projection(self.store,self.book)['_unit_basis'][uid]
        review_state.verify_unit(self.store,uid,dict(basis=basis))
        before=self.store.unit(uid)
        loc=None
        for stage in preview.STAGES:
            result=self.request(stage,profile=dict(backend='chat',base_url='http://127.0.0.1:8080/v1',model='b',
                                 input_budget_tokens=900,output_reserve_tokens=256,draft_policy='retranslate'))
            self.assertFalse(result['proposable'])
            self.assertIn('已人工定案',result['blocked'][0])
            self.assertEqual(result['where']['cursor'],loc or result['where']['cursor'])
            loc=result['where']['cursor']
        self.assertEqual(self.store.unit(uid),before)
        self.assertEqual(finalization.status(self.store,before)['state'],'finalized')

    def test_read_only_across_stages_and_no_model(self):
        before=list(self.store.db.iterdump())
        with patch.object(server,'translate_api',side_effect=AssertionError('model dispatch')), \
             patch('review_provider.api_call',side_effect=AssertionError('model dispatch')), \
             patch.object(server,'store',self.store):
            current=server.context_preview(self.book,dict(stage='translate',unit=self.u['id'],chapter=0))
            anchor=current['where']['cursor']
            for stage in preview.STAGES:
                row=self.request(stage,position=anchor)
                self.assertEqual(row['where']['cursor'],anchor)
                self.assertIsNone(row['budget']['actual_tokens'])
                self.assertEqual(row['budget']['dispatched'],0)
                if stage in ('audit','recheck'):self.assertFalse(row['proposable'])
        self.assertEqual(before,list(self.store.db.iterdump()))

    def test_read_permission_rechecked_and_navigation(self):
        r=self.request('understand')
        picked=r['lookups'][0]
        args=dict(position=r['where']['cursor'],plan_id=r['plan_id'],lookup=picked['id'])
        page=self.request('understand',**args)
        self.assertEqual(page['cp'],picked['cp'])
        self.assertTrue(page['source'])
        self.assertLessEqual(len(dumps(page).encode()),6144)
        with self.assertRaises(ValueError):self.request('understand',**dict(args,lookup='not-authorized'))
        with self.assertRaises(Conflict):self.request('translate',**args)
        next_=self.request('understand',position=r['where']['next_paragraph'])
        self.assertEqual(next_['where']['paragraph'],r['where']['paragraph']+1)
        self.store.edit(self.u['id'],'鎖定',0)
        with self.assertRaises(Conflict):self.request('understand',**args)

    def test_review_candidate_only_same_revision_and_audit_is_independent(self):
        from store import uid
        u=self.u
        original=self.store.revision(u,'舊的名字。','初譯',select=True)
        saved=self.store.unit(u['id'])
        snap={'draft_chapters':[{'chapter':0,'units':[dict(unit_id=u['id'],version=saved['version'],revision=original)]}],
              '_sources':{u['id']:{'source_sha256':u['source_sha256']}}}
        self.store.db.execute("INSERT INTO chapter_reviews VALUES('rv',?,NULL,?,'{}',NULL,1)",(self.book,dumps(snap)))
        candidate=self.store.revision(saved,'新的名字。','模型候選')
        self.store.db.execute("INSERT INTO review_findings VALUES(?,'rv',?,'{}','generated',0,?)",(uid(),u['id'],candidate))
        check={'decisions':[dict(id='unit:'+u['id'],verdict='approved')]}
        self.store.db.execute("INSERT INTO pipeline_chapters(run,chapter,review,audit) VALUES('p',0,'rv',?)",(dumps(check),))
        def current(stage):
            return next(e for e in self.request(stage)['targets'] if e.get('draft')=='舊的名字。')
        audit=current('audit')
        self.assertEqual(audit['candidate'],'新的名字。')
        self.assertNotIn('verdict',audit)
        self.assertEqual(current('recheck')['verdict'],'approved')
        self.assertNotIn('candidate',current('understand'))
        self.store.db.execute("UPDATE pipeline_chapters SET audit=?",(dumps({'decisions':[dict(id='unit:'+u['id'],verdict='rejected')]}),))
        self.assertNotIn('candidate',current('recheck'))
        # A pending or missing audit never implies approval. Only the saved
        # configuration of this specific run can explicitly skip that check.
        self.store.db.execute("UPDATE pipeline_chapters SET audit=NULL")
        self.assertNotIn('candidate',current('recheck'))
        self.store.db.execute("INSERT INTO book_pipelines VALUES('p',?,?,'paused',1,NULL)",
                              (self.book,dumps({'workflow':{'audit':True}})))
        self.store.db.execute("UPDATE pipeline_chapters SET audit=?",(dumps({'decisions':[]}),))
        self.assertNotIn('candidate',current('recheck'))
        self.store.db.execute("UPDATE book_pipelines SET config=?",(dumps({'workflow':{'audit':False}}),))
        self.store.db.execute("UPDATE pipeline_chapters SET audit=NULL")
        direct=current('recheck')
        self.assertEqual(direct['candidate'],'新的名字。')
        self.assertNotIn('verdict',direct)
        self.assertIn('未啟用審核',dumps(self.request('recheck')['notices']))
        self.store.revision(saved,'舊的名字。','新版',select=True)
        self.assertNotIn('candidate',current('audit'))

    def test_reveal_fence_filters_same_block_and_later_draft(self):
        b=sample('「あなたは誰？」実は私は王女です。','本名はレイ。')[0]
        b.target='晚到的王女真相。'
        b.target_offsets=tuple(range(len(b.target)))
        b.alignment='block'
        b.revision='fake'
        spans=boundaries.index([b])
        first=next(boundaries.windows(spans,9999))
        self.assertNotIn('王女',''.join(spans[i].text for i in first))
        self.assertEqual(preview.entry(spans[0],'audit').get('draft'),None)
        self.assertFalse(list(preview._neighbours(spans,first,'understand')))

    def test_approved_summary_filtered_before_loading(self):
        import understanding
        data=dict(overview='全文',chapters=[dict(chapter=0,summary='上一章的摘要')],relationships=[],uncertainties=[])
        self.store.db.execute("INSERT INTO understandings(id,book,chapters,data,source_hashes) VALUES('a',?,'[0]',?,'{}')",(self.book,dumps(data)))
        self.store.db.execute("INSERT INTO understanding_context VALUES(?,0,'a')",(self.book,))
        import chapter_labels
        evidence = self.request(chapter=1,unit=self.other['id'])['evidence']
        self.assertEqual([e['location'] for e in evidence if e['target']=='上一章的摘要'],
                         [chapter_labels.for_book(self.store,self.book)[0]])
        self.store.db.execute("UPDATE understandings SET chapters='[0,1]',data='invalid-json'")
        self.assertFalse(understanding.approved_context(self.store,self.book,access=access.scope(self.store,self.book,[1])))
        self.assertNotIn('上一章的摘要',dumps(self.request(chapter=1,unit=self.other['id'])))

    def test_cursor_switch_and_stale_anchor(self):
        cp=self.u['source_text'].index('。')+1
        data=self.request(stage='repair',source_cp=cp,version=0)
        self.assertEqual(data['where']['cursor']['cp'],cp)
        self.assertEqual(data['where']['location']['ref']['cp'][0],cp)
        self.assertEqual(self.request(stage='translate',position=data['where']['cursor'])['where']['cursor'],data['where']['cursor'])
        with self.assertRaises(ValueError):self.request(source_cp=999999999)
        self.store.edit(self.u['id'],'新的人工稿。',0)
        with self.assertRaises(Conflict):self.request(version=0)

    def test_previous_window_starts_at_its_first_owned_sentence(self):
        a=self.request()
        b=self.request(position=a['where']['following'])
        c=self.request(position=b['where']['previous'])
        self.assertEqual(c['targets'],a['targets'])
        self.assertEqual(c['where']['cursor'],{'id':a['targets'][0]['id'],'cp':a['targets'][0]['cp'][0]})

    def test_foreign_anchors_keys_and_model_urls(self):
        with self.assertRaises(Conflict):self.request(unit=self.other['id'])
        with self.assertRaises(ValueError):self.request(profile=dict(api_key='secret'))
        with self.assertRaises(ValueError):self.request(chapter=True)
        with self.assertRaises(ValueError):self.request(stage='execute')
        result=self.request(profile=dict(backend='chat',base_url='https://host.invalid/private?token=never'))
        self.assertNotIn('never',dumps(result))
        self.assertEqual(result['destination'],'遠端端點 host.invalid')
        only=self.request(profile=dict(backend='codex',local_only=True))
        self.assertFalse(only['proposable'])
        self.assertEqual(self.request(profile=dict(backend='convert'))['destination'],'本機文字轉換')

    def test_stage_budgets_decisions_and_reuse(self):
        profile=dict(backend='chat',model='sakura',output_mode='sakura',base_url='http://localhost:8000/v1')
        first=self.request(profile=profile)
        self.assertEqual(first['budget']['model_context'],4096)
        self.assertEqual(first['budget']['output_reserve'],2048)
        self.assertTrue(first['proposable'])
        tiny=self.request(profile=dict(backend='codex',input_budget_tokens=100))
        self.assertFalse(tiny['proposable'])
        self.assertTrue(tiny['blocked'])
        self.store.revision(self.u,'已有初稿。','初譯',select=True)
        self.assertTrue(any('沿用' in r for r in self.request()['blocked']))
        self.assertTrue(self.request(profile=dict(draft_policy='retranslate'))['proposable'])
        later=self.request('audit')
        self.assertTrue(any(r.get('draft')=='已有初稿。' for r in later['targets']))
        self.assertFalse(later['proposable'])


if __name__=='__main__':
    unittest.main()
