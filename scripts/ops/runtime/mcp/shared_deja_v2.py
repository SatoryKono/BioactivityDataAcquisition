"""Windows trust checks for the separately registered Deja v2 owner."""

from __future__ import annotations

import ctypes
import os
import re
import stat
import subprocess
import sys
from pathlib import Path
from typing import Any, cast


def check_physical(path: Path, *, directory: bool) -> None:
    """Reject aliases, nonstandard reparse points and shared file identities."""
    if not path.is_absolute() or path.resolve(strict=True) != path:
        raise ValueError("Invalid Deja v2 physical path")
    for part in (*reversed(path.parents), path):
        record = part.lstat()
        if getattr(record, "st_file_attributes", 0) & stat.FILE_ATTRIBUTE_REPARSE_POINT:
            raise ValueError("Linked Deja v2 path")
    valid = (
        stat.S_ISDIR(record.st_mode)
        if directory
        else stat.S_ISREG(record.st_mode) and record.st_nlink == 1
    )
    if not valid:
        raise ValueError("Invalid Deja v2 path type")


def validate_acl(selector: str) -> None:
    """Use the OS PowerShell and its own modules for the fixed registry ACL check."""
    if sys.platform != "win32":
        raise ValueError("Deja v2 requires Windows")
    buffer = ctypes.create_unicode_buffer(32768)
    length = cast(Any, ctypes).windll.kernel32.GetSystemDirectoryW(buffer, len(buffer))
    if not 0 < length < len(buffer):
        raise ValueError("Cannot resolve the Windows system directory")
    system = Path(buffer.value)
    powershell = system / "WindowsPowerShell/v1.0/powershell.exe"
    wrapper = Path(__file__).resolve().parents[3] / "ai/mcp/mcp_deja_wrapper.ps1"
    try:
        result = subprocess.run(
            [
                str(powershell),
                "-NoProfile",
                "-NonInteractive",
                "-File",
                str(wrapper),
                "-CheckV2Acl",
                selector,
            ],
            env={
                "SystemRoot": str(system.parent),
                "PSModulePath": str(powershell.parent / "Modules"),
            },
            cwd=system,
            stdin=subprocess.DEVNULL,
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
            timeout=20,
            check=False,
        )
    except subprocess.TimeoutExpired as error:
        raise ValueError("Deja v2 ACL verification timed out") from error
    if result.returncode:
        raise ValueError("Deja v2 registry permissions could not be verified")


def check_interpreter(python: Path) -> None:
    """Resolve LocalAppData from the OS for the approved, already running Python."""
    if sys.platform != "win32":
        raise ValueError("Deja v2 requires Windows")
    local = ctypes.create_unicode_buffer(260)
    # SHGFP_TYPE_CURRENT for the current token, CSIDL_LOCAL_APPDATA.
    if (
        cast(Any, ctypes).windll.shell32.SHGetFolderPathW(None, 0x1C, None, 0, local)
        != 0
    ):
        raise ValueError("Cannot determine the Deja v2 base Python")
    expected = Path(local.value) / "Programs/Python/Python313/python.exe"
    if python != expected:
        raise ValueError("Unexpected Deja v2 interpreter")
    check_physical(expected, directory=False)


def check_workspace(workspace: Path) -> None:
    """The nearest physical Git root in the client's inherited cwd must match."""
    cwd = Path.cwd()
    check_physical(cwd, directory=True)
    for folder in (cwd, *cwd.parents):
        if os.path.lexists(folder / ".git"):
            if folder == workspace:
                return
            break
    raise ValueError("Deja v2 requires its registered client workspace")


def check_release(
    root: Path,
    release: dict[str, Any],
    profile: dict[str, Any],
    sources: frozenset[str],
) -> None:
    """Bind the registered profile to a separately installed release and directories."""
    pins = release.get("sources")
    identities = release.get("identities")
    image = release.get("image")
    if (
        type(release.get("schema")) is not int
        or release["schema"] != 2
        or release.get("version") != "0.17.0"
        or not isinstance(pins, dict)
        or set(pins) != sources
        or pins != profile.get("sources")
        or not isinstance(image, str)
        or not re.fullmatch(r"sha256:[a-f0-9]{64}", image)
        or profile.get("image") != image
        or not isinstance(identities, dict)
        or set(identities) != {"root", "owner", "profiles"}
    ):
        raise ValueError("Invalid Deja v2 release")
    for name, path in (
        ("root", root),
        ("owner", root / "owner"),
        ("profiles", root / "profiles"),
    ):
        info = path.stat()
        if not info.st_ino or identities[name] != {
            "device": str(info.st_dev),
            "file_id": str(info.st_ino),
        }:
            raise ValueError("Deja v2 installation identity changed")
