"""Exact approved refill delta for static comparisons of frozen historical source."""

def with_refill(source):
    changes = (
        ('def attributes(ms):',
         'def attributes(ms, *, refill=False):'),
        ('    return BufferAttr(DEFAULT, 96 * ms, DEFAULT, FRAME_BYTES, DEFAULT)',
         '    prebuffer = 96 * MEDIUM if refill and ms == LONG else DEFAULT\n    return BufferAttr(DEFAULT, 96 * ms, prebuffer, FRAME_BYTES, DEFAULT)'),
        ('C.byref(attributes(target))',
         'C.byref(attributes(target, refill=True))'),
        ('    retry_at = 0.0\n    underrun = False',
         '    retry_at = 0.0\n    underrun = False\n    had_underflow = applied_refill = pending_refill = False'),
        ('        nonlocal applied, pending, retry_at',
         '        nonlocal applied, applied_refill, pending, retry_at'),
        ('            applied = pending\n',
         '            applied, applied_refill = pending, pending_refill\n'),
        ('                    underrun = False\n                    if target != applied and pending is None and now >= retry_at:',
         '                    had_underflow = not (flags & 2) and (had_underflow or underrun)\n                    underrun = False\n                    refill = had_underflow and target == LONG\n                    if (target, refill) != (applied, applied_refill) and pending is None and now >= retry_at:'),
        ('                        pending = target\n',
         '                        pending, pending_refill = target, refill\n'),
        ('C.byref(attributes(target, refill=True))',
         'C.byref(attributes(target, refill=refill))'),
    )
    for historical, approved in changes:
        if source.count(historical) != 1:
            raise ValueError("Unexpected historical refill scope")
        source = source.replace(historical, approved)
    return source
