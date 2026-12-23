"""Pins for physionet_shareedb_holter_ecg_fmt80_i8 (PhysioNet shareedb 1.0.0).

Selection (author time, re-derivable with scripts/sharee_discover.py from the
139 release headers): walk RECORDS in file order; keep records whose header
declares exactly 3 signals at 128 Hz, every signal format 80 in <rec>.dat,
gain string 35(-5)/mV, ADC resolution 8, ADC zero 0, and signal names
III, V3, V5 in that order (48 of 139; the other 91 carry gain 36(-5)/mV (75)
or 39(-5)/mV (16), a different calibration, and are not collected); then take
every 2nd of those 48 (positions 0, 2, 4, ...), 24 records.

Each row: record, frames, .hea bytes, .hea SHA-256, .dat bytes, .dat SHA-256,
header 16-bit checksums of (III, V3, V5). SHA-256 values match the release
SHA256SUMS.txt (itself pinned below).
"""

DATASET_ID = "physionet_shareedb_holter_ecg_fmt80_i8"
SERIES_ID = "sharee_holter_ecg_lead_iii_fmt80_i8"
S3_BASE = "https://physionet-open.s3.amazonaws.com/shareedb/1.0.0"
LANDING_URL = "https://physionet.org/content/shareedb/1.0.0/"

RECORDS_BYTES = 834
RECORDS_SHA256 = "e05a2ab3437bfe90c1bc31bec586ab4f67dd5f85b45058c3be1d88dbbc911680"
RECORDS_COUNT = 139
SHA256SUMS_BYTES = 31647
SHA256SUMS_SHA256 = "1df9c7876d29bee787e142416446dc7f9d2fcbbc9cdf7bc64ea7526e289eea77"

NSIG = 3
SAMPLING_HZ = "128"
GAIN_STRING = "35(-5)/mV"
ADC_RES = "8"
ADC_ZERO = "0"
SIGNAL_NAMES = ("III", "V3", "V5")
INITIAL_VALUES = (0, 10, 20)  # identical in every release header; first frame of every .dat
EMIT_INDEX = 0  # lead III, the first stored signal
INVALID_CODE = -128  # WFDB invalid-sample value for format 80

# Gain-35 records in RECORDS order (48); every 2nd is pinned below.
GAIN35_RECORDS = (
    "01911 02012 02031 02032 02033 02035 02041 02047 02050 02057 02059 02063 "
    "02066 02072 02078 02082 02084 02087 02092 02097 02100 02102 02107 02114 "
    "02115 02116 02119 02120 02121 02125 02134 02136 02139 02140 02142 02152 "
    "02167 02215 02220 02244 02274 02275 02285 02306 02321 02348 02359 02387"
).split()
SELECTION_STRIDE = 2

# Content sanity limits (fatal in build and verify, never used to cut data).
MAX_INVALID_FRACTION = 0.05
MIN_DISTINCT_CODES = 32
MAX_TOP_CODE_FRACTION = 0.50
FLAT_WINDOW = 128  # 1 s
MAX_FLAT_WINDOW_FRACTION = 0.20

