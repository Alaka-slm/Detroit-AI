"""Download and verify public Qwen CustomVoice snapshots without authentication."""
import argparse
import hashlib
import json
from pathlib import Path
import subprocess
import urllib.request

ROOT = Path("phase7-tts-results/models")
HOST = "https://huggingface.co"


def sha256(path):
    digest = hashlib.sha256()
    with path.open("rb") as source:
        for chunk in iter(lambda: source.read(1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest()


def api(path):
    request = urllib.request.Request(HOST + path, headers={"User-Agent": "Detroit-AI-TTS-lab"})
    with urllib.request.urlopen(request, timeout=25) as response:
        return json.load(response)


def download(size):
    name = f"Qwen3-TTS-12Hz-{size}-CustomVoice"
    repo = f"Qwen/{name}"
    revision = api(f"/api/models/{repo}")["sha"]
    entries = api(f"/api/models/{repo}/tree/{revision}?recursive=true")
    entries = [e for e in entries if e["type"] == "file" and (
        Path(e["path"]).suffix in (".json", ".safetensors", ".txt", ".md")
        or e["path"] == "LICENSE")]
    root = ROOT / name
    manifest = []
    for entry in sorted(entries, key=lambda item: item["size"]):
        relative = Path(entry["path"])
        destination = root / relative
        if not destination.resolve().is_relative_to(root.resolve()):
            raise ValueError("invalid checkpoint file path")
        destination.parent.mkdir(parents=True, exist_ok=True)
        expected = entry.get("lfs", {}).get("oid")
        valid = (destination.is_file() and destination.stat().st_size == entry["size"]
                 and (not expected or sha256(destination) == expected))
        if not valid:
            temporary = destination.with_suffix(destination.suffix + ".part")
            url = f"{HOST}/{repo}/resolve/{revision}/{relative.as_posix()}"
            print(f"Downloading {relative.as_posix()} ({entry['size']} bytes)", flush=True)
            subprocess.run(["curl.exe", "-q", "--proto", "=https", "--proto-redir", "=https",
                            "-fLsS", "--retry", "2", "--max-time", "900", "-o",
                            str(temporary), url], check=True)
            if temporary.stat().st_size != entry["size"] or (expected and sha256(temporary) != expected):
                raise ValueError(f"file integrity check failed: {relative}")
            temporary.replace(destination)
        manifest.append(dict(path=relative.as_posix(), size=entry["size"], sha256=sha256(destination),
                             publisher_lfs_sha256=expected))
    if not (root / "model.safetensors").is_file() and not list(root.glob("model-*.safetensors")):
        raise ValueError("missing model weights")
    (root / "manifest.json").write_text(json.dumps(dict(repo=repo, revision=revision, files=manifest),
                                                  indent=2), encoding="utf8")
    print(f"{repo} @ {revision}: {sum(row['size'] for row in manifest)} bytes", flush=True)


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("size", choices=("0.6B", "1.7B"))
    download(parser.parse_args().size)
