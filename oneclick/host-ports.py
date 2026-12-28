#!/usr/bin/env python3
"""Persist loopback-only ports for local CPTR without disturbing existing listeners.

Root-controlled, crash-durable assignment. Existing assignments are immutable;
if another service later binds an assigned port, activation must fail safely.
"""
import fcntl
import json
import os
from pathlib import Path
import socket
import stat
import sys
import uuid

STATE = Path('/var/lib/cptr-oneclick')
PORTS = STATE / 'ports.json'
LOCK = STATE / 'ports.lock'
DEFAULTS = {'backend': 8000, 'mcp': 8787}


def trusted_state(root=STATE, uid=0):
    info = root.lstat()
    if not stat.S_ISDIR(info.st_mode) or info.st_uid != uid or stat.S_IMODE(info.st_mode) != 0o700:
        raise ValueError('Untrusted CPTR port state directory')


def read_ports(path=PORTS, uid=0):
    fd = os.open(path, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK)
    try:
        info = os.fstat(fd)
        if (not stat.S_ISREG(info.st_mode) or info.st_uid != uid
                or stat.S_IMODE(info.st_mode) != 0o600 or info.st_nlink != 1
                or info.st_size > 512):
            raise ValueError('Untrusted CPTR port journal')
        raw = os.read(fd, 513)
    finally:
        os.close(fd)
    data = json.loads(raw)
    if (not isinstance(data, dict) or set(data) != {'version', 'backend', 'mcp'}
            or type(data['version']) is not int or data['version'] != 1
            or any(type(data[k]) is not int or not 1024 <= data[k] <= 65535 for k in DEFAULTS)
            or data['backend'] == data['mcp']):
        raise ValueError('Invalid CPTR port journal')
    return {key: data[key] for key in DEFAULTS}


def available(port):
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as sock:
        try:
            sock.bind(('127.0.0.1', port))
        except OSError:
            return False
        return True


def choose(candidates, excluded):
    for candidate in candidates:
        if candidate not in excluded and available(candidate):
            return candidate
    raise RuntimeError('No safe unoccupied loopback port in CPTR allocation range')


def allocate(root=STATE, uid=0):
    trusted_state(root, uid)
    lock = root / LOCK.name
    fd = os.open(lock, os.O_CREAT | os.O_RDWR | os.O_NOFOLLOW, 0o600)
    try:
        info = os.fstat(fd)
        if (not stat.S_ISREG(info.st_mode) or info.st_uid != uid
                or stat.S_IMODE(info.st_mode) != 0o600 or info.st_nlink != 1):
            raise ValueError('Untrusted CPTR ports lock')
        fcntl.flock(fd, fcntl.LOCK_EX)
        target = root / PORTS.name
        if os.path.lexists(target):
            return read_ports(target, uid)
        backend = choose([8000, *range(18000, 18128)], set())
        mcp = choose([8787, *range(18787, 18915)], {backend})
        data = {'version': 1, 'backend': backend, 'mcp': mcp}
        temporary = root / ('.ports-' + uuid.uuid4().hex)
        out = os.open(temporary, os.O_WRONLY | os.O_CREAT | os.O_EXCL | os.O_NOFOLLOW, 0o600)
        try:
            os.write(out, (json.dumps(data, sort_keys=True) + '\n').encode())
            os.fsync(out)
        finally:
            os.close(out)
        # The allocation lock prevents our writers from racing; refuse a foreign
        # journal rather than replacing one, including on interrupted recovery.
        if os.path.lexists(target):
            raise ValueError('CPTR ports journal appeared concurrently')
        directory = os.open(root, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW)
        try:
            # Linux renameat2(RENAME_NOREPLACE) publishes the one-link journal
            # atomically. Unlike hard-link followed by unlink, interruption at
            # any point cannot leave a permanently rejected two-link journal.
            import ctypes
            import errno
            libc = ctypes.CDLL(None, use_errno=True)
            if libc.renameat2(directory, os.fsencode(temporary.name),
                              directory, os.fsencode(target.name), 1) != 0:
                error = ctypes.get_errno()
                if error == errno.EEXIST:
                    raise ValueError('CPTR ports journal appeared concurrently')
                raise OSError(error, os.strerror(error))
            os.fsync(directory)
        finally:
            os.close(directory)
        return {key: data[key] for key in DEFAULTS}
    finally:
        os.close(fd)


def main(argv):
    if argv == ['allocate']:
        if os.geteuid() != 0:
            raise ValueError('Root required to allocate CPTR ports')
        allocate()
    elif len(argv) == 2 and argv[0] == 'get' and argv[1] in DEFAULTS:
        trusted_state()
        print(read_ports()[argv[1]])
    else:
        raise ValueError('Usage: host-ports.py allocate | get backend|mcp')


if __name__ == '__main__':
    try:
        main(sys.argv[1:])
    except (OSError, ValueError, RuntimeError) as exc:
        print(f'CPTR port allocation failed: {exc}', file=sys.stderr)
        raise SystemExit(73)
