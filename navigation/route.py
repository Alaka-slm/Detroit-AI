"""Plan only on the latest segmented pixels, using a wavefront and line-of-sight lookahead."""
import cv2
import numpy as np
from .sight import STEP


def route(grid,start,goal):
    a,b = (tuple(int(v//STEP) for v in p) for p in (start,goal))
    valid = grid.astype(np.uint8)
    cv2.circle(valid,a,1,1,-1)
    cv2.circle(valid,b,1,1,-1)
    wave = np.zeros_like(valid)
    wave[b[1],b[0]] = 1
    dist = np.full(grid.shape,32000,np.int32)
    dist[b[1],b[0]] = 0
    for i in range(1,240):
        expanded = cv2.dilate(wave,None) & valid
        if np.array_equal(expanded,wave):
            return []
        dist[expanded!=wave] = i
        wave = expanded
        if wave[a[1],a[0]]:
            break
    else:
        return []
    x,y = a
    path = []
    for _ in range(10):
        if (x,y)==b:
            break
        neighbors = [(u,v) for u in range(x-1,x+2) for v in range(y-1,y+2)
                     if 0<=v<grid.shape[0] and 0<=u<grid.shape[1] and dist[v,u]<dist[y,x]]
        if not neighbors:
            return []
        x,y = min(neighbors,key=lambda p:(p[0]-b[0])**2+(p[1]-b[1])**2)
        path.append((x*STEP+2,y*STEP+2))
    if (x,y)==b:
        path[-1:] = [goal]
    for i in reversed(range(len(path))):
        line = np.zeros_like(valid)
        cv2.line(line,a,tuple(v//STEP for v in path[i]),1,1)
        if not (line & (1-valid)).any():
            return path[:i+1]
    return path[:1]
