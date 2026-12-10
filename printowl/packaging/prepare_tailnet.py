"""Prepare printowl's private monitor from the owner's Tailscale status on stdin."""

import json
import os
from pathlib import Path
import re
import sys


def prepare(status, path):
    own_node = status.get("Self") or {}
    owner = (status.get("User") or {}).get(str(own_node.get("UserID")), {}).get("LoginName", "")
    hostname = (own_node.get("DNSName") or "").rstrip(".")
    if (status.get("BackendState") != "Running" or own_node.get("Tags") or not owner.isascii()
            or not re.fullmatch(r"[!-~]{1,254}", owner) or "," in owner
            or not re.fullmatch(r"[a-z0-9-]+\.[a-z0-9-]+\.ts\.net", hostname)):
        raise ValueError("Mac의 Tailscale에 본인 계정으로 연결되어 있는지 확인하세요.")
    config = {"owner": owner, "hostname": f"{hostname}:8443", "port": 8770}
    path.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
    try:
        with os.fdopen(os.open(path, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600), "w", encoding="utf-8") as file:
            json.dump(config, file)
            file.write("\n")
    except FileExistsError:
        if path.is_symlink() or path.stat().st_mode & 0o077 or json.loads(path.read_text(encoding="utf-8")) != config:
            raise ValueError("기존 원격 설정이 있습니다. 기존 파일을 확인하세요.") from None
    return f"https://{config['hostname']}"


def main():
    path = Path.home() / "Library" / "Application Support" / "printowl" / "remote.json"
    try:
        status = json.load(sys.stdin)
        if not isinstance(status, dict):
            raise ValueError
        print(prepare(status, path))
    except (ValueError, OSError) as error:
        print(str(error) if type(error) is ValueError and error.args else "Tailscale 상태 또는 설정 파일을 확인하세요.",
              file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
