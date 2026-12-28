"""Read-only spatial monitor. Never opens a capture, player, controller or database."""
import json
import math
import time
from pathlib import Path
from functools import lru_cache
from PIL import Image, ImageFont, ImageDraw
from adapt.saves import PRIVATE, plain

REPLAY=PRIVATE/'development'/'spatial-replay'
GREEN='#50e1bb'
INK='#eef5ff'
DIM='#a4b7ce'
BLUE='#87b7ff'
WARN='#fbb274'
DIR=dict(L='左',R='右',U='上',D='下',UL='左上',UR='右上',DL='左下',DR='右下')
SKILLS=dict(Walk='连续行走',Turn='转向',LookAround='环顾',Unstuck='脱困',
            FindPassage='寻找通道',ApproachTarget='接近目标',PassThrough='尝试通过',
            ExploreRoom='探索房间',Backtrack='回访',ReadObjective='读取任务')
WHY=dict(expired='到达动作时限',prompt='教学或提示中断',lost_features='背景特征不足',
         stalled='疑似受阻',recovery_scan='受阻后扫描',reobserve='重新观察',
         target_lost='目标丢失',no_safe_plan='没有安全计划',view_changed='视角已变化',
         cut='切镜',new_instruction='发现新教学',sensitive_screen='敏感界面')


def locate(replay=False):
    paths=[]
    if not replay:
        pointer=PRIVATE/'formal'/'active.json'
        if pointer.is_file():
            from uuid import UUID
            name=UUID(json.loads(plain(pointer).read_text('utf8'))['session']).hex
            paths.append((PRIVATE/'formal'/'sessions'/name/'spatial'/'map.json','正式会话'))
        paths.extend((p,'独立导航测试') for p in (PRIVATE/'formal').glob('mobility-*/spatial/map.json'))
        valid=[(p.stat().st_mtime,p,title) for p,title in paths if p.is_file()]
        if valid:
            return max(valid)[1:]
    meta=json.loads(plain(REPLAY/'replay.json').read_text('utf8'))
    path=(REPLAY/meta['graph']).resolve()
    if not path.is_relative_to(REPLAY.resolve()):
        raise ValueError('Invalid replay directory')
    return path,'历史离线回放'


@lru_cache(12)
def font(size,bold):
    return ImageFont.truetype('msyhbd.ttc' if bold else 'msyh.ttc',size)


