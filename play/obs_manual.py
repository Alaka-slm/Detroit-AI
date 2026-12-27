"""Open the dedicated OBS interface. Recording belongs to the user."""
import contextlib
import json
import time
import psutil

from vision.capture import Source
from .recording import Recording, OBS, PORTABLE, EXE, MANUAL_PROFILE, WINDOW, VOICE


@contextlib.contextmanager
def connection():
    if any(str(p.info['exe'] or '').casefold()==str(EXE).casefold()
           for p in psutil.process_iter(['exe'])):
        path=PORTABLE/'config/obs-studio/plugin_config/obs-websocket/config.json'
        auth=json.loads(path.read_text(encoding='utf8'))
        client=OBS(auth['server_port'],auth['server_password'])
        try:
            if client.call('GetProfileList')['currentProfileName']!=MANUAL_PROFILE:
                raise RuntimeError('OBS 正在使用其他项目配置')
            if client.call('GetRecordStatus')['outputActive']:
                raise RuntimeError('OBS 正在录像，请保持原有设置')
            # Bind project methods to the existing, user-owned OBS instance.
            holder=Recording.__new__(Recording)
            holder.obs=client
            yield holder
        finally:
            client.ws.close()
    else:
        with Recording('manual') as holder:
            yield holder
from .vivian_output import Output


def main():
    Source()  # Verify the installed target before opening the project profile.
    print('OBS 等待游戏窗口。请短暂切回游戏主菜单让 OBS 识别窗口。',flush=True)
    with Output() as output, connection() as obs:
        until=time.monotonic()+35
        while not Source().focused():
            if time.monotonic()>=until:
                raise RuntimeError('游戏窗口仍在后台，请切回游戏后重新配置')
            time.sleep(.25)
        names={item['inputName'] for item in obs.obs.call('GetInputList')['inputs']}
        if WINDOW not in names or not obs.obs.call('GetInputSettings',inputName=WINDOW)['inputSettings'].get('window'):
            obs.window(require_foreground=True)
        if VOICE not in names:
            obs.attach_vivian(output)
        print('已配置游戏画面与 Vivian 独立输入。OBS 开始和停止录像由你操作。',flush=True)
        print('OBS 当前录制状态',obs.obs.call('GetRecordStatus')['outputActive'],flush=True)
        print('OBS 视频',obs.obs.call('GetVideoSettings'),flush=True)
        until=time.monotonic()+5
        while not obs.preview_ok():
            if time.monotonic()>=until:
                raise RuntimeError('OBS 游戏预览暂未出图，请保持游戏前台并检查窗口源')
            time.sleep(.25)
        print('游戏画面预览有效',flush=True)


if __name__=='__main__':
    main()
