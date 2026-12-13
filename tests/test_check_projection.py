"""P3c. Recoverable audit texts over all public transports."""
import copy
import json
import unittest
import test_independent_checks as fixture
import chapter_review
import check_projection
import check_targets
import review_context
import review_transport
from store import dumps


class Projection(unittest.TestCase):
    def setUp(self):
        c=self.c=fixture.Projection()
        c.setUp()
        self.addCleanup(c.doCleanups)

    def test_repeated_literals_remain_separate_obligations(self):
        snap=copy.deepcopy(self.c.audit)
        rows=chapter_review.units(snap)
        source='魔法使いの帽子。'*200
        sentence='魔術師的帽子。'*200
        a,b=self.c.keys[0],self.c.keys[2]
        for k in (a,b):
            rows[k].update(editable_translation=sentence,proposed_translation=sentence,source_text=source)
            snap['_sources'][k]['text']=source
        snap['terms']=[dict(source='帽子',note=sentence),dict(source='手套',note=sentence)]
        snap['proofs']['example']=dict(support=[dict(unit_id=a,quote=source)],
                                       counter=[dict(unit_id=b,quote=source)])
        before=copy.deepcopy(snap)
        projected=chapter_review.public(snap)
        visible=check_projection.expand(projected)
        for k in (a,b):
            unit=chapter_review.units(visible)[k]
            self.assertTrue(unit['same_text'])
            self.assertEqual(check_projection.current(unit),sentence)
            self.assertEqual(unit['source_text'],source)
        self.assertEqual(visible['terms'],snap['terms'])
        self.assertEqual(visible['proofs']['example'],snap['proofs']['example'])
        self.assertEqual(snap,before)
        legacy=dict(snap)
        legacy.pop('_text_projection')
        self.assertLess(len(dumps(projected)),len(dumps(chapter_review.public(legacy))))
        scoped=chapter_review.public(self.c.scoped(snap,'unit:'+b))
        self.assertEqual(chapter_review.units(scoped)[b]['source_text'],source)
        s=self.c.store
        hashes=set()
        for mode in ['json','markdown']:
            packet=review_transport.prepare(snap,dict(input_presentation=mode))
            old=review_transport.prepare(legacy,dict(input_presentation=mode))
            self.assertLess(sum(len(p['text']) for p in packet['_render']['pages']),
                            sum(len(p['text']) for p in old['_render']['pages']))
            hashes.add(packet['_render']['semantic_hash'])
            rid='test-repeated-'+mode
            s.db.execute("INSERT INTO requests VALUES(?,?,0,NULL,'{}',NULL)",(rid,rid))
            count=len(packet['_render']['pages'])
            self.assertGreater(count,1)
            # A reference alone never proves the source was read.
            review_transport.page(s,rid,packet,count-1)
            self.assertFalse(review_transport.complete(s,rid,packet))
            self.assertNotIn(b,review_transport.exposed(s,rid,packet))
            for n in range(count):
                review_transport.page(s,rid,packet,n)
            for k in (a,b):
                self.assertEqual(review_transport.exposed(s,rid,packet)[k],[source])
            self.assertTrue(review_transport.complete(s,rid,packet))
        self.assertEqual(len(hashes),1)

    def test_exact_changes_unicode_and_ambiguous_alignment_fallback(self):
        before='🌌在南門等我。南門還沒開。'
        after='🌌在北城門等我。東門還沒開。'
        edits=[(2,4,'北城門'),(7,9,'東門')]
        changes=check_targets.changes(before,after,edits,'audit')
        def view(changes):
            return dict(proposed_translation=after,**check_projection.comparison(before,after,changes))
        issued=view(changes)
        self.assertEqual(check_projection.current(issued),before)
        self.assertNotIn('editable_translation',issued)
        self.assertNotIn('after',issued['changes'][0])
        changes[0]['current_cp']=[7,9]
        self.assertEqual(view(changes)['editable_translation'],before)
        self.assertEqual(view(check_targets.changes(before,after,None,'audit'))['editable_translation'],before)
