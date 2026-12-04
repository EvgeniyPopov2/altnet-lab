def _optional_strong_factory():
    """Test addon: fixed trusted sibling only; unavailable means original RNNoise."""
    import hashlib
    import os
    from pathlib import Path
    import stat
    import sys
    if sys.platform != 'linux':
        return None
    path = Path(__file__).absolute().parent / 'air_strong_loader.py'
    try:
        for parent in reversed(path.parents):
            info = parent.lstat()
            if not stat.S_ISDIR(info.st_mode) or info.st_uid != 0 or info.st_mode & 0o022:
                return None
        info = path.lstat()
        if not stat.S_ISREG(info.st_mode) or info.st_uid != 0 or info.st_mode & 0o022 or info.st_size > 65536:
            return None
        fd = os.open(path, os.O_RDONLY | os.O_NOFOLLOW | os.O_CLOEXEC)
        with os.fdopen(fd, 'rb') as stream:
            opened = os.fstat(stream.fileno())
            if (opened.st_ino, opened.st_dev) != (info.st_ino, info.st_dev):
                return None
            raw = stream.read(65537)
        if len(raw) > 65536 or hashlib.sha256(raw).hexdigest() != '__LOADER_SHA__':
            return None
        namespace = {'__name__': '_altnet_strong_loader', '__file__': str(path)}
        exec(compile(raw, str(path), 'exec'), namespace)
        return namespace['factory']()
    except Exception:
        return None

