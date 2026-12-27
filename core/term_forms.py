"""Identity hints are not translation replacement rules."""
import re

# Same script boundaries as the person index. Hiragana, punctuation and
# honorifics such as 様 can follow a name, a continuation of the name cannot.
_NAME_CHAR = re.compile(r'[ァ-ヿーA-Za-z0-9]')


def complete_name(text, word, start):
    """Test an existing literal hit against its original neighbours."""
    if not word:
        return True
    end = start + len(word)
    # Check each edge separately. A kana stem followed by a hiragana title
    # still has a left boundary. A mixed kanji/kana name has a right one.
    return not ((start > 0 and _NAME_CHAR.match(word[0]) and _NAME_CHAR.match(text[start-1])) or
                (end < len(text) and _NAME_CHAR.match(word[-1]) and _NAME_CHAR.match(text[end])))


def name_count(text, word):
    if not word or word not in text:
        return 0
    if not (_NAME_CHAR.match(word[0]) or _NAME_CHAR.match(word[-1])):
        return text.count(word)
    return sum(complete_name(text, word, m.start()) for m in re.finditer(re.escape(word), text))


KINDS=('全名','簡稱','小名','稱號','敬稱','表記變體')
RULES='''人物稱呼保真：同一人物的全名、簡稱、小名、稱號與敬稱應保留原文使用的形式、親疏語氣及敘事風格。原文只寫名字或小名時，不補成全名；原文使用稱號時不替換成本名；不自行刪除或添加敬稱，也不根據後文揭露身分提前改稱呼。terms.name_forms 是逐一核准的原表記→譯法；terms.aliases 只表示可能的身分關聯，不代表全部使用 terms.target。原文只有假名時，不可反推或捏造日本漢字本名（例如シゲ不可擅定為茂、重、志賀）；無可靠譯法時依讀音提供中文暫譯並保留敬稱，列為待確認。沒有核准的對應時依該稱呼原文自然翻譯並提出待確認，不硬套正式姓名。判斷譯名分歧時先辨別稱呼形式；不同原表記採不同譯法不等於錯誤。詞條局部修正也只能修改對應表記，保留其他小名、簡稱、敬稱與稱號。'''

def validate(forms,source):
    if not isinstance(forms,list) or len(forms)>30:raise ValueError('人物稱呼最多 30 組')
    result=[];seen={source}
    for row in forms:
        if not isinstance(row,dict) or set(row)!={'source','target','kind'} or row['kind'] not in KINDS:raise ValueError('稱呼格式無效')
        if any(not isinstance(row[k],str) or not row[k].strip() or len(row[k])>200 or '\n' in row[k] or '\r' in row[k] for k in ('source','target')):raise ValueError('請填寫稱呼的原文與譯法（最多 200 字）')
        item={k:v.strip() for k,v in row.items()}
        if item['source'] in seen:raise ValueError('稱呼原文不可與主要表記或其他稱呼重複')
        seen.add(item['source']);result.append(item)
    return result

def sources(term):return [term['source']]+term.get('aliases',[])+[f['source'] for f in term.get('name_forms',[])]
def mappings(term):return [(term['source'],term['target'])]+[(f['source'],f['target']) for f in term.get('name_forms',[])]
