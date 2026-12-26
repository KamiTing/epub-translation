"""Strict TXT decoding, safe literal nodes and text-only edition export."""
import codecs
import re

from lxml import etree as ET

import chapter_labels
import epub
from series_source import XHTML, content, package


MAX_BYTES = 16 * 1024 * 1024
MAX_LINES = 120_000
MAX_DOCUMENTS = 9_000
MAX_BLOCK = 4_096
ENCODINGS = ('auto','utf-8','utf-16','big5','gb18030','cp932')
ENCODING_LABELS = {'utf-8':'UTF-8','utf-16':'UTF-16（BOM）','big5':'Big5','gb18030':'GB18030','cp932':'CP932'}
HTML = '{'+XHTML+'}'
NUMBER = r'[0-9０-９零〇一二三四五六七八九十百千万萬兩两壱弐参壹貳參肆伍陸柒捌玖拾廿卅]+'
CHAPTER = re.compile(r'^第\s*'+NUMBER+r'\s*[章話话節节幕回卷捲巻](?:\s|[：:、．.　\-—]|$)')
SPECIAL = re.compile(r'^(?:[序終终][章幕]|序言|楔子|尾[聲声]|[後后]\s*[記记]|番外[篇編编]?|外傳|外传|間章|间章|幕間|幕间|短篇集?|プロローグ|エピローグ|あとがき|おまけ)(?:[：:\s　\-—]|$)')
VOLUME = re.compile(r'^(第\s*'+NUMBER+r'\s*[卷捲巻]|短篇集?)(?:[：:\s　\-—]+)(?=\S)')
INVALID_XML = re.compile(r'[\x00-\x08\x0b\x0c\x0e-\x1f\ud800-\udfff\ufffe\uffff]')
PROTECTED_LITERAL = re.compile(r'\[\[[a-f0-9]{8}:\d+\]\]')


def validate_encoding(encoding):
    if not isinstance(encoding,str) or encoding not in ENCODINGS:
        raise ValueError('未知的 TXT 編碼')
    return encoding


def load_path(path):
    with path.open('rb') as stream:
        raw = stream.read(MAX_BYTES+1)
    if len(raw)>MAX_BYTES:
        raise ValueError('TXT 原檔上限為 16 MiB')
    return raw


def decode(raw, requested='auto'):
    requested = validate_encoding(requested)
    if len(raw)>MAX_BYTES:
        raise ValueError('TXT 原檔上限為 16 MiB')
    if raw.startswith((codecs.BOM_UTF32_LE,codecs.BOM_UTF32_BE)):
        raise ValueError('不支援 UTF-32 TXT，請先轉存為 UTF-8')
    marked = ('utf-8' if raw.startswith(codecs.BOM_UTF8) else
              'utf-16' if raw.startswith((codecs.BOM_UTF16_LE,codecs.BOM_UTF16_BE)) else None)
    if marked and requested not in ('auto',marked):
        raise ValueError('指定編碼與檔案的 BOM 不符，請改用自動辨識或 '+ENCODING_LABELS[marked])
    selected = marked or ('utf-8' if requested=='auto' else requested)
    if selected=='utf-16' and not marked:
        raise ValueError('UTF-16 TXT 需要 BOM 才能確認位元組順序')
    codec = 'utf-8-sig' if marked=='utf-8' else selected
    try:
        value = raw.decode(codec,errors='strict')
    except UnicodeDecodeError as error:
        if requested=='auto' and not marked:
            raise ValueError('無法以 UTF-8 讀取這份 TXT，請選擇 Big5、GB18030 或 CP932 後重試') from None
        raise ValueError(f'無法以 {ENCODING_LABELS[selected]} 讀取這份 TXT（第 {error.start+1} 個位元組）') from None
    if not value.strip():
        raise ValueError('TXT 沒有可整理的文字')
    if INVALID_XML.search(value):
        raise ValueError('TXT 包含控制符號或二進位資料，無法安全建立整理版')
    newline = {'crlf':value.count('\r\n'),'cr':value.count('\r')-value.count('\r\n'),
               'lf':value.count('\n')-value.count('\r\n')}
    if sum(newline.values())+int(not value.endswith(('\r','\n')))>MAX_LINES:
        raise ValueError('TXT 超過 120,000 行上限')
    return value.replace('\r\n','\n').replace('\r','\n'), {
        'encoding':selected, 'encoding_requested':requested, 'bom':bool(marked),
        'newlines':newline, 'original_sha256':epub.digest(raw), 'original_size':len(raw),
    }


def heading(line):
    if not line or line[0].isspace():
        return None
    title = line.strip()
    if len(title)>90:
        return None
    if VOLUME.match(title) or CHAPTER.match(title) or SPECIAL.match(title) or chapter_labels.heading(title):
        return title
    # A title adjoining its chapter number is common in Japanese and Chinese plain text.
    if re.match(r'^第\s*'+NUMBER+r'\s*[章話话節节幕回](?=[\u3040-\u30ff\u3400-\u9fff])',title) and not re.search(r'[，、。！？]',title):
        return title
    return None


def _plain_node(node, value):
    """Split literal placeholder syntax so the work pipeline cannot treat it as a format token."""
    start, previous = 0,None
    for match in PROTECTED_LITERAL.finditer(value):
        prefix = value[start:match.start()]+'['
        if previous is None:
            node.text = prefix
        else:
            previous.tail = prefix
        previous = ET.SubElement(node,HTML+'span')
        previous.text = match[0][1:]
        start = match.end()
    if previous is None:
        node.text = value
    else:
        previous.tail = value[start:]


def extract(data):
    """Read the frozen organized edition in spine order as UTF-8 with LF line breaks."""
    resources = epub.container(data,lazy=True)
    try:
        _,_,_,spine = package(resources)
        chunks = []
        for doc in spine:
            _,body = content(resources,doc['path'])
            for node in body:
                if 'workshop-collapsed' not in (node.get('class') or '').split():
                    value=''.join(node.itertext())
                    if 'workshop-line-end' in (node.get('class') or '').split() and not value.endswith('\n'):
                        value+='\n'
                    chunks.append(value)
        return ''.join(chunks).encode('utf-8')
    finally:
        resources.close()
