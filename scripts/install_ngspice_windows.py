"""Install the official ngspice Windows build where the camera backend finds it.

Run from the repository root after ``pip install -r requirements.txt``:

    python scripts/install_ngspice_windows.py

The official packages need three corrections, all applied here:

* the shared-library package omits sndfile.dll and samplerate.dll, which
  ngspice.dll imports, so they are copied from the program package;
* each spinit loads code models from a hardcoded C:/Spice64 path, which is
  replaced by the actual install location;
* the program package's spinit selects ASCII raw output, which is switched
  back to the binary default.

The backend (camera/simulation/backend.py) looks in NGSPICE_HOME, by default
%LOCALAPPDATA%\\Programs\\ngspice, so no PATH change is needed.
"""

import argparse
import ctypes
import hashlib
import os
from pathlib import Path
import shutil
import subprocess
import sys
import urllib.request

URL = "https://downloads.sourceforge.net/project/ngspice/ng-spice-rework/{version}/{name}"
# SHA-256 of the archives the project was validated with.
KNOWN = {
    "ngspice-47_64.7z": "59225971bd68cdd1199443649aa4615a9e6d684933f205ab49006a3942518f5a",
    "ngspice-47_dll_64.7z": "5bf5eec7db989f74849cdb32f7df62693f4f149cceeebcbd222eb35c2bb821eb",
}


def default_home() -> Path:
    # Keep in step with camera.simulation.backend.windows_home.
    default = Path(os.environ.get("LOCALAPPDATA", "~")) / "Programs" / "ngspice"
    return Path(os.environ.get("NGSPICE_HOME", default)).expanduser()


def fetch(version: str, name: str, downloads: Path) -> Path:
    target = downloads / name
    if not target.exists():
        print(f"Downloading {name}")
        partial = target.with_suffix(".part")
        with urllib.request.urlopen(URL.format(version=version, name=name)) as r:
            with partial.open("wb") as out:
                shutil.copyfileobj(r, out)
        partial.replace(target)
    digest = hashlib.sha256(target.read_bytes()).hexdigest()
    if name in KNOWN and digest != KNOWN[name]:
        target.unlink()
        raise SystemExit(f"{name}: SHA-256 {digest} does not match the known archive")
    if name not in KNOWN:
        print(f"{name}: no known checksum for this version, SHA-256 {digest}")
    return target


def patch_spinit(spinit: Path, lib: Path) -> None:
    text = spinit.read_text()
    location = lib.as_posix()
    for prefix in ("C:/Spice64/lib/ngspice", "../lib/ngspice"):
        text = text.replace(f" {prefix}/", f" {location}/")
    text = text.replace("\nset filetype=ascii", "\n*set filetype=ascii")
    spinit.write_text(text)


def verify(home: Path) -> None:
    program = home / "Spice64" / "bin" / "ngspice_con.exe"
    version = subprocess.run([program, "-v"], capture_output=True, text=True)
    line = next((l for l in version.stdout.splitlines() if "ngspice-" in l), "")
    if version.returncode or not line:
        raise SystemExit(f"{program} did not run:\n{version.stdout}{version.stderr}")
    dlls = home / "Spice64_dll" / "dll-vs"
    with os.add_dll_directory(str(dlls)):
        ctypes.CDLL(str(dlls / "ngspice.dll"))
    print(f"Verified {line.strip(' *')} and its shared library")


def main():
    p = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    p.add_argument("--version", default="47", help="ngspice release (default 47)")
    p.add_argument("--home", type=Path, default=default_home())
    args = p.parse_args()
    if os.name != "nt":
        raise SystemExit("This installer is for Windows. See the README for macOS and Linux.")
    try:
        import py7zr
    except ImportError:
        raise SystemExit("Install py7zr first: python -m pip install -r requirements.txt")

    home = args.home.resolve()
    downloads = home / "downloads"
    downloads.mkdir(parents=True, exist_ok=True)
    archives = [
        fetch(args.version, f"ngspice-{args.version}_64.7z", downloads),
        fetch(args.version, f"ngspice-{args.version}_dll_64.7z", downloads),
    ]
    for folder in ("Spice64", "Spice64_dll"):
        if (home / folder).exists():
            shutil.rmtree(home / folder)
    for archive in archives:
        with py7zr.SevenZipFile(archive) as z:
            z.extractall(home)

    program, library = home / "Spice64", home / "Spice64_dll"
    for dll in (program / "bin").glob("*.dll"):
        if not (library / "dll-vs" / dll.name).exists():
            shutil.copy2(dll, library / "dll-vs")
    for root in (program, library):
        patch_spinit(root / "share" / "ngspice" / "scripts" / "spinit", root / "lib" / "ngspice")
    verify(home)
    print(f"Installed ngspice {args.version} in {home}")
    if home != default_home().resolve():
        print(f"Set NGSPICE_HOME={home} so the camera backend finds this install.")


if __name__ == "__main__":
    sys.exit(main())
