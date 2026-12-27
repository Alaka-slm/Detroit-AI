"""Offline annotation viewer and PNG exporter. Does not start game capture or inference."""
import sys
import tkinter as tk
from PIL import Image, ImageDraw, ImageFont, ImageTk
from .keyframes import FOLDER, PRIVATE, cached

PAGES={'a':'候车室 · 正视','b':'候车室 · 反向视角','c':'候车室 · 光照与衣着','legacy':'8A · 无标记对照','pause':'暂停菜单 · 静帧'}
COLORS={'player_candidate':'#45ead0','person':'#84caff','item':'#ffcc70','door':'#b7ee7e',
        'furniture':'#e4b4ff','route':'#ffae83','inspect':'#f5e98b','unknown':'#d5dbe5'}


def files(k):
    if k=='pause':
        p,=list((PRIVATE/'adaptation').glob('*/pause.png'))
        return p,p.with_name('annotated.png')
    return FOLDER/(k+'.png'),FOLDER/(k+'-annotated.png')


def font(n,bold=False):
    return ImageFont.truetype('C:/Windows/Fonts/msyh'+('bd' if bold else '')+'.ttc',n)


def render(k,selected=None):
    src,dest=files(k)
    row=cached(src)
    view=row['view']
    im=Image.open(src).convert('RGB')
    ratio=min(960/im.width,540/im.height)
    w,h=round(im.width*ratio),round(im.height*ratio)
    x0,y0=24+(960-w)//2,88+(540-h)//2
    page=Image.new('RGB',(1312,664),'#101923')
    page.paste(im.resize((w,h),Image.Resampling.LANCZOS),(x0,y0))
    d=ImageDraw.Draw(page)
    def text(x,y,s,c='#f0f5fa',n=16,bold=False):
        d.text((x,y),s,fill=c,font=font(n,bold),anchor='lm')
    text(24,30,'视觉定位   /   '+PAGES[k],n=23,bold=True)
    text(24,62,'GPT-6.1 Terra  ·  Low      /      '+str(im.width)+' × '+str(im.height)+'      /      单帧观察     '+format(row['elapsed'],'.2f')+' 秒','#a8bdce',14)
    text(1009,34,'目标准确性待复核' if k=='pause' else '模型返回的候选目标','#c0cdd7',17,True)
    text(1009,62,'数字为模型自评置信度','#91a6b9',13)
    for i,t in enumerate(view['targets']):
        c=COLORS[t['kind']]
        top=88+i*61
        d.rounded_rectangle((1008,top,1288,top+54),7,'#263748' if selected==i else '#1a2836')
        text(1022,top+26,f'{i+1:02}',c,15,True)
        text(1057,top+26,t['name'][:10],n=15)
        text(1230,top+26,('?' if t['review'] else '')+f"{t['confidence']:.0%}",c,14,True)
        if selected is not None and selected!=i:
            continue
        if t['box']:
            l,a,r,b=t['box']
            x,y=round(x0+l*w),round(y0+a*h)
            xy=(x,y,round(x0+r*w),round(y0+b*h))
            d.rectangle(xy,None,'#112032',4)
            d.rectangle(xy,outline=c,width=2)
        elif t['center']:
            x,y=round(x0+t['center'][0]*w),round(y0+t['center'][1]*h)
            d.ellipse((x-5,y-5,x+5,y+5),outline=c,width=2)
        else:
            continue
        d.rounded_rectangle((x,y,x+29,y+21),3,c)
        text(x+5,y+10,f'{i+1:02}','#112032',13,True)
    text(1009,603,'?  需要进一步观察','#ffcf84',14)
    text(1009,629,'只读回放   /   无控制输出','#95adc1',14)
    return page


def show(smoke=False):
    root=tk.Tk()
    root.withdraw()
    root.title('8B1  视觉定位回放   ·   离线 / 只读')
    root.configure(bg='#101923')
    bar=tk.Frame(root,bg='#101923')
    bar.pack(fill='x')
    image=tk.Label(root,borderwidth=0)
    image.pack()
    def display(k,index=None):
        page=render(k,index)
        scale=min(1,(root.winfo_screenwidth()-44)/1312,(root.winfo_screenheight()-150)/664)
        page=page.resize((round(1312*scale),round(664*scale)),Image.Resampling.LANCZOS)
        image.ref=ImageTk.PhotoImage(page)
        image.configure(image=image.ref)
        def choose(e):
            i=int((e.y/scale-88)//61)
            display(k,i if e.x/scale>=1008 and 0<=i<len(cached(files(k)[0])['view']['targets']) else None)
        image.bind('<Button-1>',choose)
    for k,title in PAGES.items():
        tk.Button(bar,text=title,bg='#213346',fg='white',relief='flat',padx=14,pady=6,
                  command=lambda k=k:display(k)).pack(side='left',padx=3,pady=5)
    tk.Label(bar,text='点击目标单独显示，点击画面复原',fg='#9db4c7',bg='#101923').pack(side='right',padx=14)
    display('a')
    root.bind('<F12>',lambda _:root.destroy())
    if smoke:
        for k in PAGES:
            display(k,0)
            root.update_idletasks()
        root.destroy()
    else:
        root.deiconify()
        root.mainloop()


if __name__=='__main__':
    if '--export' in sys.argv:
        for k in PAGES:
            render(k).save(files(k)[1])
    else:
        show('--smoke' in sys.argv)
