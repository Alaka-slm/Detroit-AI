"""One isolated, quota-guarded B3 menu vision turn. No capture or control."""
import json

from adapt.joint import PROMPT, SCHEMA
from adapt.keyframes import request
from adapt.menu import OUT, emergency
from adapt.saves import PRIVATE, plain
from play.subscription import Pause, Server, guard

def main():
    root = plain(PRIVATE/'adaptation/b3')
    with Server(emergency,workspace=root/'empty-player') as server:
        print(server.meta,flush=True)
        guard(server.meta['quota'])
        print('requesting one menu-only turn',flush=True)
        row = request(server,plain(OUT/'final.png'),PROMPT,SCHEMA,root/'turns.sqlite3',
                      '仅识别主菜单的当前高亮和弹窗。',cap=3)
        with (root/f"probe-{row['n']}.json").open('x',encoding='utf8') as file:
            json.dump(row,file,ensure_ascii=False,indent=2)
        print(row,flush=True)

if __name__=='__main__':
    try:
        main()
    except Pause as exc:
        print('gate',str(exc),flush=True)
