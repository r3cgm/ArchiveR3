"""Sizes. Everything shown to people is decimal: 1 MB is 1,000,000 bytes."""

MB = 1000 ** 2
GB = 1000 ** 3


def human(count):
    """1500000 -> '1.5 MB'."""
    if count < 1000:
        return f"{count} bytes"
    value = float(count)
    for unit in ("kB", "MB", "GB", "TB", "PB"):
        value /= 1000
        if value < 999.95 or unit == "PB":
            return f"{value:.1f} {unit}"


def round_up(value, step):
    return -(-int(value) // step) * step
