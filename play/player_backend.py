"""Transport boundary. No API client, API secrets or network fallback here."""
import os
from typing import Protocol
from .subscription import Server, Pause


class PlayerBackend(Protocol):
    meta: dict
    def __enter__(self): ...
    def __exit__(self,*exc): ...
    def start(self,instructions,efforts): ...
    def refresh(self,deadline=None): ...
    def decide(self,view,deadline,log,*,reserve,image=None,contract=None): ...
    def alive(self): ...


def backend(stop,workspace,*,name=None,api_factory=None) -> PlayerBackend:
    selected=name or os.environ.get('DETROIT_PLAYER_BACKEND','subscription')
    if selected=='subscription':
        return Server(stop,workspace=workspace)
    if selected=='openai_api' and api_factory is not None:
        return api_factory(stop,workspace)
    raise Pause('未配置或未启用该玩家后端，未发送请求')

