"""One explicit ChatGPT-subscription CLI validation on original synthetic context."""
import argparse
import json
import os
import shutil
import subprocess
import threading
import time
from pathlib import Path

from .protocol import SCHEMA, prompt, validate

OUT = Path("phase7-results")


def subscription_environment():
    env = {k:v for k,v in os.environ.items() if k.upper() not in {
        "OPENAI_API_KEY", "CODEX_API_KEY", "OPENAI_BASE_URL", "OPENAI_CUSTOM_HEADERS",
        "OPENAI_ORG_ID", "OPENAI_PROJECT_ID", "CODEX_API_BASE_URL"}}
    cli = shutil.which("codex")
    if not cli:
        raise RuntimeError("Codex CLI unavailable")
    auth = subprocess.run([cli,"login","status"], capture_output=True, env=env, timeout=15,
                          creationflags=getattr(subprocess,"CREATE_NO_WINDOW",0))
    if auth.returncode or b"Logged in using ChatGPT" not in auth.stdout + auth.stderr:
        raise RuntimeError("ChatGPT subscription login could not be verified")
    return cli, env


def call(args, env, text, timeout):
    status = {}
    try:
        process = subprocess.run(args, input=text.encode(), capture_output=True, env=env, timeout=timeout)
        messages = []
        for line in process.stdout.splitlines():
            try:
                event = json.loads(line)
            except ValueError:
                continue
            if event.get("type") == "turn.completed":
                status["usage"] = event.get("usage")
            if event.get("item", {}).get("type") == "agent_message":
                messages.append(event["item"]["text"])
        status["code"] = process.returncode
        if process.returncode or not messages:
            status["result"] = "request failed"
        else:
            status["response"] = validate(json.loads(messages[-1]))
            status["result"] = "valid"
    except (ValueError, subprocess.TimeoutExpired) as error:
        status["result"] = type(error).__name__
    return status


class SubscriptionClient:
    """One in-flight request. A finite, caller-supplied budget; no retries."""
    def __init__(self, effort="none", budget=1):
        if effort not in ("none", "low") or type(budget) is not int or budget < 1:
            raise ValueError("invalid subscription configuration")
        self.cli, self.env = subscription_environment()
        self.effort = effort
        self.remaining = budget
        self.lock = threading.Lock()
        self.schema = OUT / "response-schema.json"
        OUT.mkdir(exist_ok=True)
        self.schema.write_text(json.dumps(SCHEMA, ensure_ascii=False), encoding="utf8")

    def request(self, text, timeout=45):
        if not isinstance(text, str) or not 0 < len(text) <= 18000 or not .2 <= timeout <= 45:
            raise ValueError("invalid request")
        if not self.lock.acquire(blocking=False):
            raise RuntimeError("a subscription request is already in flight")
        try:
            if self.remaining <= 0:
                raise RuntimeError("local subscription call budget exhausted")
            self.remaining -= 1
            args = [self.cli,"exec","--ephemeral","--ignore-user-config","--skip-git-repo-check",
                    "--sandbox","read-only","--json","-m","gpt-6.1-terra",
                    "-c",f'model_reasoning_effort="{self.effort}"',
                    "--output-schema",str(self.schema),"-"]
            start = time.perf_counter()
            status = call(args, self.env, text, timeout)
            status.update(origin="authenticated Codex CLI", requested_model="gpt-6.1-terra",
                          effort=self.effort, elapsed_s=round(time.perf_counter() - start, 3))
            return status
        finally:
            self.lock.release()


def run(effort):
    text = prompt({"scene":"原创灯塔档案馆", "goal":"查清便签来自何处",
                   "visible":["门牌与便签的号码相同"], "ui":"exploration"},
                  {"entries":[{"kind":"fact","source":"模拟观察","text":"值班员说钥匙由她保管"}]},
                  "发现纸条。请返回 OBSERVE 或 WAIT。不要使用工具。")
    status = SubscriptionClient(effort).request(text)
    (OUT / "subscription-probe.json").write_text(json.dumps(status, ensure_ascii=False, indent=2), encoding="utf8")
    print(json.dumps({k:v for k,v in status.items() if k != "response"}, ensure_ascii=True))


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("--effort", choices=("none", "low"), default="none")
    run(parser.parse_args().effort)
