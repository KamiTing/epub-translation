"""Ephemeral inputs shared within one read snapshot. Never grant write authority."""
import json

import finalization
import person_search


class BookInputs:
    def __init__(self, store, book):
        self.store, self.book = store, book
        self.terms = store.terms(book)
        latest, self.last_reopen = {}, {}
        for row in finalization.ordered_decisions(store,book):
            latest[row['issue']] = row
            # Machine receipts consider every later reopen, even when a user
            # subsequently settled that issue. Human approval uses latest only.
            if row['action']=='reopen':
                self.last_reopen[json.loads(row['item']).get('unit_id')] = row['created']
        self.decisions = finalization.DecisionIndex(latest)
        self.by_unit = {}
        for row in self.decisions.latest.values():
            key = json.loads(row['item']).get('unit_id')
            if key:
                self.by_unit.setdefault(key,[]).append(row)

    def chapter(self, chapter):
        # Do not retain all book text while planning a large series.
        return ChapterInputs(self, chapter)


class ChapterInputs:
    def __init__(self, inputs, chapter):
        self.book = inputs
        store, bid = inputs.store, inputs.book
        self.units, self.texts, self.statuses = {}, {}, {}
        self.drafts = set()
        for row in store.db.execute("""SELECT u.*,r.text AS selected_text,w.unit AS unsaved
                FROM units u LEFT JOIN revisions r ON r.id=u.selected AND r.unit=u.id
                LEFT JOIN workspace_drafts w ON w.unit=u.id
                WHERE u.book=? AND u.chapter=? AND u.id NOT IN (SELECT member FROM unit_groups)
                ORDER BY u.ordinal""",(bid,chapter)):
            unit = dict(row)
            key = unit['id']
            self.texts[key] = unit.pop('selected_text')
            if unit.pop('unsaved'):
                self.drafts.add(key)
            unit.update(json.loads(unit.pop('data')))
            self.units[key] = unit
        self.choices = person_search.chapter_choices(store,bid,chapter,self.units)

    def stamp_inputs(self,key):
        return self.book.terms,self.choices.get(key,[]),self.texts[key]

    def status(self,key):
        if key not in self.statuses:
            self.statuses[key] = finalization.status(self.book.store,self.units[key],
                decisions=self.book.decisions, inputs=self.stamp_inputs(key))
        return self.statuses[key]

    def verified(self):
        result = {}
        for key,u in self.units.items():
            if u['selected'] and key not in self.drafts:
                state=self.status(key)
                if state['state']=='finalized':
                    result[key]=finalization.verified_basis(u,state['decision'])
        return result
