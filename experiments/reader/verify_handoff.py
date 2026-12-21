"""Replay the isolated WPF trial's synthetic edits. No database or live IPC."""
import json
from pathlib import Path
import sys


ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / 'core' if (ROOT / 'core').is_dir() else ROOT / 'demo/core'))
from reader_document import ReaderDocument


def require(condition, why):
    if not condition:
        raise ValueError(why)


def verify(path):
    trace = json.loads(path.read_text(encoding='utf-8-sig'))
    cases = {
        'harbour': (trace['baseline'].split('\n'), ('replace', 'undo', 'replace', 'replace', 'replace', 'undo')),
        'three': (['甲乙', '丙丁', '戊己'], ('replace', 'undo', 'redo')),
        'repeat': (['𠀀e\u0301晴'] * 42, ('replace',)),
        'combined': (['A👩🔧雨'], ('replace', 'replace', 'undo')),
    }
    events = iter(trace['events'])
    for scenario, (paragraphs, order) in cases.items():
        initial = ReaderDocument.from_paragraphs(paragraphs)
        current = initial
        undo, redo = [], []
        for index, kind in enumerate(order):
            row = next(events, None)
            label = f'{scenario} 第 {index+1} 步'
            require(row and row['scenario'] == scenario, label + ' 缺少讀者操作')
            e = row['edit']
            require(e['Kind'] == kind, label + ' 操作順序不符')
            a, b, replacement = e['Start'], e['End'], e['Replacement']
            x, y = current.to_codepoint(a), current.to_codepoint(b)
            expect = current.text[:x] + replacement + current.text[y:]
            if kind == 'replace':
                change = current.replace(a, b, replacement)
                require(change.caret == e['Caret'], label + ' 插入點不一致')
                current = change.after
                undo.append(change)
                redo.clear()
            elif kind == 'undo':
                change = undo.pop()
                require(change.inverse_range() == (a, b, replacement), label + ' 復原範圍不一致')
                current = change.before
                redo.append(change)
            else:
                change = redo.pop()
                current = change.after
                undo.append(change)
            require(expect == current.text == row['after'], label + ' 現稿不符')
            for at in (e['Caret'], e['ReadingOffset']):
                require(current.locate(current.anchor(at, 'right')) == at, label + ' 位置無法還原')

            def blocks(start, end):
                return {s.block for s in current.sources_for(start, end)}

            if scenario == 'harbour':
                require(current.text_version == 0, '改分段不應改變內容版本')
                if index in (0, 2):
                    require(blocks(a-1, a) == {'p3'} and blocks(a, a+1) == {'p4'}, '合段後來源混淆')
            elif scenario == 'three':
                if kind == 'undo':
                    require(current == initial and blocks(3, 5) == {'p2'}, '復原時遺失原對應')
                else:
                    require(current.paragraphs == ('甲新句', '下句己'), '誤刪首尾')
                    require(blocks(0, 1) == {'p1'} and blocks(6, 7) == {'p3'}, '首尾位置錯誤')
                    for start in (1, 4):
                        require(current.alignment(start, start+2).precision == 'group'
                                and blocks(start, start+2) == {'p1', 'p2', 'p3'}, '多段改寫須顯示整組原文')
            elif scenario == 'repeat':
                require(blocks(a, a+1) == {'p40', 'p41'} and e['ReadingOffset'] > 0, '同字句誤跳到其他段')
            elif scenario == 'combined':
                require(blocks(0, 2) == {'p1'}, '組合字未保留對照')
        print(scenario, len(order), '筆操作的文字、對照與位置一致')
    require(next(events, None) is None, '有額外編輯事件')


if __name__ == '__main__':
    verify(Path(sys.argv[1]))
