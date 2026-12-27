"""Rebuild only original offline image fixtures. Never overwrite previous evidence."""
import cv2
from navlab.interior import Room
from .keyframes import FOLDER
from .saves import ROOT,plain


def retain(name,image):
    p=plain(FOLDER/(name+'.png'))
    data=cv2.imencode('.png',image)[1].tobytes()
    if p.exists():
        if p.read_bytes()!=data:
            raise RuntimeError('existing frame differs')
    else:
        with p.open('xb') as f:
            f.write(data)


if __name__=='__main__':
    plain(FOLDER).mkdir(parents=True,exist_ok=True)
    for i,name in enumerate('abc'):
        retain(name,Room(i).observe())
    pair=cv2.imread(str(ROOT/'phase8-results'/'untagged'/'comparison.png'))
    retain('legacy',pair[:,pair.shape[1]//2:])
