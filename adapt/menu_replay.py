"""Replay only local B1/B2 menu evidence, without opening a game or device."""
from .menu import OUT,LocalOCR,Frame,cv2,identify,read,buttons,highlight,ROI,crop,replace


def replay():
    ocr=LocalOCR('windows')
    for path in [OUT.parents[2]/'phase4-results/loading.png',OUT.parent/'20261228-043008-485140+0800/pause.png',
                 *[OUT/name for name in ('bench720.png','bench1080.png','settings.png','language.png','graphics.png',
                  'controls_back_connected.png','afterback.png','video_post.png','back_post.png')]]:
        if not path.is_file():
            continue
        im=cv2.imread(str(path))
        f=Frame(1,0,0,im,(0,0),im.shape[1::-1],0)
        scene,sel,text=identify(ocr,f)
        print(path.name,scene,sel,list(buttons(im)),text[:140] if 'pause' not in path.name else '')
        if path.name=='bench720.png':
            for scale in (1.5,2,2.5,3):
                print(scale,[read(ocr,replace(f,image=cv2.resize(crop(im,ROI[k]),None,fx=scale,fy=scale,
                      interpolation=cv2.INTER_CUBIC)))[0] for k in ('main','exit')])


if __name__=='__main__':
    replay()
