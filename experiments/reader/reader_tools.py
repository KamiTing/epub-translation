"""R05 僅供隔離試讀。本機固定回覆及本次逐處授權，沒有服務或系列詞庫。"""
from hashlib import sha256

import reader_impact as impact
import reader_proposals as proposals
from reader_history import HistoryConflict, _json
from reader_lookup import lookup
from reader_term_identity import identities
from reader_workflow import Workflow, _check_command


# 選文與實際對應的原段都要相符。跨段回覆保留讀者的段落邊界。
_LAMP = '老人はランタンを掲げた。'
_LAMP_LINE = '老人舉起提燈。'
_FOG = '霧の向こうにも、灯が一つともった。'
_REPLIES = {
    ('老人', _LAMP): '老者',
    ('提燈', _LAMP): '手提燈',
    (_LAMP_LINE, _LAMP): '老人把提燈高高舉起。',
    ('霧的另一頭，也亮起了一盞燈。', _FOG): '濃霧彼端，也有一盞燈亮了。',
    ('風停了。', '風がやんだ。'): '風歇了。',
    ('抵達港口時，天色已經暗了。', '港に着いたとき、もう日は暮れていた。'): '到港時，天已經黑了。',
}
for _break in ('', '\n'):
    _REPLIES[_LAMP_LINE + _break + '霧的另一頭，也亮起了一盞燈。', _LAMP + '\n' + _FOG] = (
        '老人把提燈高高舉起。' + _break + '濃霧彼端，也有一盞燈亮了。')
    _REPLIES['「等雨停了，' + _break + '就把藍色的門打開吧。」', '「雨がやんだら、\n青い扉を開けてね」'] = (
        '「雨一停，' + _break + '就打開那扇藍門吧。」')


class TrialTools(Workflow):
    def _selection(self, expected, start, end):
        doc = self._current(expected)
        self._clear()
        a, b = sorted(map(doc.to_codepoint, (start, end)))
        if a == b:
            raise ValueError('請先選取譯文。')
        manual = impact.protected_ranges(doc, self.h._impact(doc))
        return doc, manual, doc.text[a:b]

    def _model_view(self, expected, start, end):
        with self.h._transaction():
            doc, manual, old = self._selection(expected, start, end)
            source = lookup(doc, start, end)['text']
            reason, context, ranges = '', '', []
            try:
                scope = proposals._Scope(doc, manual)
                item = scope.capture(start, end)
                if item['guard']:
                    reason = f"這裡受{item['guard']}保護，無法重譯。"
                elif (old, source) not in _REPLIES:
                    reason = '這段沒有固定回覆。請試選《霧港來信》第一章的「老人舉起提燈。」或「風停了。」'
                elif source == _LAMP and old != _LAMP_LINE:
                    # 單詞建議依賴同一原段的譯句。讀者若先在「提燈」前補了
                    # 「手」，即使原詞仍在，也不能再套成「手手提燈」。
                    refs = doc.sources_for(start, end)
                    spans = doc.targets_for(refs[0].block)
                    if len(spans) != 1 or scope.capture(*spans[0])['old'] != _LAMP_LINE:
                        raise ValueError('原句已變更，這處稱呼沒有相符的固定回覆。')
                    context, ranges = _LAMP_LINE, spans
            except ValueError as error:
                reason = str(error)
            view = dict(start=min(start, end), end=max(start, end), old=old, source=source,
                        context=context, service='本機試讀・固定回覆，不連線、不外送',
                        available=not reason, reason=reason)
            return view, ranges

    def model_preview(self, expected, start, end):
        return self._model_view(expected, start, end)[0]

    def model_request(self, expected, start, end, ident):
        view, context = self._model_view(expected, start, end)
        if not view['available']:
            raise ValueError(view['reason'])
        # request_model 在寫入交易重核版次、暫存和保護。重開後仍可取回當時的固定回覆。
        return self.request_model(expected, [(view['start'], view['end'])], context=context,
                                  ident=_check_command(ident),
                                  fixed_reply=[_REPLIES[view['old'], view['source']]])

    def _term_view(self, expected, start, end, scope):
        if scope not in ('here', 'chapter'):
            raise ValueError('試讀版只支援「只改這裡」或「本章」，尚未支援全卷或系列。')
        doc, manual, old = self._selection(expected, start, end)
        pair = min(start, end), max(start, end)
        only = pair if scope == 'here' else None
        people = identities(self.db, doc, old)
        person = people.get(pair)
        rows = []
        for hit in proposals.term_hits(doc, old, manual=manual, only=only):
            position = hit['start'], hit['end']
            known = people.get(position)
            if known and position != pair:
                hit['context'] += f'　（{known[2]}）'
                # 人物編號只在同一份核對紀錄內有效。不同來源不得以同名推定同人。
                if person and known[0] == person[0] and known[1] != person[1]:
                    hit['reason'] = hit['reason'] or '對應其他人物'
            rows.append(dict(hit, selected=not hit['reason'] and position == pair))
        return doc, manual, people, dict(old=old, scope=scope, rows=rows,
                                         person=person[2] if person else None)

    def term_preview(self, expected, start, end, scope):
        with self.h._transaction():
            return self._term_view(expected, start, end, scope)[-1]

    def term_offer(self, expected, start, end, scope, replacement, selected, ident):
        if (not isinstance(selected, list) or not selected or
                any(type(x) is not int for x in selected) or len(set(selected)) != len(selected)):
            raise ValueError('請逐處勾選要改的稱呼。')
        selected = set(selected)
        with self.h._transaction(True):
            doc, manual, people, view = self._term_view(expected, start, end, scope)
            replacement = proposals._term(replacement)
            if replacement == view['old']:
                raise ValueError('新舊稱呼相同')
            # 直接保留本次列出的例外與身分提示，不能以第二次字面搜尋覆蓋逐處判定。
            targets, skipped, chosen = [], [], {}
            for row in view['rows']:
                hit = row.copy()
                del hit['selected']
                a, b = hit['start'], hit['end']
                if hit['reason'] or a not in selected:
                    skipped.append(dict(hit, reason=hit['reason'] or '人工例外'))
                    continue
                if (a, b) in people:
                    review, entity, _ = people[a, b]
                    if chosen.setdefault(review, entity) != entity:
                        raise ValueError('勾選的稱呼對應不同人物，請分開修改。')
                targets.append(dict(start=a, end=b, old=view['old'], replacement=replacement))
            if len(targets) != len(selected):
                raise ValueError('勾選位置不在本次範圍內或受保護，請重新預覽。')
            # 每一筆授權只給這份候選，不能被下一次同字改名覆蓋，亦不會重建已撤銷的授權。
            key = 'trial:' + sha256(_check_command(ident).encode()).hexdigest()
            rule = dict(version=expected, chapter=doc.chapter, scope=scope, old=view['old'],
                        replacement=replacement, selected=sorted(selected))
            request = proposals.make(doc, 'terms', targets, authority=rule, manual=manual,
                                     exceptions=skipped)
            self.db.execute('INSERT OR IGNORE INTO authorities VALUES(?,?,?)', (doc.book, key, _json(rule)))
            if self._authority(key) != rule:
                raise HistoryConflict('本次稱呼授權已變更，請重新預覽。')
            return self._save(ident, request, scope=key)
