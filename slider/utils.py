import datetime
from functools import lru_cache


class no_default:
    """Sentinel type; this should not be instantiated.

    This type is used so functions can tell the difference between no argument
    passed and an explicit value passed even if ``None`` is a valid value.

    Notes
    -----
    This is implemented as a type to make functions which use this as a default
    argument serializable.
    """

    def __new__(cls):
        raise TypeError("cannot create instances of sentinel type")


memoize = lru_cache(None)


def orange(_start_or_stop, *args):
    """Range for arbitrary objects.

    Parameters
    ----------
    start, stop, step : any
        Arguments like :func:`range`.

    Yields
    ------
    value : any
        The values in the range ``[start, stop)`` with a step of ``step``.

    Notes
    -----
    ``o`` stands for object.
    """
    if not args:
        start = 0
        stop = _start_or_stop
        step = 1
    elif len(args) == 1:
        start = _start_or_stop
        stop = args[0]
        step = 1
    elif len(args) == 2:
        start = _start_or_stop
        stop, step = args
    else:
        raise TypeError(
            "orange takes from 1 to 3 positional arguments but"
            f" {len(args) + 1} were given",
        )

    while start < stop:
        yield start
        start += step


# consume_* helper functions to read osu! binary files


def consume_byte(buffer):
    result = buffer[0]
    del buffer[0]
    return result


def consume_short(buffer):
    result = int.from_bytes(buffer[:2], "little")
    del buffer[:2]
    return result


def consume_int(buffer):
    result = int.from_bytes(buffer[:4], "little")
    del buffer[:4]
    return result


def consume_long(buffer):
    result = int.from_bytes(buffer[:8], "little")
    del buffer[:8]
    return result


def consume_uleb128(buffer):
    result = 0
    shift = 0
    while True:
        byte = consume_byte(buffer)
        result |= (byte & 0x7F) << shift
        if (byte & 0x80) == 0:
            break
        shift += 7

    return result


def consume_string(buffer):
    mode = consume_byte(buffer)
    if mode == 0:
        return None
    if mode != 0x0B:
        raise ValueError(
            f"unknown string start byte: {hex(mode)}, expected 0 or 0x0b",
        )
    byte_length = consume_uleb128(buffer)
    data = buffer[:byte_length]
    del buffer[:byte_length]
    return data.decode("utf-8")


_windows_epoch = datetime.datetime(1, 1, 1)


def consume_datetime(buffer):
    windows_ticks = consume_long(buffer)
    return _windows_epoch + datetime.timedelta(microseconds=windows_ticks / 10)
