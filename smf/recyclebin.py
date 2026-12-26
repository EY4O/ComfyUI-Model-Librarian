"""Files to the Recycle Bin (Windows) or the trash (Linux, Mac), and never a plain delete.

Windows deletes a file for good, without a word, when it can't go to the Recycle Bin: on a network drive or a USB
stick, when the bin is turned off, or when the file is bigger than the bin. It also empties the oldest files out of a
bin that gets too full. So room() works out beforehand what fits, and send() refuses the rest.
"""
from __future__ import annotations

import ctypes
import os
import re
import shutil
import sys
import time
from urllib.parse import quote

NAME = "Recycle Bin" if os.name == "nt" else "trash"


class NoBin(OSError):
    """This file can't go to the bin; nothing was done with it."""


# ---------------------------------------------------------------- Windows
def _volume(path: str) -> tuple[str, str]:
    """(the drive or folder its volume is at, the volume's name)"""
    k = ctypes.windll.kernel32
    mount, name = ctypes.create_unicode_buffer(1024), ctypes.create_unicode_buffer(64)
    if not k.GetVolumePathNameW(ctypes.c_wchar_p(os.path.abspath(path)), mount, 1024):
        raise NoBin("its drive can't be read")
    k.GetVolumeNameForVolumeMountPointW(ctypes.c_wchar_p(mount.value), name, 64)
    return mount.value, name.value


def _settings(volume: str) -> tuple[bool, int | None, int | None]:
    """(turned off, how many bytes it holds or None, the most percent of the drive an administrator allows or None), as set in Windows."""
    import winreg
    key = r"Software\Microsoft\Windows\CurrentVersion\Explorer\BitBucket"

    def read(root, sub, value):
        try:
            with winreg.OpenKey(root, sub) as k:
                return winreg.QueryValueEx(k, value)[0]
        except OSError:
            return None
    policy, percent = r"Software\Microsoft\Windows\CurrentVersion\Policies\Explorer", None
    for root in (winreg.HKEY_CURRENT_USER, winreg.HKEY_LOCAL_MACHINE):
        if read(root, policy, "NoRecycleFiles"):
            return True, None, None
        p = read(root, policy, "RecycleBinSize")
        if isinstance(p, int):
            percent = min(p, 100 if percent is None else percent)
    guid = volume[volume.find("{"):volume.find("}") + 1]
    mine = f"{key}\\Volume\\{guid}"
    mb = read(winreg.HKEY_CURRENT_USER, mine, "MaxCapacity") if guid else None
    return bool(guid and read(winreg.HKEY_CURRENT_USER, mine, "NukeOnDelete")), mb * 1024 ** 2 if isinstance(mb, int) else None, percent


class _BinInfo(ctypes.Structure):
    _fields_ = [("cbSize", ctypes.c_uint32), ("i64Size", ctypes.c_int64), ("i64NumItems", ctypes.c_int64)]


def _holds(mount: str) -> tuple[int, int]:
    """(bytes, files) in this drive's bin now."""
    info = _BinInfo(cbSize=ctypes.sizeof(_BinInfo))
    if ctypes.windll.shell32.SHQueryRecycleBinW(ctypes.c_wchar_p(mount), ctypes.byref(info)) != 0:
        return 0, 0  # (no bin on this drive yet)
    return info.i64Size, info.i64NumItems


class _FileOp(ctypes.Structure):
    _fields_ = [("hwnd", ctypes.c_void_p), ("wFunc", ctypes.c_uint), ("pFrom", ctypes.c_void_p), ("pTo", ctypes.c_void_p), ("fFlags", ctypes.c_ushort),
                ("fAnyOperationsAborted", ctypes.c_int), ("hNameMappings", ctypes.c_void_p), ("lpszProgressTitle", ctypes.c_wchar_p)]


def _shell_delete(path: str) -> int:
    """Windows' own delete with Undo. -> 0, or its error number"""
    # allow undo, no "are you sure", no progress window, no error boxes, this file alone; but do ask before deleting for good
    flags = 0x0040 | 0x0010 | 0x0004 | 0x0400 | 0x2000 | 0x4000
    src = ctypes.create_unicode_buffer(path + "\0")  # (a list of names, closed by an empty one)
    op = _FileOp(hwnd=None, wFunc=3, pFrom=ctypes.cast(src, ctypes.c_void_p), pTo=None, fFlags=flags)
    code = ctypes.windll.shell32.SHFileOperationW(ctypes.byref(op))
    return code or (1223 if op.fAnyOperationsAborted else 0)


