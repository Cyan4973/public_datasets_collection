"""Parser A (build): TriKinetics DAMSystem3 DAM5H monitor file -> per-channel
CT (total beam-crossing) minute series.

Field layout (0-based, tab-separated, 42 fields; names from
AnalysisScript1_DAM5H_CT_Woodling.R): 0 index, 1 date ('6 Jul 23'),
2 time ('13:39:00'), 3 monitor_status, 4 extras, 5 monitor_number,
6 tube_number, 7 data_type, 8 unused, 9 light, 10..41 channels 1..32.

Only rows with data_type == 'CT' are used. Any CT row whose status is not '1',
any line without exactly 42 fields, a non-integer or > 255 channel count, an
unknown data type, a wrong monitor number, or a non-increasing / off-minute
timestamp is fatal. Gaps (steps > 60 s) are allowed, counted and reported;
nothing is interpolated.
"""
import datetime

KNOWN_TYPES = {"CT", "Ct", "C1", "C2", "C3", "C4", "CBOE"}
MONTHS = {m: i + 1 for i, m in enumerate(
    ["Jan", "Feb", "Mar", "Apr", "May", "Jun", "Jul", "Aug", "Sep", "Oct", "Nov", "Dec"])}
EPOCH = datetime.datetime(2000, 1, 1)


class ParseError(Exception):
    pass


def minute_of(date_s, time_s):
    """'6 Jul 23', '13:39:00' -> minutes since 2000-01-01 00:00."""
    parts = date_s.split(" ")
    if len(parts) != 3 or parts[1] not in MONTHS or len(parts[2]) != 2:
        raise ParseError("bad date %r" % date_s)
    hms = time_s.split(":")
    if len(hms) != 3 or hms[2] != "00":
        raise ParseError("bad time %r" % time_s)
    dt = datetime.datetime(2000 + int(parts[2]), MONTHS[parts[1]], int(parts[0]), int(hms[0]), int(hms[1]))
    return int((dt - EPOCH).total_seconds()) // 60


def parse_monitor(data, monitor_no, n_channels=32, max_value=255):
    text = data.decode("ascii")
    type_counts = {}
    channels = [bytearray() for _ in range(n_channels)]
    minutes = []
    last_index = None
    for lineno, line in enumerate(text.split("\n"), 1):
        line = line.rstrip("\r")
        if not line:
            continue
        f = line.split("\t")
        if len(f) != 10 + n_channels:
            raise ParseError("line %d: %d fields" % (lineno, len(f)))
        dtype = f[7]
        if dtype not in KNOWN_TYPES:
            raise ParseError("line %d: unknown data type %r" % (lineno, dtype))
        if int(f[5]) != monitor_no:
            raise ParseError("line %d: monitor number %r != %d" % (lineno, f[5], monitor_no))
        type_counts[dtype] = type_counts.get(dtype, 0) + 1
        if dtype != "CT":
            continue
        if f[3] != "1":
            raise ParseError("line %d: CT row with monitor_status %r" % (lineno, f[3]))
        idx = int(f[0])
        if last_index is not None and idx <= last_index:
            raise ParseError("line %d: CT index %d not increasing" % (lineno, idx))
        last_index = idx
        m = minute_of(f[1], f[2])
        if minutes and m <= minutes[-1]:
            raise ParseError("line %d: CT timestamp not increasing" % lineno)
        minutes.append(m)
        for c in range(n_channels):
            s = f[10 + c]
            if not s.isdigit():
                raise ParseError("line %d: channel %d value %r" % (lineno, c + 1, s))
            v = int(s)
            if v > max_value:
                raise ParseError("line %d: channel %d value %d > %d" % (lineno, c + 1, v, max_value))
            channels[c].append(v)
    if not minutes:
        raise ParseError("no CT rows")
    steps = [b - a for a, b in zip(minutes, minutes[1:])]
    gaps = [s for s in steps if s != 1]
    return {
        "channels": [bytes(c) for c in channels],
        "ct_rows": len(minutes),
        "first_minute": minutes[0],
        "last_minute": minutes[-1],
        "gap_count": len(gaps),
        "missing_minutes": sum(s - 1 for s in gaps),
        "type_counts": type_counts,
    }


def minute_to_iso(m):
    return (EPOCH + datetime.timedelta(minutes=m)).strftime("%Y-%m-%dT%H:%M")
