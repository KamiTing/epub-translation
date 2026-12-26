"""R04 隔離工作區。負責讀取範圍、回執和採用，從不連線或派送模型。"""
import json
import time
from uuid import uuid4

from reader_history import HistoryConflict, _apply, _json, _request
import reader_impact as impact
import reader_proposals as proposals
from reader_revisions import edit_document


def _check_command(value):
    if not isinstance(value, str) or not value.strip() or len(value) > 128:
        raise ValueError('缺少操作識別。')
    return value


def _mapped_position(doc, edits, before):
    """依實際改字範圍移動選取。避免批次倒序寫入把讀者帶到第一個命中。"""
    view = before.copy()
    ranges = iter(edits)

    def advance(change):
        # 寫入時會略過相同的前後綴，甚至僅剩插入。用原選區分辨正好
        # 貼著接縫的鄰句，不能把相鄰的反白或續讀位置拉進替換範圍。
        edit = next(ranges)
        left, right = change.start, change.end
        if left == right:
            left, right = edit['start'], edit['end']

        def move(point, side):
            if point <= left:
                side = 'left'
            elif point >= right:
                side = 'right'
            return change.map_offset(point, side)

        a, b = view['anchor'], view['active']
        if a >= 0:
            view.update(anchor=move(a, 'left' if a < b else 'right'),
                        active=move(b, 'left' if b < a else 'right'))
        view['reading'] = move(view['reading'], 'left')
    _apply(doc, edits, doc.version + 1, changes=advance)
    return view


def _active(plan, doc):
    """以可追溯的受驗範圍續接。無證據不列入已通過，人工範圍不排入自動回寫。"""
    result = {}
    for stage in ('understanding', 'audit', 'recheck', 'machine', 'human'):
        items = [x for x in plan['checks'] if x['stage'] == stage]
        result[stage] = dict(reuse=[x['id'] for x in items if x['status'] == 'reuse'],
                             pending=[x['id'] for x in items if x['status'] == 'pending'])
    # 缺口必須先釐清，不能因周圍仍有譯文而自動重翻整個區塊。
    missing = {r['block'] for gap in plan['gaps'] if gap['status'] == 'missing' for r in gap['sources']}
    result['initial'] = dict(
        retain=[x['block'] for x in plan['initial'] if x['status'] in ('retain','merged','omitted')],
        missing=[o.source.block for o in doc.originals if o.status == 'missing' and o.protection in ('','缺稿')
                 and o.source.block not in missing],
        pending=[x['block'] for x in plan['initial'] if x['status'] in ('pending','missing')])
    return result


