"""Pinned facts about Mendeley Data bbjtjrsxvx version 3 (Tumosan 81.110 CAN bus).

All values were read on 2026-12-21 from the central directory of the bulk zip
(https://data.mendeley.com/public-api/zip/bbjtjrsxvx/download/3, which answers
302 to a presigned S3 object bbjtjrsxvx-3.zip) and from the README.txt member.
"""

DATASET_ID = "mendeley_tumosan_81110_tractor_j1939_engine_torque_oilpress_coolant_u8"
MENDELEY_ID = "bbjtjrsxvx"
VERSION = 3
DOI = "10.17632/bbjtjrsxvx.3"

ZIP_NAME = "bbjtjrsxvx-3.zip"
ZIP_SIZE = 19796038
ZIP_ENTRIES = 17
CD_OFFSET = 19793789
CD_SIZE = 2227
# sha256 of bytes [CD_OFFSET, ZIP_SIZE): central directory + 22-byte EOCD.
CD_TAIL_SHA256 = "c79c8f70a6b816a1a648138eb0891812ca763fc2e6b43999f08ed7365faf85fc"

PREFIX = "TUMOSAN 81.110 POWERSHUTTLE SOIL TILLAGE OPERATION/"

# field id -> (crc32, compressed size, uncompressed size, local header offset,
#              README row count, implement)
FIELDS = {
    1: (0xC1ABCD9B, 607399, 5516155, 9167157, 48247, "plough"),
    2: (0x7B9AF9EB, 1728975, 15697562, 14917627, 140948, "plough"),
    3: (0x4EAC548C, 691128, 5543131, 10526752, 54429, "plough"),
    4: (0x6D259FE5, 893849, 8094803, 18899802, 70588, "plough"),
    5: (0xE36999ED, 1732883, 15077685, 13184606, 132103, "plough"),
    6: (0x69BD2485, 751920, 6149784, 9774694, 56056, "plough"),
    7: (0xDD59DF19, 792907, 7316873, 11218018, 64448, "rotary_tiller"),
    8: (0x06EA68D3, 2252924, 20982067, 16646740, 181488, "plough"),
    9: (0xCE089986, 656468, 5929278, 8510551, 51754, "plough"),
    10: (0xDC942939, 1109376, 10214146, 12011063, 89194, "rotary_tiller"),
}
TOTAL_ROWS = 889255

# Upstream KeypadButton code per implement (constant within each file).
KEYPAD = {"plough": "1.00", "rotary_tiller": "2.00"}

# Documentation members that are also checked (README, J1939 DBC).
DOCS = {
    "README.txt": (0x6873C9DD, 6300, 18210, 13136506),
    "tumosan_1_8_8_3.dbc": (0xCBE5D414, 38891, 256304, 13145599),
}

# Exact DBC signal definitions the conversion relies on.
DBC_LINES = {
    "ActualEngine_PercTorque": 'SG_ ActualEngine_PercTorque : 16|8@1+ (1,-125) [-125|125] "%" DEWESoft',
    "EngOilPress": 'SG_ EngOilPress : 24|8@1+ (4,0) [0|1000] "kPa" DEWESoft',
}


def field_member(fid):
    return PREFIX + "FIELD_%d_TUMOSAN_81110P_TILLAGE_OP_RAW.tab" % fid


def all_members():
    """name -> (crc, csize, usize, offset) for every member we rely on."""
    out = {}
    for fid, (crc, cs, us, off, _rows, _impl) in FIELDS.items():
        out[field_member(fid)] = (crc, cs, us, off)
    for name, v in DOCS.items():
        out[PREFIX + name] = v
    return out


HEADER = [
    "time_ms", "ActualEngine_PercTorque", "EngineSpeed", "EngOilTemp1",
    "EngOilPress", "EngCoolantTemp", "EngFuelRate", "WheelBasedVehicleSpeed",
    "HtcDraftSens1Perc", "HtcDraftSens2Perc", "HtcPositionSensPerc",
    "TransferCaseStatus", "PTO_Status", "ATSTemp", "KeypadButton",
    "FuelLevel1", "Longitude", "Latitude",
]

# series id -> source column
SERIES = {
    "engine_actual_percent_torque_spn513_u8": "ActualEngine_PercTorque",
    "engine_oil_pressure_spn100_u8": "EngOilPress",
}

# Degeneracy thresholds applied per sample in build and verify alike.
MIN_DISTINCT = {"engine_actual_percent_torque_spn513_u8": 30,
                "engine_oil_pressure_spn100_u8": 10}
MAX_MODAL_FRACTION = 0.5


def sample_name(fid):
    return "FIELD_%02d.bin" % fid
