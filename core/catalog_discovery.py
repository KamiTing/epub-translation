"""Model-proposed names, grounded in the assigned source and reviewed separately."""
import json

CATEGORIES=('人物','地名','道具','組織','魔法','其他專名')
CONTRACT='''辨識 source_text 中需要固定譯名的人物與專有名詞，分類為人物、地名、道具、組織、魔法或其他專名。不要翻譯整段。一般名詞或泛稱（例如圖書館、森林、藥水、劍）除非原文明確用作專名，否則不列入。不得憑空補充人物、別名或設定。reason 只說明本段為何可辨識為專名，不可把推測的身分、物種、等級、關係或世界觀當成事實。未明示的資訊須寫「本段未明示」或省略；遮蔽字元（如 ■）只代表資訊不可見，不得推斷其真名、物種或身分。每項附繁中建議譯名、原文的連續引句作為 evidence，以及簡短辨識理由 reason。source 必須原樣出現在本段，evidence 必須包含 source；aliases 只能使用本段明示的別名，沒有就給空陣列。輸出 JSON {"terms":[{"source":"原表記","category":"地名","target":"建議譯名","aliases":[],"evidence":"原文引句","reason":"理由"}]}，沒有專名時回傳 {"terms":[]}。最多 30 項。用 epub_submit_candidates 的 text 提交這份 JSON 字串。'''

from term_forms import RULES as NAME_RULES
CONTRACT += "\n" + NAME_RULES

def parse(text,source):
    if not isinstance(text,str) or len(text)>40000:raise ValueError('辨識結果過長或不是文字')
    try:result=json.loads(text)
    except (ValueError,TypeError):raise ValueError('辨識結果必須為 JSON terms') from None
    if not isinstance(result,dict) or set(result)!={'terms'} or not isinstance(result['terms'],list) or len(result['terms'])>30:raise ValueError('辨識結果格式錯誤或超過 30 項')
    terms=[];seen=set()
    for row in result['terms']:
        if not isinstance(row,dict):raise ValueError('詞條格式錯誤')
        for field,limit in [('source',100),('target',100),('evidence',500),('reason',500)]:
            value=row.get(field)
            if not isinstance(value,str) or not value.strip() or len(value)>limit:raise ValueError('詞條欄位無效：'+field)
        if row.get('category') not in CATEGORIES:raise ValueError('不支援的辨識類型')
        if row['source'] not in source or row['evidence'] not in source or row['source'] not in row['evidence']:raise ValueError('原文依據不符，拒絕無來源的專名')
        aliases=row.get('aliases')
        if not isinstance(aliases,list) or len(aliases)>8 or any(not isinstance(a,str) or not a.strip() or len(a)>100 or a not in source for a in aliases):raise ValueError('別名必須能在原文中找到')
        if row['source'] in seen:raise ValueError('同一回覆含重複表記')
        seen.add(row['source']);terms.append({k:row[k] for k in ('source','category','target','aliases','evidence','reason')})
    return terms