RECORDS = (
    ("01911", 10322048, 151, "9789d4b73d80dbe5df2fb3e905967eb01f340d5f9ea3718146e9e359b901e87d", 30966144, "f06f484682059482939497ae17e369514e23ca6643bf2c354b05d671de125d0d", (-5979, 18199, -88)),
    ("02031", 10352768, 154, "01c9ab2bda4537c19893a5ae0955d049fe24c61d52d3c5c5f4db34ee38f5ef3c", 31058304, "cdd665880526dde6b12195b7d1bbacdc1ecf6e96388794676abbad552891a6a2", (30463, -5147, -23692)),
    ("02033", 10183808, 154, "95d41150f2b3ccb35d5367a458b7767b2f2d0faa7749a0bf1947bcf0dd8b7935", 30551424, "c2211c1b38ae2b02e3d26ec6d574dec12a4840205a04d16cf588780ff107adc4", (-15752, -4377, -7154)),
    ("02041", 10997888, 156, "e77531bfc4a1ce872449cff4a2618d7a8e69f12232d42647c37283cad357e7d9", 32993664, "70135b64c61b8e5de1b74a7622b006c1e4c3cee6a83c7e66e26025d156fc73d9", (-18848, -16055, -26342)),
    ("02050", 11059328, 155, "07b1f2fd434ab5e5d5e9df4286ba32bbe9811558334fedc67c7959b4192dcca3", 33177984, "1a7ebdca2e0680ea27eb55801746ff0da41a9afb8a98cc33fc79532fe5052282", (-5686, -11257, -22535)),
    ("02059", 11059328, 153, "3246c9f9bac30d2f69b28afabde077789f0322e2c2543619612598537ccdf572", 33177984, "bd8b9d03812ce2af6bea6995a94e77ed1b16dbb8f0119019612542dccdb533c6", (3575, 32240, -30669)),
    ("02066", 10690688, 155, "5e497b2c537d660cc3a42a5f03e80ba48cf1827006848f0e403151e546e60c66", 32072064, "24ad8e3be89888a4cf9e049aaf7e7ee65db348817c9d326c01aeb0645da08c04", (-13368, -4643, -20627)),
    ("02078", 11059328, 154, "dcee869bbbdd4db2256fb24cd0b3967863f30e0221f655fe177b16cd83718386", 33177984, "0ea46b5e84b096ccd3a34ded8a83c48ecf87b217717bda7673c8f0d765698cd5", (22366, 21095, -14477)),
    ("02084", 10299008, 152, "50dd930c90c601d6d595dd959ca91d32dae5a9b8a60c06bc43729100f59e8a51", 30897024, "7cd1d1ead26e22a487e9b4168e66bcee3704a1a4cc7dd95cb5bb0d1df6db8cd3", (29451, 2018, 22412)),
    ("02092", 10375808, 153, "d4290a8bc0b5dad1ee3e3551777cf27922bc99baf8b225429bf84b04fb83730e", 31127424, "23a9327b7f38a5595de409c8bac6d2d0c722855b0737efaf595bb5edaec60720", (-3972, 8439, -16989)),
    ("02100", 10621568, 154, "b4c58e3dfca0882d15104fb57713e9f1e544f0533b86a4de614fca7f2c4e449a", 31864704, "a281a76ff6cbc11d128d37f404ebc135c501c7752e7b7aac77a00bb65c56afed", (-21427, 31159, 30291)),
    ("02107", 10936448, 155, "78659b1bc7e7ebc2bc4a703994b9288c319fc4e3ce3120610856efe127342b1d", 32809344, "02b523e42da542abe7e45e89fb94fa6ea10a9b25ecdfde6a84cd2cdbb77a5afd", (-28546, -3795, -11341)),
    ("02115", 9991808, 154, "4d02a5ec77d22cdcf4c4b75902099b5539eaaad79f2a60675a1a5dab5ceab881", 29975424, "45ad4be7a6c01b1992b0719c0298f3b5648fcf14baf23b55c4d8d4ab185b3e4c", (-22876, 23303, -17978)),
    ("02119", 10475648, 155, "7a177b5280dd87848b051677f8c52369d1e3eeec1c448d29897c7afb4ad88696", 31426944, "36b5ec66e0604a623328506135222ee74273b47d1feb2adae23eb07dae0322c7", (-15365, -24666, 12216)),
    ("02121", 10514048, 153, "7f04a8a33f54d25c8fb2cedbb3375560b7927cce32a681e6f95d5a50cf8ee4e8", 31542144, "add207313b9426e791e92468a061a52a45fae0a563e61fd583c91d79676fd77f", (22083, 31803, 17043)),
    ("02134", 9868928, 152, "444774e92d5010e7990cc4ad4ef2700b3b5caa0cc1fbdef7bbe49b6186088e9f", 29606784, "5057a0af234f021918e2a05f4c1b26719f6d0c9c6f9d1addc33aade198fe6eba", (-9530, 28557, 25885)),
    ("02139", 10636928, 155, "cfcf61b33b362adbd5f661ab485ce087f714d635266eec2b50f297bfb159154a", 31910784, "c6689813100fce9e3a237056972028db9a622082bf53756de508ceb2b374fe4a", (-25104, 17238, -32572)),
    ("02142", 10398848, 153, "d2e3493b6f5fc680edc57346e98771d20b2e740aed78fb104f6fd15c2471ca4a", 31196544, "8e8327e174667caea2ee109b7cc81cbf4ef3ec8a0f82144f43d5e1e404561e1a", (-7680, -4026, 28183)),
    ("02167", 9891968, 153, "230131ebae28c8ef2fcc1f9bb2facc4d51023faf04a57086eca033e869809b06", 29675904, "3ae1acadecf17bb0af9fb03a1fb93804319d25090f341e7724244a17818a0553", (-16112, 30519, 24115)),
    ("02220", 10483328, 155, "2d66ca38ad504454f7386bdc23a80e2b21b3517716ca85b81631ea744d6493ba", 31449984, "971c06cffe4ac306aec1f4ac45344823d84020a1f9c25dcff7c6137e3cfab6c3", (-13061, 12225, -11674)),
    ("02274", 10360448, 153, "c13ac15f484a1b814e3d4b2052f3e1c7d087ad877d848d60fdf442223cbe2cef", 31081344, "e6bb1f0163751298c1ed5180183e5dfa993582ddc0c0e64cb4703c1099b5bc6d", (-6544, 4779, -17259)),
    ("02285", 11059328, 156, "c3b7b4894e201cec0f41388bf1ce3f66cc6cb3549aa00f9268f6ff3a4cd6d528", 33177984, "9d231bf4e08732e9b83eeb1d483b5266cbdf7bc9dfa671f686387dd96df56707", (-20251, -11629, -32080)),
    ("02321", 10260608, 154, "e76f66db86dfa8a0969dbae728f144ee87ad0fa1bac409fd6894be87413e6a38", 30781824, "7953052207963e823b3eb5f8d4a99ea88c05b479d7131276d63f8bd16c2d23f6", (20450, 22658, -18649)),
    ("02359", 9792128, 155, "377e4b319f52181c53f2ebfeeafc9d13b1743a1ad0f5cfa5064d5bb5924cfef9", 29376384, "89477fef116d3e66605da016d58fecf74b4dab3d209d806827eeb0f606a8a597", (-20721, -14976, -15720)),
)


def record_rows():
    keys = ("record", "frames", "hea_bytes", "hea_sha256", "dat_bytes", "dat_sha256", "checksums")
    return [dict(zip(keys, r)) for r in RECORDS]


assert [r[0] for r in RECORDS] == GAIN35_RECORDS[::SELECTION_STRIDE]
assert all(r[4] == NSIG * r[1] for r in RECORDS)
