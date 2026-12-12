"""Lossless column tables for repeated person-context rows, not summarization."""
import json

TAG='$person_rows_v1'
def size(value):return len(json.dumps(value,ensure_ascii=False,separators=(',',':')).encode('utf8'))

def encode_rows(value):
    if isinstance(value,list):
        items=[encode_rows(v) for v in value]
        if len(items)>=2 and all(isinstance(v,dict) for v in items):
            columns=list(items[0])
            if all(set(v)==set(columns) for v in items):
                packed={TAG:{'columns':columns,'rows':[[v[k] for k in columns] for v in items]}}
                if size(packed)<size(items):return packed
        return items
    if isinstance(value,dict):return {k:encode_rows(v) for k,v in value.items()}
    return value

def decode_rows(value):
    if isinstance(value,list):return [decode_rows(v) for v in value]
    if isinstance(value,dict):
        if set(value)=={TAG}:
            table=value[TAG];columns=table['columns']
            if any(len(row)!=len(columns) for row in table['rows']):raise ValueError('人物表格欄位數不符')
            return [{k:decode_rows(v) for k,v in zip(columns,row)} for row in table['rows']]
        return {k:decode_rows(v) for k,v in value.items()}
    return value

def model_view(person_context):
    packed={'encoding':'columnar.person.v1','instruction':'$person_rows_v1 是無省略表格：每一 rows 按 columns 的順序對應欄位。保留所有出現位置、證據與 ID；不能將表格相鄰行視為同一人物。',
            'data':encode_rows(person_context)}
    return packed if size(packed)<size(person_context) else person_context

def restore(view):return decode_rows(view['data']) if view.get('encoding')=='columnar.person.v1' else view
