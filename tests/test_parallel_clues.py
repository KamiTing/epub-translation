"""Body-based suggestions do not establish evidence, identity or permissions."""
from types import SimpleNamespace
from test_parallel_memory import Cases, align, matcher, Conflict
import parallel_clues as clues


class EditionSuggestions(Cases):
    def test_displaced_paragraphs_and_accidental_shared_phrase(self):
        labels=['琥珀水晶','祭壇奉納','星空時計','緑色結晶','金魚水槽','赤色警報']
        shared=[(matcher.clean(s),False) for s in labels]
        left=[('景色',False)]*90+shared+[('山川',False)]*12
        right=shared+[('庭園',False)]*4
        self.assertEqual(clues.landmarks(left,right),[(90+i,i) for i in range(6)])
        self.assertFalse(clues.landmarks(left,[shared[2]]+[('海洋',False)]*8))
        def values(lines,prefix):
            return [SimpleNamespace(block=prefix+str(i),text=text) for i,(text,_) in enumerate(lines)]
        a,b=values(left,'a'),values(right,'b')
        rows=matcher.suggest(a,b,'ja-zh')
        self.assertTrue(all(x['state']=='pending' for x in rows))
        for side,raw in [('left',a),('right',b)]:
            self.assertEqual([k for r in rows for k in r[side]],[r.block for r in raw])
        self.assertTrue(all(any(r['left']==['a'+str(i+90)] and r['right']==['b'+str(i)] for r in rows) for i in range(6)))

    def test_explicit_body_comparison_does_not_write_or_survive_revocation(self):
        shared=['琥珀水晶','祭壇奉納','星空時計','緑色結晶','金魚水槽','赤色警報']
        a=self.make('第一卷 序章\n'+'\n'.join(x+'在這裡。' for x in shared))
        b=self.make('第一巻 序章\n'+'\n'.join(x+'がある。' for x in shared),'ja','original')
        self.pair(a,b)
        params=dict(pair=self.params['pair'],compare_text=True)
        preview=align.preview(self.s,self.sid,params)
        self.assertEqual(len(preview['proposals'][0]['options']),1)
        self.assertEqual(preview['saved'],[])
        self.save('enabled',dict(source=a['source'],revision=a['revision'],enabled=False))
        self.assertRaises(Conflict,align.preview,self.s,self.sid,params)
