"""Strict high-level protocol. Each plan belongs to one scene and observation epoch."""
from controller.actions import integer,fields,number

REQUIRED = {"safety","scene","choice","dialogue","cutscene","qte","expiry"}
OPS = set("OBSERVE LOOK_AROUND APPROACH_TARGET EXPLORE_DIRECTION INVESTIGATE INTERACT BACKTRACK WAIT REPLAN STOP".split())
TARGETS = {"guide","folio","lens"}


def validate(p,scene,epoch,wall,last):
    keys = {"scene","epoch","issued_ms","expires_ms","max_ms","steps","interrupt"}
    fields(p,keys,keys)
    integer(p["epoch"],0,2**53-1)
    integer(p["scene"],0,255)
    issued = integer(p["issued_ms"],1,2**53-1)
    expiry = integer(p["expires_ms"],issued+1,issued+15000)
    maximum = integer(p["max_ms"],50,15000)
    if (p["scene"]!=scene or p["epoch"]!=epoch or not last<issued<=wall<expiry
            or not isinstance(p["interrupt"],list) or set(p["interrupt"])!=REQUIRED):
        raise ValueError("stale plan or incomplete stop policy")
    if not isinstance(p["steps"],list) or not 1<=len(p["steps"])<=8:
        raise ValueError("expected 1–8 steps")
    for s in p["steps"]:
        fields(s,{"op","target","angle","strength","pixels","ms","authorize"},{"op"})
        op = s["op"]
        if op not in OPS:
            raise ValueError("unknown action")
        if op in ("APPROACH_TARGET","INVESTIGATE","INTERACT"):
            if s.get("target") not in TARGETS:
                raise ValueError("missing exact target")
        if op in ("INVESTIGATE","INTERACT"):
            if s.get("authorize") is not True or (op=="INTERACT")!=(s["target"]=="guide"):
                raise ValueError("explicit matching interaction required")
        if op=="EXPLORE_DIRECTION":
            number(s.get("angle"),0,360)
            number(s.get("strength"),.1,1)
            number(s.get("pixels"),2,160)
        if op=="WAIT":
            integer(s.get("ms"),1,3000)
    return min(expiry,wall+maximum)
