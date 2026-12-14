"""Assemble a clean first-install folder for Windows x64 from this checkout."""

import argparse
from hashlib import sha256
from io import BytesIO
from pathlib import Path
import runpy
from tempfile import TemporaryDirectory
from urllib.request import urlopen
from zipfile import ZipFile


ROOT = Path(__file__).resolve().parents[2]
# https://www.python.org/downloads/release/python-3149/ · Windows embeddable x64
RUNTIME_URL = "https://www.python.org/ftp/python/3.14.9/python-3.14.9-embed-amd64.zip"
RUNTIME_SHA256 = "3c01d7cfc666f746a6f064f60fb2156ab0ec464d3d738ab796371a46a9bb24a2"
SCRIPTS = ("Install-Printowl.cmd", "Install-Printowl.ps1", "run_printowl.py")


def build(runtime, destination):
    if sha256(runtime).hexdigest() != RUNTIME_SHA256:
        raise ValueError("Unexpected Python runtime. Check the official Windows x64 ZIP and SHA-256.")
    if destination.exists() or destination.is_symlink():
        raise FileExistsError(f"{destination} already exists. Choose a new --output-dir.")
    manifest = runpy.run_path(str(ROOT / "packaging" / "export_source.py"))
    destination.parent.mkdir(parents=True, exist_ok=True)
    with TemporaryDirectory(dir=destination.parent) as scratch:
        bundle = Path(scratch) / "printowl-windows"
        # Only the verified python.org runtime is extracted. Keep its license.
        with ZipFile(BytesIO(runtime)) as archive:
            archive.extractall(bundle / "runtime")
        (bundle / "runtime/python314._pth").write_bytes(b"python314.zip\r\n.\r\n..\\app\r\n")
        for name in manifest["PUBLIC_FILES"]:
            if name.startswith("guardian/") or name == "print_guardian.py":
                target = bundle / "app" / name
            elif name in {"packaging/windows/" + script for script in SCRIPTS}:
                target = bundle / Path(name).name
            else:
                continue
            source = ROOT / name
            if source.resolve() != source or not source.is_file():
                raise ValueError(f"Invalid install input: {name}")
            target.parent.mkdir(parents=True, exist_ok=True)
            target.write_bytes(source.read_bytes())
        for name in (*SCRIPTS, "runtime/python.exe", "runtime/python314.zip", "app/guardian/remote_dashboard.py"):
            if not (bundle / name).is_file():
                raise ValueError(f"Missing install input: {name}")
        bundle.rename(destination)
    return destination


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--runtime", type=Path, help="Use a previously downloaded official embeddable ZIP")
    parser.add_argument("--output-dir", type=Path, default=ROOT / "dist" / "printowl-windows")
    args = parser.parse_args()
    try:
        if args.runtime:
            data = args.runtime.read_bytes()
        else:
            with urlopen(RUNTIME_URL, timeout=60) as response:
                data = response.read(20 * 1024 * 1024)
        print(build(data, args.output_dir))
    except (OSError, ValueError) as error:
        parser.exit(1, f"{error}\n")