def render(data,title):
    im=Image.new('RGB',(1090,648),'#101927')
    g=ImageDraw.Draw(im)
    def line(x,y,text,size=15,color=INK,bold=False,width=420):
        face=font(size,bold)
        text=str(text or '—').replace('\n',' ')
        clipped=False
        while len(text)>1 and g.textlength(text,font=face)>width-15:
            text=text[:-1]
            clipped=True
        g.text((x,y),text+('…' if clipped else ''),fill=color,font=face)
    def card(box):
        g.rounded_rectangle(box,radius=16,fill='#19263a',outline='#273850')
    nodes=data['nodes']
    current=data['current']
    n=nodes.get(current,{})
    line(28,21,'空间导航',26,INK,True)
    line(164,31,'视觉地标与通行证据',15,DIM)
    age=int(time.time()-data['updated'])
    stamp=time.strftime('%H:%M:%S',time.localtime(data['updated']))
    line(740,31,title+'    ·    记录于 '+stamp+('    旧快照' if age>20 and '回放' not in title else ''),15,GREEN)
    card((24,82,671,484))
    card((687,82,1066,484))
    card((24,500,1066,625))
    keys=list(nodes)[-10:]
    if current and current not in keys:
        keys=[current]+keys[-9:]
    line(45,101,f'观察节点    {len(keys)} / {len(nodes)}',18,INK,True)
    line(383,105,'按观察分组排列，位置不代表实际方位',13,DIM)
    # Group nearby graph neighbors on an ellipse, then place isolated hypotheses.
    ordered=[]
    for k in keys:
        for v in [k]+[e['end'] for e in data['links'] if e['start']==k]:
            if v in keys and v not in ordered:
                ordered.append(v)
    pos={}
    for i,k in enumerate(ordered):
        a=(i/max(1,len(keys)))*math.tau-math.pi*.5
        pos[k]=(346+232*math.cos(a),288+116*math.sin(a)) if len(keys)>1 else (346,288)
    for e in data['links']:
        if e['start'] not in pos or e['end'] not in pos:
            continue
        x,y=pos[e['start']]
        u,v=pos[e['end']]
        a=math.atan2(v-y,u-x)
        dx,dy=math.cos(a),math.sin(a)
        dist=int(math.hypot(v-y,u-x))-34
        col=GREEN if e['confirmed'] else '#7f95b3'
        step=6 if e['confirmed'] else 12
        for j in range(31,dist,step):
            g.line((x+dx*j,y+dy*j,x+dx*(j+6),y+dy*(j+6)),col,3)
        z,w=x+dx*dist,y+dy*dist
        g.polygon([(z,w),(z-10*dx-5*dy,w-10*dy+5*dx),(z-10*dx+5*dy,w-10*dy-5*dx)],col)
    for k,(x,y) in pos.items():
        item=nodes[k]
        col=GREEN if k==current else WARN if item['blocked'] else BLUE
        g.ellipse((x-31,y-31,x+31,y+31),'#122239',col,3)
        line(x-22,y-10,k,14,col,True)
        line(x-46,y+34,' / '.join(item['landmarks'][:2]) or '待定位',13,DIM,width=125)
    line(48,449,'当前节点',14,GREEN)
    line(155,449,'疑似受阻',14,WARN)
    line(268,449,'实线为已复核通行方向，虚线仅表示可能换位',14,DIM)
    line(710,100,'当前节点    '+(current or '尚未定位'),19,GREEN,True)
    line(710,139,f"访问 {n.get('visits',0)} 次     观察 {n.get('observations',0)} 次     匹配 {n.get('confidence',0):.0%}",14,DIM)
    def dirs(seq):
        return '、'.join(DIR.get(d,d) for d in seq)
    obstacles='  '.join(k+' '+dirs(v['blocked']) for k,v in nodes.items() if v['blocked'])
    passages='、'.join(c['name'] for c in n.get('passages',[]))
    fields=[('地标','、'.join(n.get('landmarks',[]))),('视角',n.get('heading')),
            ('已尝试',dirs(n.get('attempts',{}))),('未探索',dirs(n.get('unexplored',[]))),
            ('疑似受阻',obstacles),('可能通道',passages or '尚无明确证据'),
            ('观察候选',str(len(n.get('candidates',[])))+' 个'),('通行复核',dirs(n.get('passed',[])))]
    for i,(kind,val) in enumerate(fields):
        line(710,181+36*i,kind,14,DIM)
        line(802,180+36*i,val,15,INK,width=253)
    for x,label,val,color in [(46,'上次记录的技能',SKILLS.get(data['skill'],data['skill']),GREEN),
                              (294,'局部目标',data['target'],INK),
                              (560,'最近失败',WHY.get(data['failure'],data['failure']),WARN),
                              (789,'下一步',data['next'],INK)]:
        line(x,522,label,14,DIM)
        line(x,556,val,16,color,True,width=249 if x!=560 else 211)
    return im


def main():
    import tkinter as tk
    from PIL import ImageTk
    import win32gui,win32con
    import sys
    root=tk.Tk()
    root.withdraw()
    root.title('空间导航  ·  只读监视')
    panel=tk.Label(root,borderwidth=0)
    panel.pack()
    current=None
    def refresh():
        nonlocal current
        try:
            path,title=locate('--replay' in sys.argv)
            key=(path,path.stat().st_mtime_ns,time.time()-path.stat().st_mtime>20)
            if key!=current:
                data=json.loads(plain(path).read_text('utf8'))
                pic=ImageTk.PhotoImage(render(data,title))
                panel.configure(image=pic,text='')
                panel.image=pic
                current=key
        except (OSError,ValueError,KeyError):
            panel.configure(text='等待空间导航记录',image='')
            current=None
        root.after(900,refresh)
    refresh()
    root.update_idletasks()
    hwnd=win32gui.GetParent(root.winfo_id()) or root.winfo_id()
    style=win32gui.GetWindowLong(hwnd,win32con.GWL_EXSTYLE)
    win32gui.SetWindowLong(hwnd,win32con.GWL_EXSTYLE,style|0x08000000)
    root.deiconify()
    win32gui.ShowWindow(hwnd,win32con.SW_SHOWNOACTIVATE)
    root.mainloop()


if __name__=='__main__':
    main()
