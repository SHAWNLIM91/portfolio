"""Create a small Windows update ZIP from a locally built printowl wheel."""

import argparse
from hashlib import sha256
import json
from pathlib import Path
import re
from zipfile import ZIP_DEFLATED, ZipFile


WHEEL_NAME = re.compile(r"printowl-([0-9]{1,3}\.[0-9]{1,3}\.[0-9]{1,3})-py3-none-any\.whl")
HERE = Path(__file__).resolve().parent


def build(wheel, output_dir):
    match = WHEEL_NAME.fullmatch(wheel.name)
    if not match:
        raise ValueError("expected a platform-independent printowl wheel")
    release = match[1]
    with ZipFile(wheel) as app:
        if app.testzip() or "guardian/server.py" not in app.namelist():
            raise ValueError("the printowl wheel is invalid")
    output_dir.mkdir(parents=True, exist_ok=True)
    name = f"printowl-{release}-windows-update"
    artifact = output_dir / f"{name}.zip"
    manifest = {"release": release, "wheel": wheel.name, "sha256": sha256(wheel.read_bytes()).hexdigest()}
    with ZipFile(artifact, "w", compression=ZIP_DEFLATED) as package:
        for script in ("Update-Printowl.cmd", "Update-Printowl.ps1"):
            package.write(HERE / script, f"{name}/{script}")
        package.write(wheel, f"{name}/{wheel.name}")
        package.writestr(f"{name}/update-manifest.json", json.dumps(manifest, indent=2) + "\n")
    checksum = sha256(artifact.read_bytes()).hexdigest()
    artifact.with_suffix(".zip.sha256").write_text(f"{checksum}  {artifact.name}\n", encoding="ascii")
    return artifact


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("wheel", type=Path)
    parser.add_argument("output_dir", type=Path)
    args = parser.parse_args()
    print(build(args.wheel, args.output_dir))
