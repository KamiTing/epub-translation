import sys,pathlib
ROOT=pathlib.Path(__file__).resolve().parent
sys.path.insert(0,str(ROOT))
from test_segmentation import fixture
p=ROOT/'artifacts/format-book.epub';p.parent.mkdir(parents=True,exist_ok=True);p.write_bytes(fixture())
print('Prepared self-authored format fixture')
