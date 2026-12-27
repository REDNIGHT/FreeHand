"""Recycle a managed Hg Share without allowing the Windows Shell to delete it permanently."""
from __future__ import annotations

import ctypes as ct
from ctypes import POINTER, byref, c_int, c_void_p, cast
from pathlib import Path
from uuid import UUID


_CLSID_FILE_OPERATION = UUID('3ad05575-8857-4850-9277-11b85bdb8e09').bytes_le
_FILE_OPERATION = UUID('947aab5f-0a5c-4c13-b4d6-4bf7836fc9f8').bytes_le
_SHELL_ITEM = UUID('43826d1e-e718-42ee-bc55-a1e261c37bfe').bytes_le
_PROGRESS_SINK = UUID('04b0f1a7-9490-44bc-96e1-4296a31252e2').bytes_le
_UNKNOWN = UUID('00000000-0000-0000-c000-000000000046').bytes_le


def _progress_sink():
    # IFileOperationProgressSink lives until PerformOperations and the operation's final Release return.
    refs = 1

    def add_ref(this):
        nonlocal refs
        refs += 1
        return refs

    def release(this):
        nonlocal refs
        refs -= 1
        return refs

    def query(this, iid, out):
        if ct.string_at(iid, 16) not in (_UNKNOWN, _PROGRESS_SINK):
            out[0] = None
            return 0x80004002  # E_NOINTERFACE
        out[0] = this
        add_ref(this)
        return 0

    def pre_delete(this, flags, item):
        # Refuse a permanent delete, including a retry when the Recycle Bin cannot take the folder.
        return 0 if flags & 0x80 else 0x80004004  # TSF_DELETE_RECYCLE_IF_POSSIBLE or E_ABORT

    def callback(fn, *args):
        return ct.WINFUNCTYPE(c_int, c_void_p, *args)(fn)

    def ok(n):
        return callback(lambda *_: 0, *([c_void_p] * n))

    methods = [callback(query, c_void_p, POINTER(c_void_p)), callback(add_ref), callback(release),
               ok(0), ok(1), ok(3), ok(5), ok(4), ok(6), ok(4), ok(6),  # Start/Finish, Rename, Move, Copy
               callback(pre_delete, ct.c_uint, c_void_p), ok(4),  # Pre/PostDeleteItem
               ok(3), ok(7), ok(2), ok(0), ok(0), ok(0)]  # NewItem, UpdateProgress, timers
    table = (c_void_p * len(methods))(*(cast(fn, c_void_p) for fn in methods))
    return ct.pointer(cast(table, POINTER(c_void_p)))


def _call(obj, slot, *args):
    table = cast(obj, POINTER(POINTER(c_void_p))).contents
    method = ct.WINFUNCTYPE(c_int, c_void_p, *(c_void_p for _ in args))(table[slot])
    result = method(obj, *args)
    if result < 0:
        raise OSError(f'Windows Shell operation failed: 0x{result & 0xffffffff:08x}')


def recycle(target: Path) -> None:
    ole = ct.OleDLL('ole32')
    shell = ct.OleDLL('shell32')
    operation, item, aborted = c_void_p(), c_void_p(), c_int()
    sink = _progress_sink()
    ole.CoInitializeEx(None, 2)  # COINIT_APARTMENTTHREADED
    try:
        ole.CoCreateInstance(_CLSID_FILE_OPERATION, None, 1, _FILE_OPERATION, byref(operation))
        shell.SHCreateItemFromParsingName(str(target), None, _SHELL_ITEM, byref(item))
        # FOFX_RECYCLEONDELETE | FOFX_EARLYFAILURE | FOF_NO_UI
        _call(operation, 5, 0x00080000 | 0x00100000 | 0x614)  # SetOperationFlags
        _call(operation, 18, item, sink)  # DeleteItem
        _call(operation, 21)  # PerformOperations
        _call(operation, 22, byref(aborted))  # GetAnyOperationsAborted
        if aborted.value:
            raise OSError('Windows cancelled recycling the Share.')
    finally:
        for obj in (item, operation):
            if obj:
                _call(obj, 2)  # Release
        ct.windll.ole32.CoUninitialize()
