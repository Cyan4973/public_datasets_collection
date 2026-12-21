"""Sea-Bird SBE 911plus .XMLCON parsing and .hex scan layout (stdlib only).

Used by build (eco_build.py) and discovery (discover.py). verify.sh uses its
own independent regex-based parser (eco_verify.py).

SBE 911plus .hex scan layout (Seasoft V2 manual, "Data Format - SBE 911plus"),
one hex-encoded line per 24 Hz scan, in this order:
  1. 5 frequency words x 3 bytes (T, C, P, T2, C2)   [unless suppressed]
  2. 4 voltage words x 3 bytes; each word packs two 12-bit A/D codes, the
     first (high) 12 bits are voltage channel 2k, the low 12 bits 2k+1
  3. surface PAR word, 3 bytes                        [SurfaceParVoltageAdded]
  4. NMEA latitude/longitude, 7 bytes                 [NmeaPositionDataAdded]
  5. NMEA depth, 3 bytes                              [NmeaDepthDataAdded]
  6. NMEA time, 4 bytes                               [NmeaTimeAdded]
  7. pressure-sensor temperature (12 bits) + status (4) + modulo (8), 3 bytes
  8. system (scan) time, 4 bytes                      [ScanTimeAdded]
The recipe only accepts unsuppressed layouts (5 frequency words, 4 voltage
words, no deck-unit averaging), so voltage channel v sits at byte offset
15 + 3*(v//2) of every scan.
"""
from __future__ import annotations

import xml.etree.ElementTree as ET

ECO_TAG = "FluoroWetlabECO_AFL_FL_Sensor"
INSTRUMENT_NAME = "SBE 911plus/917plus CTD"
N_FREQ = 5
N_VOLT = 8


class ConfigError(ValueError):
    pass


def parse_xmlcon(data: bytes) -> dict:
    """Parse an .XMLCON; return layout facts for the ECO-AFL channel.

    Raises ConfigError when the configuration is not an unsuppressed 911plus
    layout or carries no WET Labs ECO-AFL/FL voltage sensor.
    """
    end = data.find(b"</SBE_InstrumentConfiguration>")
    if end < 0:
        raise ConfigError("no_closing_tag")
    # Some files carry NUL padding and logger junk after the closing tag.
    root = ET.fromstring(data[: end + len(b"</SBE_InstrumentConfiguration>")])
    ins = root.find("Instrument")
    if ins is None:
        raise ConfigError("no_instrument")

    def flag(tag: str) -> int:
        text = (ins.findtext(tag) or "").strip()
        if not text.isdigit():
            raise ConfigError(f"flag_missing:{tag}")
        return int(text)

    name = (ins.findtext("Name") or "").strip()
    if name != INSTRUMENT_NAME:
        raise ConfigError(f"instrument={name!r}")
    if flag("FrequencyChannelsSuppressed") != 0:
        raise ConfigError("frequency_channels_suppressed")
    if flag("VoltageWordsSuppressed") != 0:
        raise ConfigError("voltage_words_suppressed")
    if flag("ScansToAverage") != 1:
        raise ConfigError("deck_unit_averaging")
    spar, npos, ndep, ntim, stim = (
        flag("SurfaceParVoltageAdded"), flag("NmeaPositionDataAdded"),
        flag("NmeaDepthDataAdded"), flag("NmeaTimeAdded"), flag("ScanTimeAdded"))
    for v in (spar, npos, ndep, ntim, stim):
        if v not in (0, 1):
            raise ConfigError("bad_append_flag")
    bytes_per_scan = 3 * N_FREQ + 3 * (N_VOLT // 2) + 3 * spar + 7 * npos + 3 * ndep + 4 * ntim + 3 + 4 * stim
    arr = ins.find("SensorArray")
    if arr is None:
        raise ConfigError("no_sensor_array")
    eco = []
    serials = {}
    for sensor in arr.findall("Sensor"):
        children = list(sensor)
        if not children:
            continue
        idx = int(sensor.get("index", "-1"))
        if children[0].tag == ECO_TAG and N_FREQ <= idx < N_FREQ + N_VOLT:
            eco.append(idx - N_FREQ)
            serials[idx - N_FREQ] = (children[0].findtext("SerialNumber") or "").strip()
    if not eco:
        raise ConfigError("no_eco_afl_voltage_sensor")
    v = min(eco)
    return {
        "voltage_channel": v,
        "eco_channels": sorted(eco),
        "eco_serial": serials[v],
        "bytes_per_scan": bytes_per_scan,
        "byte_offset": 3 * N_FREQ + 3 * (v // 2),
        "high_half": v % 2 == 0,
    }
