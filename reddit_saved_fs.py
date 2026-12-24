"""Atomic writes, exclusive moves, and macOS creation-time preservation."""

import ctypes
import errno
import os
from pathlib import Path
import shutil
import struct
import tempfile


_ATTR_BIT_MAP_COUNT = 5
_ATTR_CMN_CRTIME = 0x00000200
_RENAME_EXCL = 4


class _AttrList(ctypes.Structure):
    _fields_ = [
        ("bitmapcount", ctypes.c_uint16), ("reserved", ctypes.c_uint16),
        ("commonattr", ctypes.c_uint32), ("volattr", ctypes.c_uint32),
        ("dirattr", ctypes.c_uint32), ("fileattr", ctypes.c_uint32),
        ("forkattr", ctypes.c_uint32),
    ]


class _Timespec(ctypes.Structure):
    _fields_ = [("tv_sec", ctypes.c_long), ("tv_nsec", ctypes.c_long)]


def atomic_write(path, content, mode=None):
    """Write bytes or UTF-8 text via a sibling temp file, fsync, and atomic replace."""
    data = content.encode("utf-8") if isinstance(content, str) else content
    with tempfile.NamedTemporaryFile(dir=path.parent, prefix=f".{path.name}-", delete=False) as temporary:
        temporary.write(data)
        temporary.flush()
        os.fsync(temporary.fileno())
        replacement = Path(temporary.name)
    try:
        if mode is not None:
            replacement.chmod(mode)
        replacement.replace(path)
    finally:
        replacement.unlink(missing_ok=True)


def rename_exclusive(source, destination):
    """Atomically rename source to destination on macOS without overwriting an existing entry."""
    rename = ctypes.CDLL(None, use_errno=True).renamex_np
    rename.argtypes = (ctypes.c_char_p, ctypes.c_char_p, ctypes.c_uint)
    rename.restype = ctypes.c_int
    if rename(os.fsencode(source), os.fsencode(destination), _RENAME_EXCL) != 0:
        error = ctypes.get_errno()
        raise OSError(error, os.strerror(error), str(destination))


def get_creation_timespec(path):
    """Read exact (tv_sec, tv_nsec) creation time via macOS getattrlist."""
    attributes = _AttrList(_ATTR_BIT_MAP_COUNT, 0, _ATTR_CMN_CRTIME, 0, 0, 0, 0)
    buffer = ctypes.create_string_buffer(20)  # uint32 length + int64 tv_sec + int64 tv_nsec
    getattrlist = ctypes.CDLL(None, use_errno=True).getattrlist
    getattrlist.argtypes = (
        ctypes.c_char_p, ctypes.POINTER(_AttrList), ctypes.c_void_p, ctypes.c_size_t, ctypes.c_ulong,
    )
    getattrlist.restype = ctypes.c_int
    if getattrlist(os.fsencode(path), ctypes.byref(attributes), buffer, len(buffer), 0) != 0:
        error = ctypes.get_errno()
        raise OSError(error, os.strerror(error), str(path))
    length, tv_sec, tv_nsec = struct.unpack("=Iqq", buffer.raw)
    if length < 20:
        raise OSError(f"Incomplete creation time metadata: {path}")
    return tv_sec, tv_nsec


def preserve_creation_time(source, destination, tolerance_seconds=1.0):
    """Copy macOS creation time from source to destination via setattrlist."""
    src_sec, src_nsec = get_creation_timespec(source)
    dst_sec, dst_nsec = get_creation_timespec(destination)
    if (dst_sec, dst_nsec) == (src_sec, src_nsec):
        return
    attributes = _AttrList(_ATTR_BIT_MAP_COUNT, 0, _ATTR_CMN_CRTIME, 0, 0, 0, 0)
    timestamp = _Timespec(src_sec, src_nsec)
    setattrlist = ctypes.CDLL(None, use_errno=True).setattrlist
    setattrlist.argtypes = (
        ctypes.c_char_p, ctypes.POINTER(_AttrList), ctypes.c_void_p, ctypes.c_size_t, ctypes.c_ulong,
    )
    setattrlist.restype = ctypes.c_int
    if setattrlist(os.fsencode(destination), ctypes.byref(attributes), ctypes.byref(timestamp), ctypes.sizeof(timestamp), 0) != 0:
        error = ctypes.get_errno()
        raise OSError(error, os.strerror(error), str(destination))
    new_sec, new_nsec = get_creation_timespec(destination)
    delta = abs((new_sec - src_sec) + (new_nsec - src_nsec) / 1_000_000_000)
    if delta > tolerance_seconds:
        raise OSError(f"Unable to preserve creation date: {destination}")


def move_exclusive(source, destination):
    """Atomically move source to destination without overwriting, falling back across volumes."""
    try:
        rename_exclusive(source, destination)
    except OSError as error:
        if error.errno != errno.EXDEV:
            raise
        # Across volumes, publish the completed copy before removing the source.
        with tempfile.NamedTemporaryFile(dir=destination.parent, prefix=".reddit-move-", delete=False) as file:
            staging = Path(file.name)
        try:
            shutil.copy2(source, staging)
            preserve_creation_time(source, staging)
            rename_exclusive(staging, destination)
            source.unlink()
        finally:
            staging.unlink(missing_ok=True)
