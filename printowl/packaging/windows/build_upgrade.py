"""Create a small Windows update ZIP from a locally built printowl wheel."""

import argparse
from hashlib import sha256
import json
from pathlib import Path
import re
import subprocess
from tempfile import TemporaryDirectory
from zipfile import ZIP_DEFLATED, ZipFile


WHEEL_NAME = re.compile(r"printowl-([0-9]{1,3}\.[0-9]{1,3}\.[0-9]{1,3})-py3-none-any\.whl")
HERE = Path(__file__).resolve().parent
PUSH_ARCHIVE = "printowl-push-cp314-win_amd64.zip"
PUSH_MODULES = (
    "anyio", "certifi", "cffi", "cryptography", "h11", "h2", "hpack", "httpcore",
    "httpx", "hyperframe", "idna", "pycparser", "typing_extensions",
)
PUSH_FILES = {
    "_cffi_backend.cp314-win_amd64.pyd", "cryptography/hazmat/bindings/_rust.pyd", "typing_extensions.py",
}
PUSH_DIST = re.compile(rf"(?:{'|'.join(PUSH_MODULES)})-[0-9.]+\.dist-info")


def build_push_archive(scratch):
    target = scratch / "push"
    subprocess.run([
        "uv", "--no-config", "pip", "install", "--python-version", "3.14.9",
        "--python-platform", "x86_64-pc-windows-msvc", "--target", str(target),
        "--default-index", "https://pypi.org/simple", "--only-binary", ":all:",
        "--require-hashes", "-r", str(HERE / "push-requirements.txt"),
        "-r", str(HERE / "ble-requirements.txt"),
    ], check=True)
    if not all((target / name).is_file() for name in PUSH_FILES | {"winrt/_winrt.cp314-win_amd64.pyd", "bleak/__init__.py"}):
        raise ValueError("the push payload does not match Windows CPython 3.14 x64")
    archive = scratch / PUSH_ARCHIVE
    with ZipFile(archive, "w", compression=ZIP_DEFLATED) as payload:
        for path in sorted(target.rglob("*")):
            name = path.relative_to(target).as_posix()
            root = name.split("/", 1)[0]
            if path.is_file() and (
                name in PUSH_FILES or root in PUSH_MODULES or PUSH_DIST.fullmatch(root)
                or (root in {"bleak", "winrt"} and path.suffix in {".py", ".pyi", ".typed", ".pywinrt", ".pyd"})
                or (root.startswith(("winrt_", "bleak-")) and root.endswith(".dist-info")
                    and path.name in {"METADATA", "LICENSE", "LICENSE.txt", "WHEEL"})
            ):
                payload.write(path, name)
    return archive


def build_vision(scratch, weights):
    if sha256(weights.read_bytes()).hexdigest() != "0a6ebd8e30dbf6a450c50f9c0a5406f04ba7eb1c99fd5996e888c78bb383b9aa":
        raise ValueError("wrong Obico model")
    target = scratch / "fast"
    subprocess.run(["uv", "--no-config", "pip", "install", "--python-version", "3.14.9",
                    "--python-platform", "x86_64-pc-windows-msvc", "--target", str(target),
                    "--default-index", "https://pypi.org/simple", "--only-binary", ":all:",
                    "--require-hashes", "-r", str(HERE / "fast-requirements.txt")], check=True)
    archive = scratch / "vision.zip"
    with ZipFile(archive, "w", compression=ZIP_DEFLATED, compresslevel=2) as z:
        z.write(weights, "obico.onnx")
        for f in sorted(target.rglob("*")):
            name = f.relative_to(target).as_posix()
            if not f.is_file() or not name.startswith(("numpy/", "numpy.libs/", "cv2/", "numpy-", "opencv_python_headless-")):
                continue
            if f.suffix in (".py", ".pyd", ".dll") or "LICENSE" in f.name:
                if "/tests/" not in name and re.fullmatch(r"[A-Za-z0-9_.\-/]+", name):
                    z.write(f, name)
    return archive


def build(wheel, output_dir, *, include_push=False, weights=None):
    match = WHEEL_NAME.fullmatch(wheel.name)
    if not match:
        raise ValueError("expected a platform-independent printowl wheel")
    release = match[1]
    with ZipFile(wheel) as app:
        if app.testzip() or "guardian/server.py" not in app.namelist():
            raise ValueError("the printowl wheel is invalid")
    output_dir.mkdir(parents=True, exist_ok=True)
    name = f"printowl-{release}-windows-update" + ("-push" if include_push else "")
    artifact = output_dir / f"{name}.zip"
    manifest = {"release": release, "wheel": wheel.name, "sha256": sha256(wheel.read_bytes()).hexdigest()}
    with TemporaryDirectory(prefix="printowl-windows-update-") as temporary:
        push = build_push_archive(Path(temporary)) if include_push else None
        with ZipFile(artifact, "w", compression=ZIP_DEFLATED) as package:
            for script in ("Update-Printowl.cmd", "Update-Printowl.ps1"):
                package.write(HERE / script, f"{name}/{script}")
            package.write(wheel, f"{name}/{wheel.name}")
            if weights:
                vision = build_vision(Path(temporary), weights)
                manifest["vision_sha256"] = sha256(vision.read_bytes()).hexdigest()
                package.write(vision, f"{name}/vision.zip", compress_type=0)
            if push is not None:
                manifest["push_sha256"] = sha256(push.read_bytes()).hexdigest()
                package.write(push, f"{name}/{PUSH_ARCHIVE}")
            package.writestr(f"{name}/update-manifest.json", json.dumps(manifest, indent=2) + "\n")
    checksum = sha256(artifact.read_bytes()).hexdigest()
    artifact.with_suffix(".zip.sha256").write_text(f"{checksum}  {artifact.name}\n", encoding="ascii")
    return artifact


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("wheel", type=Path)
    parser.add_argument("output_dir", type=Path)
    parser.add_argument("--weights", type=Path)
    parser.add_argument("--include-push", action="store_true", help="include optional APNs libraries for Windows x64")
    args = parser.parse_args()
    print(build(args.wheel, args.output_dir, include_push=args.include_push, weights=args.weights))
