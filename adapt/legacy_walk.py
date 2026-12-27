"""Scoring adapter for the original untagged 8A frame and the 6A simulation controls."""
import json
import math
from controller.actions import State
from navlab.world import Gallery
from play.natural import paint
from .evaluate import cached_view,OUT
from .calibration import experiment


def test(gain):
    g=Gallery(81000,True)
    g.zoom=1
    g.x-=g.side*.25
    g.t+=1
    start=g.project(g.x,g.y)
    goal=g.project(*g.items['guide'])
    image=paint(g)
    view=cached_view('legacy',image)
    candidates=[t for t in view['targets'] if t['kind']=='person']
    actual=min(range(len(candidates)),key=lambda i:math.dist(
        (start[0],start[1]-14),[a*b for a,b in zip(candidates[i]['center'],image.shape[1::-1])]))
    def step(left):
        g.advance(State(left=tuple(left)))
        return paint(g)
    status,j=experiment(image,view,step,gain)
    end=g.project(g.x,g.y)
    reduction=math.dist(start,goal)-math.dist(end,goal)
    return dict(status=status,identified=j==actual,steps=g.moves,reduction_px=reduction,
                ok=status=='complete' and j==actual and reduction>=25 and not g.interactions)


if __name__=='__main__':
    rows=[test(g) for g in (.48,.62,.8,.96)]
    print(rows)
    (OUT/'legacy_walk.json').write_text(json.dumps(rows,indent=2))
