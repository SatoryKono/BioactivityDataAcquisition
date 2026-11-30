"""Read the Windows TCP owner PID tables without third-party imports."""

from __future__ import annotations

import ctypes
import socket
import struct
import sys
from dataclasses import dataclass
from functools import cache
from typing import Any

LISTEN = 2
ESTABLISHED = 5
_WINDOWS = sys.platform == "win32"
_IPV4, _IPV6 = 2, 23
_OWNER_PID_ALL = 5
_ERROR_INSUFFICIENT_BUFFER = 122
_LOAD_LIBRARY_SEARCH_SYSTEM32 = 0x800
_MAX_TABLE_BYTES = 16 * 1024 * 1024
_TABLE_HEADER = struct.Struct("<I")
# The structures contain DWORDs and byte arrays with 4-byte alignment on Windows.
_TCP4_ROW = struct.Struct("<I4sI4sII")
_TCP6_ROW = struct.Struct("<16sII16sIIII")


@dataclass(frozen=True)
class TcpOwnerRow:
    local: tuple[str, int]
    remote: tuple[str, int]
    state: int
    pid: int


@cache
def _tcp_api() -> Any:
    library = ctypes.WinDLL("iphlpapi.dll", winmode=_LOAD_LIBRARY_SEARCH_SYSTEM32)
    get_table = library.GetExtendedTcpTable
    get_table.argtypes = (
        ctypes.c_void_p,
        ctypes.POINTER(ctypes.c_uint32),
        ctypes.c_int,
        ctypes.c_uint32,
        ctypes.c_int,
        ctypes.c_uint32,
    )
    get_table.restype = ctypes.c_uint32
    return get_table


def _read_table(get_table: Any, family: int) -> bytes:
    size = ctypes.c_uint32()
    buffer = None
    for _ in range(4):
        result = get_table(buffer, ctypes.byref(size), False, family, _OWNER_PID_ALL, 0)
        if (
            result == 0
            and buffer is not None
            and _TABLE_HEADER.size <= size.value <= len(buffer)
        ):
            return buffer.raw[: size.value]
        if (
            result != _ERROR_INSUFFICIENT_BUFFER
            or not _TABLE_HEADER.size <= size.value <= _MAX_TABLE_BYTES
        ):
            raise OSError("Cannot read a bounded Windows TCP owner table")
        buffer = ctypes.create_string_buffer(size.value)
    raise OSError("Windows TCP owner table changed during collection")


def _decode_rows(data: bytes, family: int, port: int) -> list[TcpOwnerRow]:
    if len(data) < _TABLE_HEADER.size:
        raise OSError("Truncated Windows TCP owner table")
    (count,) = _TABLE_HEADER.unpack_from(data)
    row_layout = _TCP4_ROW if family == _IPV4 else _TCP6_ROW
    socket_family = socket.AF_INET if family == _IPV4 else socket.AF_INET6
    end = _TABLE_HEADER.size + count * row_layout.size
    if end > len(data):
        raise OSError("Truncated Windows TCP owner rows")

    rows = []
    for fields in row_layout.iter_unpack(memoryview(data)[_TABLE_HEADER.size : end]):
        if family == _IPV4:
            state, local, local_port, remote, remote_port, pid = fields
        else:
            local, _, local_port, remote, _, remote_port, state, pid = fields
        if (
            state not in {LISTEN, ESTABLISHED}
            or socket.ntohs(local_port & 0xFFFF) != port
        ):
            continue
        rows.append(
            TcpOwnerRow(
                (socket.inet_ntop(socket_family, local), port),
                (
                    socket.inet_ntop(socket_family, remote),
                    socket.ntohs(remote_port & 0xFFFF),
                ),
                state,
                pid,
            )
        )
    return rows


def tcp_owner_rows(port: int) -> list[TcpOwnerRow]:
    """Return listening and established rows for the port from both address families."""
    if not _WINDOWS:
        raise OSError(
            "Windows TCP owner verification requires a native Windows process"
        )
    get_table = _tcp_api()
    return [
        row
        for family in (_IPV4, _IPV6)
        for row in _decode_rows(_read_table(get_table, family), family, port)
    ]