def _windows_room(path: str) -> int:
    mount, volume = _volume(path)
    if ctypes.windll.kernel32.GetDriveTypeW(ctypes.c_wchar_p(mount)) != 3:  # DRIVE_FIXED
        raise NoBin(f"{mount} is a network drive or a removable one, which has no Recycle Bin")
    if not re.fullmatch(r"[A-Za-z]:\\", mount):
        raise NoBin(f"its drive is mounted in a folder ({mount}), where Windows may not keep what is deleted")
    off, most, percent = _settings(volume)
    if off:
        raise NoBin(f"the Recycle Bin is turned off for {mount}")
    total = shutil.disk_usage(mount).total
    if most is None:  # Windows' own default: a tenth of the first 40 GB, a twentieth of the rest
        most = min(total, 40 * 1024 ** 3) // 10 + max(0, total - 40 * 1024 ** 3) // 20
    if percent is not None:
        most = min(most, total * percent // 100)
    return max(0, most - _holds(mount)[0])


def _to_windows_bin(path: str) -> None:
    if len(path) > 259:
        raise NoBin("its path is too long for the Recycle Bin")
    mount, _v = _volume(path)
    before = _holds(mount)[1]
    code = _shell_delete(path)
    if os.path.lexists(path):
        raise NoBin("it is in use by ComfyUI or another app" if code in (0x20, 5, 0x78) else f"Windows didn't take it (error {code})")
    if _holds(mount)[1] <= before:
        raise RuntimeError("Windows deleted it without keeping it in the Recycle Bin")


# ---------------------------------------------------------------- Linux, Mac
def _trash_for(path: str) -> str:
    """The trash folder on the same drive as this file."""
    home = os.path.expanduser("~")
    mine = os.path.join(home, ".Trash") if sys.platform == "darwin" else os.path.join(os.environ.get("XDG_DATA_HOME") or os.path.join(home, ".local", "share"), "Trash")
    dev = os.stat(path).st_dev
    if os.stat(home).st_dev == dev:
        return mine
    if sys.platform == "darwin":
        raise NoBin("it is on another drive than your trash")
    top = os.path.dirname(os.path.abspath(path))
    while not os.path.ismount(top):
        top = os.path.dirname(top)
    return os.path.join(top, f".Trash-{os.getuid()}")


def _to_trash(path: str, trash: str, plain: bool = False) -> None:
    """plain: Mac's trash is one folder; elsewhere a note says where each file was (freedesktop.org's rule)."""
    files, notes = (trash, None) if plain else (os.path.join(trash, "files"), os.path.join(trash, "info"))
    try:
        for d in filter(None, (files, notes)):
            os.makedirs(d, mode=0o700, exist_ok=True)
    except OSError as ex:  # (a mounted drive whose top folder belongs to root)
        raise NoBin(f"a trash folder can't be made on its drive ({trash}: {ex.strerror or ex})") from None
    # (a trash at the top of a drive names its files from there: the drive can be mounted elsewhere next time)
    whence = os.path.relpath(path, os.path.dirname(trash)).replace(os.sep, "/") if os.path.basename(trash).startswith(".Trash-") else os.path.abspath(path)
    stem, ext = os.path.splitext(os.path.basename(path))
    for n in range(1, 10000):
        name = f"{stem}{f' {n}' if n > 1 else ''}{ext}"
        dst, note = os.path.join(files, name), os.path.join(notes, name + ".trashinfo") if notes else None
        if os.path.lexists(dst):
            continue
        if note:
            try:
                with open(note, "x", encoding="utf-8") as f:
                    f.write(f"[Trash Info]\nPath={quote(whence)}\nDeletionDate={time.strftime('%Y-%m-%dT%H:%M:%S')}\n")
            except FileExistsError:
                continue
        try:
            os.rename(path, dst)
        except OSError:
            if note:
                os.remove(note)
            raise
        return
    raise NoBin("the trash has too many files of this name")


# ----------------------------------------------------------------
def room(path: str) -> int | None:
    """How many bytes of files the bin on this file's drive still takes, None: no limit. NoBin: it takes none."""
    if os.name == "nt":
        return _windows_room(path)
    if not os.access(os.path.dirname(os.path.abspath(path)), os.W_OK):
        raise NoBin("its folder can't be written to")
    _trash_for(path)
    return None


def send(path: str) -> None:
    """One file to the bin. NoBin (it is still where it was), or RuntimeError when Windows deleted it for good after all."""
    path = os.path.abspath(path)
    if not os.path.isfile(path) or os.path.islink(path):
        raise NoBin("it isn't there any more" if not os.path.lexists(path) else "it is a link, not a file")
    path = os.path.realpath(path)  # (a folder on the way can be a link to another drive, which has its own bin)
    left = room(path)
    if left is not None and os.path.getsize(path) > left:
        raise NoBin("the Recycle Bin hasn't the room. Empty it, or make it bigger in its properties")
    try:
        os.rename(path, path)  # (changes nothing, and says at once when it is in use)
    except PermissionError:
        raise NoBin("it is in use by ComfyUI or another app") from None
    if os.name == "nt":
        _to_windows_bin(path)
    else:
        _to_trash(path, _trash_for(path), sys.platform == "darwin")
