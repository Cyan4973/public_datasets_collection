"""Sea-Bird SBE 911plus .XMLCON parsing and .hex scan layout (stdlib only).

Used by build (t_build.py) and discovery (discover.py). verify.sh uses its
own independent regex-based parser (t_verify.py).

SBE 911plus .hex scan layout (Seasoft V2 manual, "Data Format - SBE 911plus"),
one hex-encoded line per 24 Hz scan, in this order:
  1. 5 frequency words x 3 bytes                      [unless suppressed]
     Each word is a 24-bit big-endian count N; the sensor frequency is
     F = N / 256 Hz. Which sensor sits on which word is declared by the
     XMLCON SensorArray (<Sensor index="0".."4">).
  2. 4 voltage words x 3 bytes (two 12-bit A/D codes each) [unless suppressed]
  3. surface PAR word, 3 bytes                        [SurfaceParVoltageAdded]
  4. NMEA latitude/longitude, 7 bytes                 [NmeaPositionDataAdded]
  5. NMEA depth, 3 bytes                              [NmeaDepthDataAdded]
  6. NMEA time, 4 bytes                               [NmeaTimeAdded]
  7. pressure-sensor temperature (12 bits) + status (4) + modulo (8), 3 bytes
  8. system (scan) time, 4 bytes                      [ScanTimeAdded]
The recipe requires FrequencyChannelsSuppressed=0 and ScansToAverage=1, so
frequency word k sits at byte offset 3*k of every scan. The kept word is the
one whose XMLCON sensor is the primary SBE 3/3plus temperature sensor
(the lowest-index <TemperatureSensor> among frequency channels 0-4).
"""
from __future__ import annotations

import math
import xml.etree.ElementTree as ET

T_TAG = "TemperatureSensor"
INSTRUMENT_NAME = "SBE 911plus/917plus CTD"
N_FREQ = 5
N_VOLT_WORDS = 4


class ConfigError(ValueError):
    pass


def parse_xmlcon(data: bytes) -> dict:
    """Parse an .XMLCON; return layout facts for the primary temperature word.

    Raises ConfigError when the configuration is not a 911plus layout with
    unsuppressed frequency channels and no deck-unit averaging, or carries no
    TemperatureSensor on a frequency channel.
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
    if flag("ScansToAverage") != 1:
        raise ConfigError("deck_unit_averaging")
    vws, spar, npos, ndep, ntim, stim = (
        flag("VoltageWordsSuppressed"), flag("SurfaceParVoltageAdded"), flag("NmeaPositionDataAdded"),
        flag("NmeaDepthDataAdded"), flag("NmeaTimeAdded"), flag("ScanTimeAdded"))
    for v in (vws, spar, npos, ndep, ntim, stim):
        if v not in (0, 1):
            raise ConfigError("bad_flag_value")
    bytes_per_scan = (3 * N_FREQ + 3 * N_VOLT_WORDS * (1 - vws) + 3 * spar + 7 * npos + 3 * ndep
                      + 4 * ntim + 3 + 4 * stim)
    arr = ins.find("SensorArray")
    if arr is None:
        raise ConfigError("no_sensor_array")
    temps = []
    elems = {}
    for sensor in arr.findall("Sensor"):
        children = list(sensor)
        if not children:
            continue
        idx = int(sensor.get("index", "-1"))
        if children[0].tag == T_TAG and 0 <= idx < N_FREQ:
            temps.append(idx)
            elems[idx] = children[0]
    if not temps:
        raise ConfigError("no_frequency_temperature_sensor")
    k = min(temps)
    el = elems[k]
    if (el.findtext("UseG_J") or "").strip() != "1":
        raise ConfigError("t_coefficients_not_g_j")
    try:
        coef = {c: float((el.findtext(c) or "").strip()) for c in ("G", "H", "I", "J", "F0", "Slope", "Offset")}
    except ValueError:
        raise ConfigError("t_coefficients_unparseable") from None
    if coef["F0"] <= 0 or coef["Slope"] == 0:
        raise ConfigError("t_coefficients_degenerate")
    return {
        "frequency_channel": k,
        "temperature_channels": sorted(temps),
        "t_serial": (el.findtext("SerialNumber") or "").strip(),
        "t_coef": coef,
        "bytes_per_scan": bytes_per_scan,
        "byte_offset": 3 * k,
        "voltage_words_suppressed": vws,
    }


def t_of_freq(coef: dict, f_hz: float) -> float:
    """SBE 3 ITS-90 temperature (deg C) from frequency, XMLCON G-J form:
    T = 1/(g + h L + i L^2 + j L^3) - 273.15, L = ln(f0/f); then slope/offset."""
    lf = math.log(coef["F0"] / f_hz)
    t = 1.0 / (coef["G"] + coef["H"] * lf + coef["I"] * lf * lf + coef["J"] * lf ** 3) - 273.15
    return coef["Slope"] * t + coef["Offset"]


def freq_of_t(coef: dict, t_c: float) -> float:
    """Invert t_of_freq by bisection over 100 Hz - 30 kHz (monotonic there)."""
    lo, hi = 100.0, 30000.0
    if not (t_of_freq(coef, lo) < t_c < t_of_freq(coef, hi)):
        raise ConfigError("t_equation_not_monotonic_in_range")
    for _ in range(80):
        mid = 0.5 * (lo + hi)
        if t_of_freq(coef, mid) < t_c:
            lo = mid
        else:
            hi = mid
    return 0.5 * (lo + hi)


# Homogeneity gate: SBE 3plus-band sensors only. In the discovery census the
# calibrated frequency at 0 deg C is 2.0-3.4 kHz for 98 of 120 parsed primary
# sensors; the remaining high-frequency SBE 3 units (serials 0876-1605) sit at
# 6.1-6.8 kHz and form a separate value regime, so they are excluded.
F0C_BAND_HZ = (2000.0, 4500.0)
# Physical window for per-scan plausibility (deck air to cold brine).
T_WINDOW_C = (-3.0, 45.0)


def physical_bounds(cfg: dict) -> tuple[int, int, float]:
    """Return (n_lo, n_hi, f_at_0C): inclusive 24-bit count bounds whose
    temperature lies in T_WINDOW_C, and the sensor's frequency at 0 deg C.
    Raises ConfigError when the sensor is outside the SBE 3plus band."""
    coef = cfg["t_coef"]
    f0c = freq_of_t(coef, 0.0)
    if not (F0C_BAND_HZ[0] <= f0c <= F0C_BAND_HZ[1]):
        raise ConfigError("sensor_not_in_sbe3plus_band")
    n_lo = math.ceil(256.0 * freq_of_t(coef, T_WINDOW_C[0]))
    n_hi = math.floor(256.0 * freq_of_t(coef, T_WINDOW_C[1]))
    return n_lo, n_hi, f0c
