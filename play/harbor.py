"""Environment process for the original short story 雾港最后一班船.
Only rendered pixels cross to the client. Inputs are Simulated controller reports.
"""
import json
import multiprocessing as mp
import time
from pathlib import Path

import cv2
import numpy as np
from PIL import Image, ImageDraw, ImageFont

from navlab.world import Gallery
from qte.detect import badge

# These are the simulator's rules. Neither text templates nor state go in player messages.
def page(history,seconds):
    i=len(history)
    last=history[-1]['result'] if i else '大雾封港，末班渡船还没靠岸。'
    if i==0:
        return last,'你是值班员，先去哪里核对船上的人数？',['查阅西厅的档案','找东厅的向导','检查塔楼的镜片']
    if i==1:
        return last,'船长阿岚：我不能把所有人的名字都交给你。',['问她为什么保密','只问船上总人数','要求出示完整名单']
    if i==2:
        return last,'旧信号站还有时间查一处，也可以先回电台。',['检查塔楼的镜片','查阅西厅的档案','直接回电台']
    if i==3:
        return last,'修灯工方禾：备用电池是我借的，求你别广播我的名字。',['答应替他保密','先问电池去了哪儿','说明你不能保证']
    if i==4:
        return last,'调度员乔姐：两处信号冲突，你想去哪里复核？',['找东厅的向导','检查塔楼的镜片','查阅西厅的档案']
    if i==5:
        return last,'渡船请求方位，诊所也在求助。电台只能先接一边。',['先接渡船','先接诊所']
    if i==6:
        return last,'阿岚：如果公开名单，躲债的乘客可能会被认出来。',['仅广播人数和方位','公布名单方便家人寻找','让乘客自己报平安']
    if i==7:
        return last,'乔姐：最后一组电池只能给一个地方供电。',['点亮航标灯','维持诊所冷柜','把电池留给救援艇']
    if i==8:
        return last,'方禾：交班前，你会怎么写电池的事？',['写明借用者和去向','只报电池短缺','邀请方禾共同说明']
    if i==9:
        return last,'天快亮了，你还可以发最后一条消息。',['提醒下一班检查航标','向乘客家属通报最新情况','向诊所询问还缺什么']
    return last,'任务结束。天亮交班。',[]


def effect(hist,key,success):
    i=len(hist)
    k='ABX'.index(key)
    if i in (0,2,4) and not (i==2 and key=='X'):
        if not success:
            return '这次没能接近调查点，未取得新的证据。'
        return {'档案':'档案登记十二位乘客，另有一格被水泡花了。',
                '向导':'向导说看见一个孩子没领船票，人数仍需核实。',
                '镜片':'镜片有一道裂纹，远处的双灯可能是重影。'}[page(hist,0)[2][k][-2:]]
    outcomes={
        1:['阿岚说船上有人担心被追债。','阿岚报了十三人，其中有一个孩子。','阿岚警惕起来，只肯给出船号。'],
        2:['','','你直接回到电台，没再查信号站。'],
        3:['方禾松了口气，承认电池送到了诊所。','方禾说电池在给诊所的药品冷柜供电。','方禾不再解释，转身回到灯房。'],
        5:['渡船收到方位，诊所的电话断了。','诊所确认药品还在冷藏，渡船暂时转向外港。'],
        6:['家属得知方位，仍有人在追问姓名。','家属找到了亲人，一名乘客提出抗议。','多数人报了平安，两人选择沉默。'],
        7:['航标亮了，渡船靠岸，诊所开始转移药品。','诊所保住了药品，渡船留在外港等天亮。','救援艇出发接应，诊所请求冰块。'],
        8:['维修记录已实名提交，方禾被叫去问话。','交班册记下了缺口，电池去向仍待核查。','方禾在记录上签了字，申请补回电池。'],
        9:['下一班接到检查要求。','家属收到了最新消息。','诊所回复说需要人手。']}
    return outcomes[i][k]


