"""Bounded subscription CLI experiment on synthetic images."""
import json, os, shutil, subprocess, time
from pathlib import Path
import cv2
from .samples import fixture

OUT = Path("phase4-results")
def main():
    OUT.mkdir(exist_ok=True)
    image = fixture(3,1920).image
    cv2.imwrite(str(OUT/"latency-full.png"), image)
    cv2.imwrite(str(OUT/"latency-roi.png"), image[100:800,400:1500])
    env = {k:v for k,v in os.environ.items() if k.upper() not in
           {"OPENAI_API_KEY","CODEX_API_KEY","OPENAI_BASE_URL","OPENAI_CUSTOM_HEADERS","OPENAI_ORG_ID","OPENAI_PROJECT_ID"}}
    cli = shutil.which("codex")
    auth = subprocess.run([cli,"login","status"],capture_output=True,env=env,timeout=20)
    if auth.returncode or b"Logged in using ChatGPT" not in auth.stdout+auth.stderr:
        raise SystemExit("ChatGPT login not verified")
    schema = {"type":"object","additionalProperties":False,"properties":{
      "action":{"type":"string"},"commentary":{"type":"string"},
      "goal":{"type":"string"},"observe":{"type":"boolean"}},
      "required":["action","commentary","goal","observe"]}
    (OUT/"latency-schema.json").write_text(json.dumps(schema))
    for mode,effort in [("full","low"),("roi","low"),("text","low"),("text","none")]:
        prompt = "这是虚构的练习画面。请只返回简短JSON，包含action、commentary（中文）、goal、observe。不要使用工具。目标：了解情况。"
        if mode=="text":
            prompt += " 当前场景：限时对话。可选项：询问路线、原地等待。剩余15秒。"
        args=[cli,"exec","--ephemeral","--ignore-user-config","--skip-git-repo-check",
              "--sandbox","read-only","--json","-m","gpt-6.1-terra",
              "-c",f'model_reasoning_effort="{effort}"',"--output-schema",str(OUT/"latency-schema.json")]
        if mode!="text": args += ["--image",str(OUT/f"latency-{mode}.png")]
        args += ["-"]
        t=time.perf_counter()
        try:
            p=subprocess.run(args,input=prompt.encode(),capture_output=True,env=env,timeout=100)
            elapsed=time.perf_counter()-t
            events=[]
            for line in p.stdout.splitlines():
                try: events.append(json.loads(line))
                except ValueError: pass
            answers=[e.get("item",{}).get("text") for e in events if e.get("item",{}).get("type")=="agent_message"]
            start=next((e for e in events if e.get("type")=="thread.started"),{})
            usage=next((e.get("usage") for e in events if e.get("type")=="turn.completed"),None)
            answer=json.loads(answers[-1]) if answers else None
            result=dict(mode=mode,requested_model="gpt-6.1-terra",effort=effort,elapsed_s=round(elapsed,3),
                        code=p.returncode,success=bool(answer and p.returncode==0),answer=answer,usage=usage,
                        thread_keys=list(start),error=p.stderr.decode(errors="replace")[-600:] if p.returncode else "")
        except subprocess.TimeoutExpired:
            result=dict(mode=mode,effort=effort,success=False,error="timeout",elapsed_s=100)
        with (OUT/"latency.jsonl").open("a",encoding="utf8") as f: f.write(json.dumps(result,ensure_ascii=False)+"\n")
        print(json.dumps(result,ensure_ascii=True),flush=True)
        if not result["success"] and mode=="full": break
if __name__=="__main__": main()
