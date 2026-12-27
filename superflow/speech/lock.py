"""The lock around the speech worker.

A speech engine reads large files from the internet with millions of lines of
C++ code. If one of those files ever attacks the engine, the lock keeps the
damage inside: the worker cannot see the user's files, change them, start or stop
other programs, or open a network connection.

It uses two parts of the Linux kernel and needs no administrator rights:

    Landlock  limits which files a process can use.
    seccomp   refuses the system calls that open network connections.

A locked process cannot unlock itself, and neither can anything it starts.
"""

from __future__ import annotations

import ctypes
import os
import platform
import stat
from collections.abc import Iterable
from pathlib import Path

_LIBC = ctypes.CDLL(None, use_errno=True)

# prctl options, from linux/prctl.h.
_SET_SECCOMP, _NO_NEW_PRIVILEGES = 22, 38
_SECCOMP_FILTER = 2

# Landlock, from linux/landlock.h. The numbers are the same on every processor type.
_CREATE_RULESET, _ADD_RULE, _RESTRICT_SELF = 444, 445, 446
_ASK_VERSION = 1
_RULE_PATH = 1
_RUN, _READ_FILE, _READ_FOLDER = 1 << 0, 1 << 2, 1 << 3
_KINDS_BY_VERSION = {1: 13, 2: 14, 3: 15, 4: 15, 5: 16}  # How many kinds of access each version knows.
_FOR_SINGLE_FILES = _RUN | 1 << 1 | _READ_FILE | 1 << 14 | 1 << 15  # Run, write, read, shorten, control a device.
_NO_CONTACT = 1 << 0 | 1 << 1  # No hidden sockets of other programs, no signals to them. Since version 6.

# Processor type: (its name inside the kernel, its number for the "socket" call).
_PROCESSORS = {"x86_64": (0xC000003E, 41), "aarch64": (0xC00000B7, 198)}
_IO_URING_SETUP = 425  # Another way to open connections.
_FIRST_X32_CALL = 0x40000000  # An old second set of system calls on x86.

# The small language that seccomp uses, from linux/filter.h.
_LOAD, _IF_EQUAL, _IF_AT_LEAST, _RETURN = 0x20, 0x15, 0x35, 0x06
_ALLOW, _REFUSE = 0x7FFF0000, 0x00050000 | 13  # 13 means "permission denied".


class _Ruleset(ctypes.Structure):
    _fields_ = [("files", ctypes.c_uint64), ("network", ctypes.c_uint64), ("no_contact", ctypes.c_uint64)]


class _PathRule(ctypes.Structure):
    _pack_ = 1
    _layout_ = "ms"
    _fields_ = [("allowed", ctypes.c_uint64), ("place", ctypes.c_int32)]


class _Step(ctypes.Structure):
    _fields_ = [
        ("code", ctypes.c_uint16),
        ("if_true", ctypes.c_uint8),
        ("if_false", ctypes.c_uint8),
        ("value", ctypes.c_uint32),
    ]


class _Program(ctypes.Structure):
    _fields_ = [("length", ctypes.c_ushort), ("steps", ctypes.POINTER(_Step))]


def _check(result: int, action: str) -> int:
    """Raise an error if the kernel refused. A lock that fails must never be ignored."""
    if result < 0:
        code = ctypes.get_errno()
        raise OSError(code, f"{action}: {os.strerror(code)}")
    return result


def file_lock_version() -> int:
    """Return the version of Landlock in this kernel, or 0 if it has none."""
    return max(0, _LIBC.syscall(_CREATE_RULESET, None, 0, _ASK_VERSION))


def lock_down(readable: Iterable[Path], writable: Iterable[Path] = ()) -> bool:
    """Lock this process for good. Call it before any thread starts.

    Returns False if this kernel is too old for the file lock. The network is
    refused in every case.
    """
    _check(_LIBC.prctl(_NO_NEW_PRIVILEGES, 1, 0, 0, 0), "refuse new privileges")
    has_file_lock = file_lock_version() > 0
    if has_file_lock:
        _limit_files(readable, writable)
    _refuse_network()
    return has_file_lock


def _limit_files(readable: Iterable[Path], writable: Iterable[Path]) -> None:
    version = file_lock_version()
    everything = (1 << _KINDS_BY_VERSION[min(version, max(_KINDS_BY_VERSION))]) - 1
    wanted = _Ruleset(files=everything, no_contact=_NO_CONTACT if version >= 6 else 0)
    size = ctypes.sizeof(wanted) if version >= 6 else _Ruleset.network.offset  # Older kernels only know the first part.
    rules = _check(_LIBC.syscall(_CREATE_RULESET, ctypes.byref(wanted), size, 0), "create file rules")
    for places, allowed in ((readable, _READ_FILE | _READ_FOLDER), (writable, everything & ~_RUN)):
        for path in places:
            try:
                place = os.open(path, os.O_PATH | os.O_CLOEXEC)
            except FileNotFoundError:
                continue
            is_folder = stat.S_ISDIR(os.fstat(place).st_mode)
            rule = _PathRule(allowed=allowed if is_folder else allowed & _FOR_SINGLE_FILES, place=place)
            _check(_LIBC.syscall(_ADD_RULE, rules, _RULE_PATH, ctypes.byref(rule), 0), f"allow {path}")
            os.close(place)
    _check(_LIBC.syscall(_RESTRICT_SELF, rules, 0), "apply file rules")
    os.close(rules)


def _refuse_network() -> None:
    """Refuse every new connection, also to this computer and to other programs on it."""
    kernel_name, socket_call = _PROCESSORS[platform.machine()]
    steps = (
        _Step(_LOAD, 0, 0, 4),  # Which processor type is this call for?
        _Step(_IF_EQUAL, 0, 5, kernel_name),
        _Step(_LOAD, 0, 0, 0),  # Which system call is it?
        _Step(_IF_AT_LEAST, 3, 0, _FIRST_X32_CALL),
        _Step(_IF_EQUAL, 2, 0, socket_call),
        _Step(_IF_EQUAL, 1, 0, _IO_URING_SETUP),
        _Step(_RETURN, 0, 0, _ALLOW),
        _Step(_RETURN, 0, 0, _REFUSE),
    )
    program = _Program(len(steps), (_Step * len(steps))(*steps))
    _check(_LIBC.prctl(_SET_SECCOMP, _SECCOMP_FILTER, ctypes.byref(program), 0, 0), "refuse the network")
