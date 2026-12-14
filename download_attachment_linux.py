"""Linux queue protection and package-update status for Download Attachment."""
from __future__ import annotations

import os
import re
import secrets
import stat
import subprocess
from pathlib import Path

from cryptography.hazmat.primitives.ciphers.aead import AESGCM

PACKAGE_NAME = "intersos-download-attachment"


def queue_protection(directory: Path):
    key_path = directory / "queue.key"
    if directory.stat().st_uid != os.getuid() or directory.stat().st_mode & 0o077:
        raise PermissionError("The Download Attachment data directory must be private to this user.")
    try:
        fd = os.open(key_path, os.O_WRONLY | os.O_CREAT | os.O_EXCL | os.O_NOFOLLOW, 0o600)
    except FileExistsError:
        pass
    else:
        with os.fdopen(fd, "wb") as key_file:
            key_file.write(AESGCM.generate_key(bit_length=256))
            key_file.flush()
            os.fsync(key_file.fileno())
    with os.fdopen(os.open(key_path, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK), "rb") as key_file:
        info = os.fstat(key_file.fileno())
        if not stat.S_ISREG(info.st_mode) or info.st_uid != os.getuid() or info.st_mode & 0o077 or info.st_size != 32:
            raise PermissionError("The Download Attachment queue key is missing or has unsafe permissions.")
        cipher = AESGCM(key_file.read(32))

    def encrypt(data):
        nonce = secrets.token_bytes(12)
        return nonce + cipher.encrypt(nonce, data, None)

    def decrypt(data):
        return cipher.decrypt(data[:12], data[12:], None)

    return {"encrypt": encrypt, "decrypt": decrypt}


def check_for_update(version):
    status = {"enabled": True, "currentVersion": version, "available": False}
    try:
        result = subprocess.run(["apt-cache", "policy", PACKAGE_NAME], check=True, capture_output=True,
                                text=True, timeout=10, env={**os.environ, "LC_ALL": "C"})
        candidate = re.search(r"^\s*Candidate:\s+(\S+)", result.stdout, re.MULTILINE)
        if candidate is None or candidate[1] == "(none)":
            return {**status, "enabled": False, "message": "No APT update source is configured for this installation."}
        latest = candidate[1]
        comparison = subprocess.run(["dpkg", "--compare-versions", latest, "gt", version], timeout=5).returncode
        if comparison > 1:
            raise ValueError("APT returned an invalid version.")
        return {**status, "available": comparison == 0, "latestVersion": latest}
    except (OSError, subprocess.SubprocessError, ValueError):
        return {**status, "checkFailed": True, "message": "Could not check the local APT package index."}
