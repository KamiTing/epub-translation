"""在新目錄建立《霧港來信》合成書庫，只供 R06 隔離驗收。"""
from contextlib import closing
import argparse
import json
from pathlib import Path
import sys

HERE = Path(__file__).resolve().parent
ROOT = HERE.parents[1]
CORE = ROOT / 'demo/core' if (ROOT / 'demo/core').is_dir() else ROOT / 'core'
sys.path[:0] = [str(HERE), str(CORE)]

import editions
from reader_sample import make_source
from store import Store
import translation_coverage


def sample_source(path, *, unresolved=False):
    """首章故意保留自然合譯的提醒。通過例只核對這一句，不豁免整本書。"""
    book = make_source(path)
    if unresolved:
        return book
    store = Store(path)
    with closing(store.db):
        check = editions.preview(store, book)
        key = check['chapters'][0]['completeness']['first']
        finding = translation_coverage.detail(store, key)
        if (finding['source'], finding['target']) != ('何も書いていない。', '紙上一片空白。'):
            raise ValueError('試例內容變更，須重新檢查原譯對應。')
        spot, = [i['key'] for i in finding['findings'] if i['kind'] == 'condition']
        translation_coverage.decide(store, key, dict(
            basis=finding['basis'], authority=finding['authority'], action='clear', spot=spot,
            reason='合成範例。「一片空白」已表達紙上什麼也沒寫。'))
        if editions.preview(store, book)['publication']['state'] == 'blocked':
            raise ValueError('合成範例仍有其他出版阻擋，未交接。')
    return book


def create(folder, *, unresolved=False):
    import reader_handoff
    folder = Path(folder).resolve()
    folder.mkdir(parents=True, exist_ok=False)
    book = sample_source(folder / 'seed', unresolved=unresolved)
    reader_handoff.stage(folder / 'seed', folder / 'work')
    reader_handoff.upgrade(folder / 'work', book, folder / 'before')
    marker = dict(fixture='reader-r06-fog', book=book, project='work')
    (folder / 'sample-trial.json').write_text(json.dumps(marker), encoding='utf-8')
    return folder / 'work'


if __name__ == '__main__':
    cli = argparse.ArgumentParser(description=__doc__)
    cli.add_argument('folder', type=Path)
    cli.add_argument('--unresolved', action='store_true', help='保留第一章指定的否定句提醒')
    args = cli.parse_args()
    print(create(args.folder, unresolved=args.unresolved))
