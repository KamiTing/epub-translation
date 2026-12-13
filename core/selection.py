"""Validate a selection against an immutable saved translation; never trust client text."""
import re
from store import Conflict

TOKEN=re.compile(r'\[\[[a-f0-9]{8}:\d+\]\]')
def prepare(unit,current,selection):
    if not current or not unit['selected']:raise ValueError('請先保存或選用本段譯文，再框選重寫')
    if selection.get('base_revision_id')!=unit['selected'] or selection.get('unit_version')!=unit['version']:raise Conflict('選稿已變更，請重新框選')
    text=current['text'];start=selection.get('start');end=selection.get('end')
    if type(start) is not int or type(end) is not int or not 0<=start<end<=len(text):raise ValueError('選取範圍無效')
    if end-start>4000 or not text[start:end].strip():raise ValueError('請選取 1 至 4,000 字的文字')
    if text[start:end]!=selection.get('text'):raise Conflict('選取內容已變更，請重新框選')
    for marker in TOKEN.finditer(text):
        if start<marker.end() and end>marker.start() and not(start<=marker.start() and end>=marker.end()):raise ValueError('選取範圍切到格式標記，請重新框選')
    instruction=selection.get('instruction','')
    if not isinstance(instruction,str) or len(instruction)>1000:raise ValueError('重寫要求上限 1,000 字')
    return {'unit_id':unit['id'],'base_revision_id':unit['selected'],'unit_version':unit['version'],'start':start,'end':end,'text':text[start:end],'instruction':instruction}

def merge(snapshot,unit,replacement):
    selected=snapshot['selection'];base=snapshot['current_translation']
    if unit['id']!=selected['unit_id'] or unit['selected']!=selected['base_revision_id'] or unit['version']!=selected['unit_version']:raise Conflict('選稿已變更，選段重寫未套用；請重新框選')
    if not isinstance(replacement,str) or not replacement.strip() or len(replacement)>16000:raise ValueError('替換片段無效或過長')
    if re.findall(r'\r\n|\r|\n',replacement)!=re.findall(r'\r\n|\r|\n',selected['text']):raise ValueError('替換片段不得更動換行')
    if TOKEN.findall(replacement)!=TOKEN.findall(selected['text']):raise ValueError('替換片段的格式標記不一致')
    return base[:selected['start']]+replacement+base[selected['end']:]