class Workflow:
    """候選與判定由核心持有。前端選擇識別碼，不回傳可改寫的權限或編輯清單。"""
    def __init__(self, journal, book, chapter):
        self.h = journal
        self.db = journal._db
        self.key = book, chapter

    def _current(self, expected=None):
        live = self.h._live(*self.key, expected)
        return self.h._load(*self.key, live['version'])

    def _clear(self):
        if self.h.recover(*self.key):
            raise HistoryConflict('現稿有未提交的輸入，請先完成儲存。')

    def _live_evidence(self, doc):
        """用同一個讀取交易核對實際引用過的他章譯文。復原後可直接沿用原回執。"""
        state = self.h._impact(doc)
        checks = [c for c in state['checks'] if c['status'] == 'reuse' and c.get('externalUnits')]
        if not checks:
            return state
        wanted = {unit for check in checks for unit in check['externalUnits']}
        by_chapter, found, uncertain, changed = {}, set(), set(), set()
        for unit, chapter in self.db.execute("""SELECT unit,chapter FROM unit_chapters
                WHERE book=? AND chapter<>? AND unit IN (SELECT value FROM json_each(?))""",
                (*self.key, _json(sorted(wanted)))):
            if unit in found:
                uncertain.add(unit)
            found.add(unit)
            by_chapter.setdefault(chapter, set()).add(unit)
        uncertain.update(wanted - found)
        for chapter, units in by_chapter.items():
            key = doc.book, chapter
            if self.h.recover(*key):
                uncertain.update(units)
                continue
            version = self.h._live(*key)['version']
            if version:
                changed.update(units & impact.changed_units(self.h._load(*key, 0), self.h._load(*key, version)))
        for check in checks:
            dependencies = set(check['externalUnits'])
            if dependencies & uncertain:
                check.update(status='pending', reason='無法核實引用的其他章譯文')
            elif dependencies & changed:
                check.update(status='pending', reason='引用的其他章譯文或對照已變更')
        return state

    def resume(self, expected=None):
        with self.h._transaction():
            doc = self._current(expected)
            self._clear()
            plan = impact.plan(doc, self._live_evidence(doc))
            plan['stages'] = _active(plan, doc)
            sources = {o.source.block: o.text for o in doc.originals}
            for gap in plan['gaps']:
                gap['sourceText'] = '\n'.join(sources[s['block']][s['start']:s['end']]
                                              for s in gap['sources'])
            return plan

    def stage_input(self, expected, check):
        """回傳這一項實際讀過的正文和依賴，沒有發送動作或章外內容。"""
        with self.h._transaction():
            doc = self._current(expected)
            self._clear()
            state = self._live_evidence(doc)
            entry = next((x for x in state['checks'] if x['id'] == check), None)
            if entry is None:
                raise ValueError('找不到這筆判定。')
            def text(start, end):
                return doc.text[doc.to_codepoint(start):doc.to_codepoint(end)]
            sources = {o.source.block: o for o in doc.originals}
            refs = entry['sources']
            return dict(version=doc.version, stage=entry['stage'], status=entry['status'],
                        receipt=entry['receipt'], source=[sources[s['block']].text[s['start']:s['end']]
                                                         for s in refs],
                        text='' if entry['sourceOnly'] else text(entry['start'], entry['end']),
                        context=[text(*pair) for pair in entry['dependencies']],
                        protected=impact.protected_ranges(doc, state), dispatches=0)

    def set_authority(self, scope, value):
        """由詞條核准端更新。讀者端不能自行宣告規則仍有效。None 代表撤銷。"""
        _check_command(scope)
        with self.h._transaction(True):
            self._current()
            self.db.execute('INSERT OR REPLACE INTO authorities VALUES(?,?,?)',
                            (self.key[0], scope, _json(value)))

    def _authority(self, scope):
        if scope is None:
            return None
        row = self.db.execute('SELECT value FROM authorities WHERE book=? AND scope=?',
                              (self.key[0], scope)).fetchone()
        return json.loads(row[0]) if row else None

    def _shared_rule(self, scope):
        # 試讀授權只能重核原候選，不得轉為其他批次或模型工作的共用詞條。
        if scope is not None and _check_command(scope).startswith('trial:'):
            raise HistoryConflict('這筆授權只適用於原先勾選的稱呼修改。')
        return self._authority(scope)

    def _offer(self, ident):
        result = self.db.execute('SELECT * FROM offers WHERE id=? AND book=? AND chapter=?',
                                 (_check_command(ident), *self.key)).fetchone()
        if result is None:
            raise HistoryConflict('本章沒有這筆候選。')
        return result

    def _save(self, ident, request, *, scope=None, fixed_reply=None):
        ident = _check_command(ident)
        record = dict(scope=scope, proposal=request)
        if fixed_reply is not None:
            record['fixed'] = fixed_reply
        body = _json(record)
        existing = self.db.execute('SELECT request FROM offers WHERE id=?', (ident,)).fetchone()
        if existing:
            if existing[0] != body:
                raise HistoryConflict('這個編號已經用於其他候選。')
        else:
            self.db.execute('INSERT INTO offers(id,book,chapter,actor,request,created) VALUES(?,?,?,?,?,?)',
                            (ident, *self.key, request['actor'], body, time.time()))
        return ident

    def revision(self, expected, edit, ident):
        """在已定案內容上嘗試輸入，先存獨立修訂稿，現稿及所有原判定都不變。"""
        with self.h._transaction(True):
            doc = self._current(expected)
            self._clear()
            edit_document(doc, edit, expected+1, revision=True)
            target = {k: edit[k] for k in ('start', 'end', 'old', 'replacement')}
            target['start'], target['end'] = sorted((target['start'],target['end']))
            return self._save(ident, dict(actor='revision', book=doc.book, chapter=doc.chapter,
                                          version=expected, targets=[target]))

    def workspace(self, expected, revision, ident):
        with self.h._transaction(True):
            doc = self._current(expected)
            self._clear()
            return self._save(ident, proposals.workspace(doc, revision,
                manual=impact.protected_ranges(doc, self.h._impact(doc))))

    def request_model(self, expected, ranges, *, context=(), scope=None, ident=None, fixed_reply=None):
        """保存已請求或固定回覆的依據，不會呼叫服務。寫入僅限 ranges。"""
        with self.h._transaction(True):
            doc = self._current(expected)
            self._clear()
            auth = self._shared_rule(scope)
            if scope is not None and (not isinstance(auth, dict) or not auth
                    or auth.get('chapter', doc.chapter) != doc.chapter or 'version' not in auth):
                raise HistoryConflict('詞條授權不存在或已撤回。')
            targets = [dict(start=a, end=b) for a,b in ranges]
            request = proposals.make(doc, 'model', targets, context=context, authority=auth,
                                     manual=impact.protected_ranges(doc, self.h._impact(doc)))
            if any(item['guard'] for item in request['targets']):
                raise HistoryConflict('選文受人工稿或書內物件保護，未建立模型工作。')
            if fixed_reply is not None and (
                    not isinstance(fixed_reply, list) or len(fixed_reply) != len(targets)
                    or not all(isinstance(t, str) for t in fixed_reply)):
                raise ValueError('固定回覆與選文範圍不符。')
            return self._save(ident or uuid4().hex, request, scope=scope, fixed_reply=fixed_reply)

    def receive_model(self, ident, replacements=None):
        """允許晚到，保留原請求與結果。只查回同一筆，不能藉重送變更結果。"""
        with self.h._transaction(True):
            row = self._offer(ident)
            if row['actor'] != 'model':
                raise ValueError('模型回覆不屬於這項工作。')
            if row['dismissed']:
                return self._inspect(row, self._current())
            fixed = json.loads(row['request']).get('fixed')
            if fixed is not None:
                if replacements is not None and replacements != fixed:
                    raise HistoryConflict('試讀回覆與原請求不符。')
                replacements = fixed
            if not isinstance(replacements, list) or not all(isinstance(t, str) for t in replacements):
                raise ValueError('模型回覆不屬於這項工作。')
            reply = _json(replacements)
            if row['response'] is not None and reply != row['response']:
                raise HistoryConflict('同一工作已有不同回覆，原紀錄仍保留。')
            self.db.execute('UPDATE offers SET response=? WHERE id=? AND response IS NULL', (reply,ident))
            return self._inspect(self._offer(ident), self._current())

    def terms(self, expected, scope, allowed, *, exceptions=(), ident=None):
        """舊稱、新稱及版次取自核准規則。僅可改本章預覽列出的出現位置。"""
        with self.h._transaction(True):
            doc = self._current(expected)
            self._clear()
            rule = self._shared_rule(scope)
            if not rule or rule.get('chapter') != self.key[1] or 'version' not in rule:
                raise HistoryConflict('本章沒有可用的稱呼規則。')
            request = proposals.terms(doc, rule['old'], rule['replacement'], allowed, authority=rule,
                manual=impact.protected_ranges(doc, self.h._impact(doc)), exceptions=exceptions)
            return self._save(ident or uuid4().hex, request, scope=scope)

    def _inspect(self, row, doc, *, confirmed=False):
        saved = json.loads(row['request'])
        prop = saved['proposal']
        actor = prop['actor']
        reply = None if row['response'] is None else json.loads(row['response'])
        result = dict(id=row['id'], actor=actor, base=prop['version'], version=doc.version,
                      targets=prop['targets'], exceptions=prop.get('exceptions', []),
                      edits=[], blocked=[], reply=reply)
        if row['applied']:
            return dict(result, status='applied', receipt=self.h.get_receipt(row['applied']))
        if row['dismissed']:
            return dict(result, status='dismissed')
        if actor == 'model' and reply is None:
            return dict(result, status='waiting')
        if self.h.recover(*self.key):
            return dict(result, status='candidate', blocked=['有尚未提交的輸入。'])
        if actor == 'revision':
            if prop['version'] != doc.version:
                return dict(result, status='candidate', blocked=['修訂依據的版次已改變，請比對現稿。'])
            edit_document(doc, prop['targets'][0], doc.version+1, revision=True)
            return dict(result, status='ready', edits=prop['targets'])
        resolution = proposals.resolve(prop, doc, authority=self._authority(saved['scope']),
                manual=impact.protected_ranges(doc, self.h._impact(doc)),
                confirmed=confirmed, replacements=reply)
        return dict(result, **resolution)

    def inspect(self, ident):
        with self.h._transaction():
            return self._inspect(self._offer(ident), self._current())

    def candidates(self, expected):
        with self.h._transaction():
            doc = self._current(expected)
            rows = self.db.execute('''SELECT * FROM offers WHERE book=? AND chapter=?
                AND applied IS NULL AND dismissed=0 ORDER BY created DESC''', self.key)
            return [self._inspect(r, doc) for r in rows]

    def dismiss(self, ident, expected):
        with self.h._transaction(True):
            self._current(expected)
            row = self._offer(ident)
            if row['applied']:
                raise HistoryConflict('已採用，請使用復原。')
            self.db.execute('UPDATE offers SET dismissed=1 WHERE id=?',(ident,))

    def adopt(self, ident, expected, command, *, confirmed=False):
        """用最新現稿重驗，核對與寫入共用一筆寫入交易。沒有自動採用分支。"""
        with self.h._transaction(True):
            row = self._offer(ident)
            if row['applied']:
                if row['applied'] != command:
                    raise HistoryConflict('這份候選已經處理過，請查看修改紀錄。')
                return self.h.get_receipt(command)
            doc = self._current(expected)
            result = self._inspect(row, doc, confirmed=confirmed)
            if result['status'] != 'ready' or confirmed is not True:
                raise HistoryConflict(' '.join(result['blocked']) or '請先比較並確認可採用的內容。')
            before = after = None
            if row['actor'] in ('model', 'terms'):
                before = self.h.position(*self.key)
                after = _mapped_position(doc, result['edits'], before)
            req = _request(*self.key, command, expected, result['edits'], 'edit', None, before, after)
            req.update(actor=row['actor'], offer=ident)
            receipt, changed = self.h._commit(req)
            self.db.execute('UPDATE offers SET applied=? WHERE id=?', (command, ident))
        self.h._cache = changed
        return receipt

    def resolve_gap(self, expected, command, gap_id, status, *, reason, start=None, end=None):
        with self.h._transaction(True):
            req = _request(*self.key, command, expected, None, 'coverage', None, None, None,
                           resolution=dict(gap_id=gap_id, status=status, reason=reason, start=start, end=end))
            self._clear()
            receipt, changed = self.h._commit(req)
        self.h._cache = changed
        return receipt
