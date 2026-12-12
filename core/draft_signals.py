"""Keep first-pass uncertainty and provisional names outside the novel body."""
import json
from understanding import plain,string

CONTRACT='''初譯時回傳 JSON {"text":"完整區塊譯文，保留格式標記","doubts":[{"kind":"指代／稱謂／說話者／語意等","evidence":"本區塊原文連續引句","reason":"待核對原因"}],"names":[{"source":"原文專名","target":"暫定繁中譯名","evidence":"含該專名的原文連續引句"}]}。不要把 doubts/names 寫入 text。只列真正不確定的事項與需要維持一致的人物／重要專名，普通圖書館、藥草等泛稱不收錄；未知姓名、關係或身分不得補造。doubts 最多 20 項、names 最多 40 項，可以為空陣列。這些僅是初譯線索，不是核准詞庫或已完成校對。'''

from term_forms import RULES as NAME_RULES
CONTRACT += "\n" + NAME_RULES

def parse(text,u,*,discard_ungrounded=False):
    if not text.lstrip().startswith('{'):
        return text,{'reported':False,'doubts':[],'names':[]}
    try:value=json.loads(text)
    except ValueError:raise ValueError('初譯 JSON 無效，正文未保存') from None
    if not isinstance(value,dict) or not {'text'}<=set(value)<= {'text','doubts','names'} or not isinstance(value['text'],str):raise ValueError('初譯回覆格式無效')
    source=plain(u);result={'reported':'doubts' in value and 'names' in value}
    for field,limit,keys in [('doubts',20,{'kind','evidence','reason'}),('names',40,{'source','target','evidence'})]:
        rows=value.get(field,[])
        if not isinstance(rows,list) or len(rows)>limit:raise ValueError('初譯疑點或暫定專名數量超過上限')
        cleaned=[]
        for row in rows:
            if not isinstance(row,dict) or set(row)!=keys:raise ValueError('初譯線索格式無效')
            row={k:string(v,1000 if k in ('evidence','reason') else 200) for k,v in row.items()}
            valid_quote = row['evidence'] in source
            contains_name = field!='names' or row['source'] in row['evidence']
            if not valid_quote or not contains_name:
                if discard_ungrounded:
                    result['discarded_ungrounded']=result.get('discarded_ungrounded',0)+1
                    continue
                raise ValueError('初譯線索缺少本區塊原文依據' if not valid_quote else '暫定專名不在原文引句中')
            cleaned.append(row)
        result[field]=cleaned
    return value['text'],result