class Harbor:
    def __init__(self,path):
        self.path=path
        self.font=ImageFont.truetype('C:/Windows/Fonts/msyh.ttc',26)
        self.state=json.loads(path.read_text(encoding='utf8')) if path.exists() else dict(history=[],deadline=None)
        self.world=Gallery(76002,True,False,True)
        self.world.zoom=1
        self.travel=None
        self.cache=None
        if self.state.get('pending'):
            # Interrupted interactions are never repeated on restart.
            self.commit(self.state['pending'],False)

    def save(self):
        tmp=self.path.with_suffix('.tmp')
        tmp.write_text(json.dumps(self.state,ensure_ascii=False),encoding='utf8')
        tmp.replace(self.path)

    def commit(self,key,ok):
        hist=self.state['history']
        result=effect(hist,key,ok) if key!='-' else '电台等待超时，两个频道都暂时中断。'
        hist.append(dict(key=key,result=result))
        self.state.update(deadline=None,pending=None)
        self.travel=None
        self.save()

    def poll(self):
        if len(self.state['history'])==5:
            if not self.state['deadline']:
                self.state['deadline']=time.time()+24
                self.save()
            if time.time()>=self.state['deadline']:
                self.commit('-',False)

    def screen(self):
        self.poll()
        hist=self.state['history']
        seconds=int(max(0,(self.state['deadline'] or 0)-time.time()))
        last,prompt,options=page(hist,seconds)
        scene=self.world.render()
        if self.travel:
            return scene
        head='雾港电台   '+('请选择' if options else '交班记录')
        if self.state['deadline']:
            head+=f'   剩余{seconds}秒'
        # Message, question and choices each occupy their own OCR line.
        key=(len(hist),seconds)
        if not self.cache or self.cache[0]!=key:
            canvas=Image.new('RGB',(960,440),'#132333')
            draw=ImageDraw.Draw(canvas)
            for n,s in enumerate((head,last,prompt)):
                draw.text((20,10+n*48),s,font=self.font,fill='#f5f3e6')
            for n,s in enumerate(options):
                draw.text((110,176+n*86),s,font=self.font,fill='#f8f3dd')
            panel=cv2.cvtColor(np.array(canvas),cv2.COLOR_RGB2BGR)
            for n,s in enumerate(options):
                y=157+n*86
                panel[y:y+72,14:86]=cv2.resize(badge('ABX'[n]),(72,72),interpolation=cv2.INTER_AREA)
            self.cache=(key,panel)
        view=np.full((920,960,3),20,dtype='uint8')
        view[:480,160:800]=scene
        view[480:]=self.cache[1]
        return view

    def advance(self,state):
        prior=len(self.state['history'])
        self.poll()
        if prior!=len(self.state['history']):
            return
        if self.travel:
            self.world.advance(state)
            return
        if len(state.buttons)!=1:
            return
        key=next(iter(state.buttons))
        hist=self.state['history']
        options=page(hist,0)[2]
        if key not in 'ABX'[:len(options)]:
            return
        dest=options['ABX'.index(key)][-2:]
        if dest in ('档案','镜片','向导'):
            self.state['pending']=key
            self.save()
            self.travel=key
            self.world=Gallery(76000+len(hist),True,False,True)
            self.world.side=1 if dest=='档案' else -1
            self.world.x=self.world.side*8
            self.world.y=0
            self.world.items.update(folio=(-self.world.side*8,-2.3),lens=(-self.world.side*8,2.4))
            self.world.zoom=1
            self.world.qte_at=14
        else:
            self.commit(key,True)

    def finish_leg(self):
        if self.travel:
            target=page(self.state['history'],0)[2]['ABX'.index(self.travel)][-2:]
            self.commit(self.travel,self.world.success=={'档案':'folio','向导':'guide','镜片':'lens'}[target])


def serve(conn,path):
    try:
        env=Harbor(path)
        while True:
            op,value=conn.recv()
            if op=='close':
                return
            if op=='frame':
                conn.send(env.screen())
            elif op=='input':
                env.advance(value)
                conn.send(None)
            elif op=='release':
                env.finish_leg()
                conn.send(None)
            else:
                raise ValueError('unknown simulation operation')
    except EOFError:
        pass
    finally:
        conn.close()


class Surface:
    """No state, score, text or coordinate accessor."""
    def __init__(self,path):
        self.conn,other=mp.Pipe()
        self.process=mp.Process(target=serve,args=(other,path),daemon=True)
        self.process.start()
        other.close()

    def call(self,op,arg=None):
        self.conn.send((op,arg))
        if not self.conn.poll(5):
            raise TimeoutError('simulation unresponsive')
        return self.conn.recv()

    def render(self):
        return self.call('frame')

    def advance(self,state):
        self.call('input',state)

    def release(self):
        self.call('release')

    def close(self):
        try:
            self.conn.send(('close',None))
        except OSError:
            pass
        self.conn.close()
        self.process.join(3)
        if self.process.is_alive():
            self.process.terminate()
            self.process.join(2)
