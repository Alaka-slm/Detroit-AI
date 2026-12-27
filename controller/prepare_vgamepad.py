"""Stage a pinned vgamepad runtime without running the build or driver installer."""
import argparse
import hashlib
from pathlib import Path
import shutil
import stat
import sys
import tarfile
import tempfile

VERSION = "0.2.0"
SHA256 = "6ac247e6441e194a0277b46f6f9abc02d7995de5ed8dc495b67eddd214364a88"
FILES = (
    "__init__.py", "api.py", "win/__init__.py", "win/virtual_gamepad.py",
    "win/vigem_client.py", "win/vigem/client/x64/ViGEmClient.dll", "LICENSE",
)


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("archive", type=Path, help="official vgamepad-0.2.0.tar.gz")
    args = parser.parse_args()
    project = Path(__file__).resolve().parent.parent
    venv = project / ".venv"
    if Path(sys.prefix).resolve() != venv or venv.parent != project:
        parser.error("run only with this project's .venv Python")
    packages = venv / "Lib" / "site-packages"
    for directory in (venv, venv / "Lib", packages):
        info = directory.lstat()
        if not stat.S_ISDIR(info.st_mode) or info.st_file_attributes & stat.FILE_ATTRIBUTE_REPARSE_POINT:
            parser.error("the project virtual environment must use ordinary directories")
    destination = packages / "vgamepad"
    if destination.exists() or destination.is_symlink():
        parser.error("vgamepad already exists; refusing to overwrite it")
    with args.archive.open("rb") as raw:
        if hashlib.file_digest(raw, "sha256").hexdigest() != SHA256:
            parser.error("archive checksum mismatch")
        raw.seek(0)
        with tarfile.open(fileobj=raw, mode="r:gz") as archive:
            with tempfile.TemporaryDirectory(prefix="stage-vgamepad-", dir=packages) as temp:
                staged = Path(temp) / "vgamepad"
                for relative in FILES:
                    name = relative if relative == "LICENSE" else "vgamepad/" + relative
                    member = archive.getmember(f"vgamepad-{VERSION}/{name}")
                    if not member.isfile():
                        parser.error(f"{name} is not a regular file")
                    out = staged / relative
                    out.parent.mkdir(parents=True, exist_ok=True)
                    with archive.extractfile(member) as source, out.open("xb") as file:
                        shutil.copyfileobj(source, file)
                staged.rename(destination)
    print(f"Prepared vgamepad {VERSION} user-mode runtime. No setup.py, MSI, or driver copied.")


if __name__ == "__main__":
    main()
