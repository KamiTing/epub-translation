"""A chapter marker is author text. It is never a sort key or a chapter ID."""
from collections import Counter
from dataclasses import dataclass
import json
import re
import unicodedata


# Recognition has a narrower purpose than display: structured headings and user
# titles remain verbatim even when we do not recognise their numbering system.
_DIGITS = r'[0-9０-９]'
_MARK = rf'(?:{_DIGITS}*[.．]{_DIGITS}+|{_DIGITS}+|[xXｘＸ]{{2,}}(?:[.．]{_DIGITS}+)?)'
_PREFIX = re.compile(
    rf'^(?P<intro>第[ \t　]*|[＃#][ \t　]*|chapter[ \t　]+)?'
    rf'(?P<number>{_MARK})(?P<suffix>[ \t　]*[話话章回節节幕])?',
    re.I)
_SEP = re.compile(r'[ \t　]*(?:[・･·、:：．.\-—–－][ \t　]*)?')
_UNITS = re.compile(r'^(?:[%％℃°/／]|(?:秒|分|時間|小時|日|年|天|公尺|公里|米|個月|分鐘)(?:後|前|以後|後に|后|間|內|内)|(?:km|kg|cm|mm|ml|m|g|h|px|円|元|人|年|月|日|秒|分|時|時間|公尺|公里|公斤|層|樓|個)(?:$|\s|[，。、「」]))', re.I)


@dataclass(frozen=True)
class Marker:
    number: str
    prefix: str
    name: str
    explicit: bool

    @property
    def key(self):
        # Fold width and case only for comparison. Do not drop zeros or dots.
        return unicodedata.normalize('NFKC', self.number).casefold()


def split(value):
    value = value.strip()
    match = _PREFIX.match(value)
    if not match:
        return None
    suffix = match['suffix']
    end = match.end()
    # In "xx.5　回信" the 回 belongs to the title, unlike "第 1.5 回　信".
    if (suffix and suffix[0].isspace() and not match['intro'] and end < len(value)
            and _SEP.match(value, end).end() == end):
        end = match.start('suffix')
        suffix = None
    explicit = bool(suffix or match['intro'])
    cut = _SEP.match(value, end).end()
    if cut == end < len(value) and not suffix and value[end] not in '「『【（(':
        return None
    name = value[cut:]
    if not explicit and (_UNITS.match(name) or (name and name[0] in '0123456789０１２３４５６７８９')):
        return None
    return Marker(match['number'], value[:cut], name, explicit)


def heading(value):
    """For unmarked paragraphs only. Do not turn prose, dates or quantities into sections."""
    if not value or value[0].isspace():
        return False
    value = value.rstrip()
    if len(value) > 90 or '\n' in value or '\r' in value:
        return False
    item = split(value)
    if item is None:
        return False
    if item.explicit:
        return not re.search(r'[。，、]', item.name)
    key = item.key
    if len(key) > 8 or (not item.name and key.isdigit() and len(key) > 4):
        return False
    if '.' in key and not key.endswith('.5'):
        return False
    if re.fullmatch(r'(?:19|20)[0-9]{2}', key) or re.search(r'[。，；;]', item.name):
        return False
    return True


def translated(source, target):
    """Keep the heading's original prefix while displaying its translated subtitle."""
    original = split(source)
    if not original or not target.strip():
        return target.strip() or source.strip()
    other = split(target)
    if not original.name:
        return source.strip()
    name = other.name if other else target.strip()
    if not name:
        return source.strip()
    return original.prefix + name


def captions(entries):
    """Local UI only. Use the book's order, including gaps in its numeric IDs."""
    ordered = [(index, (title or '').strip() or '未題名') for index, title in entries]
    counts = Counter(title for _, title in ordered)
    result = {}
    for position, (index, title) in enumerate(ordered, 1):
        if index in result:
            raise ValueError('同一份目錄的章節識別碼重複，請重新開啟書目。')
        if counts[title] > 1:
            title += f'（同名章節　·　目錄位置 {position}）'
        elif title == '未題名':
            title += f'（目錄位置 {position}）'
        result[index] = title
    return result


def for_book(store, book):
    row = store.db.execute('SELECT chapters FROM books WHERE id=?', (book,)).fetchone()
    if not row:
        return {}
    # A user can reorder volumes and put non-adjacent chapters in one volume.
    # Count positions in the order shown by hierarchy.tree(), not in ID order.
    import volume_plan
    chapters = json.loads(row[0])
    by_id = {c['id']: c.get('title') for c in chapters}
    plan = volume_plan.view(store, book, chapters=chapters, include_signals=False)
    return captions((i, by_id[i]) for v in plan for i in v['chapters'])


def quoted(store, book, index):
    if not book:
        return '本章'
    title = for_book(store, book).get(index)
    return f'「{title}」' if title else '章名未載入'


def pause_caption(store, book, message):
    # Legacy generated text only. Never search/replace numbers in author text,
    # remote errors, or the stored job. Current labels are always quoted.
    match = re.fullmatch(r'(已處理)?第 ([1-9][0-9]{0,7}) 章'
                         r'(初稿已備妥，確認後可繼續長篇理解。|有稱呼衝突，請先檢查名詞對應表。|'
                         r'有待釐清的身分或稱呼，確認後再核對。|所選段落，確認後再接續下一章。)', message)
    if not match:
        return message
    return (match[1] or '') + quoted(store, book, int(match[2]) - 1) + match[3]
