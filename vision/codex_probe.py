"""Explicit, three-image-only CLI evaluation. Never sends live frames."""
import json
import os
from pathlib import Path
import shutil
import subprocess
import time

ROOT = Path(__file__).absolute().parent.parent
OUT = ROOT/"phase4-results"


def main():
    from .samples import fixture
    import cv2
    OUT.mkdir(exist_ok=True)
    cli = shutil.which("codex")
    env = {k: v for k, v in os.environ.items()
           if k.upper() not in {"OPENAI_API_KEY", "CODEX_API_KEY", "OPENAI_BASE_URL",
                                "OPENAI_CUSTOM_HEADERS", "OPENAI_ORG_ID", "OPENAI_PROJECT_ID"}}
    login = subprocess.run([cli, "login", "status"], capture_output=True, env=env, timeout=20)
    if login.returncode or b"Logged in using ChatGPT" not in login.stdout+login.stderr:
        raise SystemExit("Verified ChatGPT login required")
    schema = {"type": "object", "additionalProperties": False,
              "properties": {"scene": {"type": "string", "enum": ["menu", "settings", "prompt", "choice"]},
                             "evidence": {"type": "string"}, "instruction": {"type": "string",
                             "enum": ["observe", "read_choices", "read_prompt"]}},
              "required": ["scene", "evidence", "instruction"]}
    (OUT/"schema.json").write_text(json.dumps(schema))
    previous = None
    for i, scene, token in [(0, "menu", "42"), (2, "prompt", "交互"), (3, "choice", "15")]:
        image = OUT/f"sample-{i}.png"
        if not cv2.imwrite(str(image), fixture(i).image):
            raise RuntimeError("cannot create dedicated synthetic fixture")
        text = ("Read the attached synthetic UI. Return scene, evidence (transcribe visible "
                "prompt or timer including numbers; for menu include English header and number), "
                "instruction (menu: observe, prompt: read_prompt, choice: read_choices). "
                "No tools or actions. Previous observation: " + json.dumps(previous, ensure_ascii=False))
        args = [cli, "exec", "--ephemeral", "--ignore-user-config", "--skip-git-repo-check",
                "--sandbox", "read-only", "--json", "--output-schema", str(OUT/"schema.json"),
                "--image", str(image), "-"]
        start = time.perf_counter()
        record = dict(sample=i, success=False, usage=None)
        try:
            p = subprocess.run(args, input=text.encode(), capture_output=True, env=env,
                               cwd=ROOT, timeout=100)
            record["returncode"] = p.returncode
            for line in p.stdout.splitlines():
                if not line.startswith(b"{"):
                    continue
                event = json.loads(line)
                if event.get("type") == "turn.completed":
                    usage = event.get("usage") or {}
                    record["usage"] = {k:v for k,v in usage.items() if "tokens" in k and isinstance(v,int)}
                item = event.get("item", {})
                if item.get("type") == "agent_message":
                    result = json.loads(item["text"])
                    previous = result
                    record["answer"] = result
                    record["success"] = (p.returncode == 0 and result["scene"] == scene
                        and token in result["evidence"] and result["instruction"] ==
                        {"menu":"observe","choice":"read_choices","prompt":"read_prompt"}[scene])
        except (ValueError, KeyError, subprocess.TimeoutExpired) as exc:
            record["failure"] = type(exc).__name__
        record["elapsed_s"] = round(time.perf_counter()-start, 3)
        print(json.dumps(record, ensure_ascii=True), flush=True)
        if record.get("returncode") != 0:
            break


if __name__ == "__main__":
    main()
