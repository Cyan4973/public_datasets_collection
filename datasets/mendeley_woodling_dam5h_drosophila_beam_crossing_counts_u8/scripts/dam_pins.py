"""Pinned facts about Mendeley Data 8633hm46p5 version 1 (Woodling et al.,
DAM5H Drosophila activity monitor files, CC BY 4.0).

All values were read on 2026-12-23 from the central directory of the bulk zip
(https://data.mendeley.com/public-api/zip/8633hm46p5/download/1, which answers
302 to a presigned S3 object 8633hm46p5-1.zip) by a range GET of its tail.
"""

DATASET_ID = "mendeley_woodling_dam5h_drosophila_beam_crossing_counts_u8"
SERIES_ID = "dam5h_ct_beam_crossings_per_minute_u8"
MENDELEY_ID = "8633hm46p5"
VERSION = 1
DOI = "10.17632/8633hm46p5.1"
TITLE = "Sex- and strain-dependent effects of ageing on sleep and activity patterns in Drosophila"

ZIP_NAME = "8633hm46p5-1.zip"
ZIP_SIZE = 36008716
ZIP_ENTRIES = 29
CD_OFFSET = 36004209
CD_SIZE = 4485
# sha256 of bytes [CD_OFFSET, ZIP_SIZE): central directory + 22-byte EOCD.
CD_TAIL_SHA256 = "18745002feaa9cf7797302ad7e49d3aaeb6b5f07eb271b955fc97a6fac291015"

PREFIX = TITLE + "/"

# member (without PREFIX) -> (crc32, compressed size, uncompressed size,
#                             local header offset); all deflate, flag 0x0808.
MEMBERS = {
    "All_Lifespan_Data_Raw.csv": (0xA568F803, 1774, 14673, 0),
    "AnalysisScript3_DAM_CompileAnalysedData_Woodling.R": (0x547BEC77, 1796, 14383, 1934),
    "AnalysisScript1_DAM5H_CT_Woodling.R": (0x62D29F02, 1066, 2775, 3915),
    "CS_Monitor4.txt": (0x407B7322, 1477800, 12393810, 5151),
    "CS_Monitor3.txt": (0x3821F957, 1230651, 12340367, 1483101),
    "CS_Monitor6.txt": (0xDD547444, 1029039, 12313893, 2713902),
    "CS_Monitor5.txt": (0xACE810E9, 1584903, 12475564, 3743091),
    "CS_Monitor2.txt": (0x490C5977, 1217305, 12320954, 5328144),
    "CS_Monitor7.txt": (0xAA7E848E, 1102154, 12317627, 6545599),
    "CS_Monitor8.txt": (0x81FF7C20, 1271488, 12354085, 7647903),
    "Dah_Monitor7.txt": (0xCA3400A6, 1699242, 12593908, 8919541),
    "Dah_Monitor8.txt": (0x5AFB0BF6, 1584309, 12583866, 10618934),
    "Dah_Monitor9.txt": (0x1525D0F9, 1690900, 12603997, 12203394),
    "Dah_Monitor11.txt": (0x06F609A1, 1487320, 12664052, 13894445),
    "Dah_Monitor10.txt": (0x38180443, 1737312, 12716528, 15381917),
    "w1118_Monitor2.txt": (0x0E9A05BD, 1467373, 12427050, 17119381),
    "Dah_Monitor12.txt": (0x821DFA3B, 1274510, 12613518, 18586907),
    "CS_Monitor9.txt": (0x37C458A6, 1401910, 12392194, 19861569),
    "Dah_Monitor5.txt": (0x1D9FE786, 1745921, 12592900, 21263629),
    "Dah_Monitor6.txt": (0xF4175C20, 1746901, 12619770, 23009701),
    "w1118_Monitor3.txt": (0x64ECC92A, 1721547, 12479833, 24756753),
    "w1118_Monitor4.txt": (0x1B3E4063, 1771125, 12517026, 26478453),
    "w1118_Monitor6.txt": (0x7DCF2584, 1411666, 12440342, 28249731),
    "w1118_Monitor5.txt": (0x9CB60B9F, 1819409, 12538615, 29661550),
    "w1118_Monitor7.txt": (0xAADF3406, 1508319, 12456817, 31481112),
    "w1118_Monitor8.txt": (0xB669271C, 1597216, 12421673, 32989584),
    "w1118_Monitor9.txt": (0x19DF6474, 1411374, 12388165, 34586953),
    "AnalysisScript2_DAM_Activity_Sleep_Woodling.R": (0x32A5870B, 5130, 24677, 35998480),
    "All_Monitor_Info.csv": (0x44FF0026, 264, 1446, 36003790),
}

# Monitor files in output order: strain batch (as listed in
# All_Monitor_Info.csv), then monitor number.
STRAIN_ORDER = ["CS", "w1118", "Dah"]
MONITORS = (
    ["CS_Monitor%d" % n for n in range(2, 10)]
    + ["w1118_Monitor%d" % n for n in range(2, 10)]
    + ["Dah_Monitor%d" % n for n in range(5, 13)]
)
MONITOR_INFO = "All_Monitor_Info.csv"
MONITOR_INFO_HEADER = [
    "monitor_ID", "genotype", "age", "sex", "treatment",
    "data_analysis_start_date", "number_days_analysed",
]

# TriKinetics DAMSystem3 monitor-file layout (tab-separated, 42 fields), as
# named in AnalysisScript1_DAM5H_CT_Woodling.R. 0-based indices.
N_FIELDS = 42
F_INDEX, F_DATE, F_TIME, F_STATUS, F_EXTRAS, F_MONITOR, F_TUBE, F_TYPE, F_UNUSED, F_LIGHT = range(10)
F_CH0 = 10
N_CHANNELS = 32
DATA_TYPE = "CT"
OK_STATUS = "1"

# A channel (tube) is emitted only if its CT run has at least this many
# non-zero minutes; channels below it are empty tubes or flies dead from the
# start. Everything else (including flies that die mid-run) is kept whole.
MIN_NONZERO_MINUTES = 10
MIN_DISTINCT_VALUES = 3
MAX_VALUE = 255

MONTHS = {m: i + 1 for i, m in enumerate(
    ["Jan", "Feb", "Mar", "Apr", "May", "Jun", "Jul", "Aug", "Sep", "Oct", "Nov", "Dec"])}


def member_name(short):
    return PREFIX + short


def monitor_member(monitor_id):
    return PREFIX + monitor_id + ".txt"


def monitor_number(monitor_id):
    return int(monitor_id.split("_Monitor", 1)[1])


def sample_name(monitor_id, channel):
    return "%s_ch%02d.bin" % (monitor_id, channel)
