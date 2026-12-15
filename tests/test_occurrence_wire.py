"""K10b-7. Only synthetic markup and intercepted Sakura requests."""
import unittest
from unittest.mock import patch

import knowledge_route
import name_alignment
import paragraph_drafts
import providers
import understanding
from input_integrity import InputBlocked
from test_inline_groups import paragraph, request, body, response, config

LINE='ミオが別のミオを呼んだ。'


def choices(unit,*names):
    text=understanding.plain(unit)
    import re
    return [dict(source='ミオ',target=name,unit_id=unit['id'],context=text,
                 start_cp=m.start(),end_cp=m.end())
            for name,m in zip(names,re.finditer('ミオ',text)) if name]


def render(unit,rows,*,truncate=False,reply=None):
    prompts=[]
    def local(base,route,payload,*args,**kwargs):
        prompt=payload['prompt']
        prompts.append(prompt)
        source=body(prompt)
        value=reply(source) if reply else source
        return response(value,route,truncate and len(prompts)==1)
    with patch('providers.api_call',side_effect=local):
        providers.translate_api(dict(config(),_format_unit=unit),
            request(unit,terms=[],person_context=dict(confirmed_occurrences=rows)))
    return prompts


class Occurrences(unittest.TestCase):
    def test_position_survives_actual_request(self):
        unit=paragraph(LINE)
        prompts=[]
        for names in [(),('美緒',),(None,'美緒'),('美緒','澪'),('澪','美緒')]:
            prompt,=render(unit,choices(unit,*names))
            self.assertEqual(body(prompt),LINE)
            self.assertNotIn('start_cp',prompt)
            for i,name in enumerate(names,1):
                if name:self.assertIn(f'第1行第{i}個「ミオ」→「{name}」',prompt)
            prompts.append(prompt)
        self.assertEqual(len(set(prompts)),5)
        bad=choices(unit,'美緒')
        bad[0]['start_cp']+=1
        with self.assertRaises(InputBlocked):render(unit,bad)

    def test_preview_disambiguates_two_mentions_of_same_name(self):
        import context_preview,context_positions,context_boundaries
        unit=paragraph(LINE)
        spans=context_boundaries.index(context_positions.project([unit],'b','ch'),limit=500)
        with patch('person_search.current_choices',return_value=choices(unit,'美緒','美緒')):
            rows=context_preview.evidence(None,'b',{'before':0},{unit['id']:unit},spans,[],[],'translate')
        self.assertEqual(len(rows),2)
        self.assertIn('第 1 個',rows[0]['location'])
        self.assertIn('第 2 個',rows[1]['location'])
        with self.assertRaises(InputBlocked):
            render(unit,choices(unit,'美緒')+choices(unit,'澪'))

    def test_identical_lines_and_partial_block(self):
        p1,p2=paragraph('ミオ。'),paragraph('ミオ。',2)
        unit=dict(p1,parts=[p1,p2],boundaries=['[[abcdeabc:1]]'])
        group=paragraph_drafts.project(unit,[p1['id'],p2['id']])
        rows=choices(group,None,'澪')
        full=''.join(render(group,rows))
        self.assertEqual(full.count('→「澪」'),1)
        if body(full).count('ミオ')==2:self.assertIn('第2行第1個',full)
        sub=paragraph_drafts.project(group,[p2['id']])
        local=knowledge_route.paragraph_choices(group,[p2['id']],rows)
        prompt,=render(sub,local)
        self.assertIn('第1行第1個「ミオ」→「澪」',prompt)
        self.assertFalse(knowledge_route.paragraph_choices(group,[p1['id']],rows))

    def test_replan_rebases_identical_children(self):
        unit=paragraph('ミオだ。ミオだ。')
        prompts=render(unit,choices(unit,'美緒','澪'),truncate=True)
        self.assertEqual(len(prompts),3)
        self.assertIn('第1個「ミオ」→「美緒」',prompts[1])
        self.assertNotIn('澪',prompts[1])
        self.assertIn('第1個「ミオ」→「澪」',prompts[2])
        self.assertNotIn('美緒',prompts[2])

    def test_ruby_and_repair_offsets(self):
        unit=paragraph('🌙<ruby>ミオ<rt>みお</rt></ruby>が別のミオを呼んだ。')
        prompts=render(unit,choices(unit,'美緒','澪'))
        self.assertIn('第2個「ミオ」→「澪」',prompts[0])
        self.assertNotIn('みお',prompts[0])
        unit=paragraph('ミオが<em>別のミオ</em>を呼んだ。')
        prompts=render(unit,choices(unit,'美緒','澪'),
                       reply=lambda s:'美緒叫了另一個澪。' if s==LINE else s)
        self.assertGreater(len(prompts),1)
        self.assertIn('第2行第1個「ミオ」→「澪」',prompts[-1])

    def test_presave_gate_handles_unassigned_twin(self):
        from types import SimpleNamespace
        from unittest.mock import Mock
        import name_consistency
        unit=dict(paragraph(LINE),book='b')
        # No competing glossary rule, only one of two mentions is pinned.
        store=SimpleNamespace(terms=Mock(return_value=[]))
        rows=choices(unit,None,'澪')
        for text in ('澪叫了另一個人。','美緒叫了澪。'):
            conflicts=name_consistency.check(store,unit,text,access={},rules=[],
                                              choices=rows,approvals=lambda:{})
            self.assertEqual(len(conflicts),1)
            self.assertEqual(conflicts[0]['kind'],'name_alignment')
            self.assertEqual(conflicts[0]['mentions'][0]['start_cp'],LINE.rindex('ミオ'))

    def test_presave_review_does_not_infer_identity_from_order(self):
        unit=paragraph(LINE)
        rows=choices(unit,'美緒','澪')
        projection=dict(name_forms=[],mentions=[],confirmed_occurrences=rows)
        for target in ('美緒叫了另一個澪。','澪叫了另一個美緒。','美緒叫了另一個人。','澪被美緒叫住。','澪叫了澪。'):
            result=name_alignment.inspect(projection,unit['id'],target,LINE)
            issues=name_alignment.findings(result)
            self.assertEqual([i['source'] for i in issues],['ミオ'])
            required=name_alignment.requirement(issues,LINE,target)
            self.assertEqual(len(required['mentions']),2)
        # A check can explicitly attest to a valid reordered translation.
        text='澪被美緒叫住。'
        required=name_alignment.requirement(name_alignment.findings(
            name_alignment.inspect(projection,unit['id'],text,LINE)),LINE,text)
        check=dict(mentions=[dict(mention_id=m['id'],kind='translated',quote=t,
              start_cp=text.index(t),end_cp=text.index(t)+len(t),reason='對照原句中施事與受事')
              for m,t in zip(required['mentions'],('美緒','澪'))],extras=[])
        name_alignment.validate_review(required,text,check,'approved')
        check['mentions'][0]['kind']='pronominal'
        with self.assertRaises(ValueError):name_alignment.validate_review(required,text,check,'approved')
        check['mentions'][0].update(start_cp=0,end_cp=1,quote='澪',kind='translated')
        with self.assertRaises(ValueError):name_alignment.validate_review(required,text,check,'approved')
