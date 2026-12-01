"""Pinned facts for the head-up-tilt group of PhysioNet CVES 1.0.0.

Resolved on 2026-11-30 from the anonymous S3 listing of
s3://physionet-open/cves/1.0.0/data/head-up-tilt/ (sizes and S3 ETags), the
release RECORDS file (68 unique head-up-tilt records, each listed twice), and
the 68 WFDB headers (fetched and hashed). All 68 stay pinned so RECORDS can be
checked exactly; only the 36 records s0064-s0295 are downloaded and built. The release SHA256SUMS.txt lists only
three documentation files (no .hea/.dat), so each .dat is pinned by its size and
its S3 ETag (MD5 of the 8 MiB multipart parts; plain MD5 for the two files below
8 MiB), verified on s0164 (2 parts) and s0210 (single part) during authoring,
plus the WFDB 16-bit checksums of all 10 signals carried by the pinned header.
Shared by download, build and verify; the decoders themselves are independent
(cves_build.py and cves_verify.py).
"""
from __future__ import annotations

import re

DATASET_ID = "physionet_cves_hut_tcd_mca_velocity_i16"
SERIES_ID = "cves_hut_mca_bfv_wfdb_code_i16"
NATURAL_RECORD_KIND = "complete_head_up_tilt_recording_single_mca_tcd_channel"
BASE_URL = "https://physionet-open.s3.amazonaws.com/cves/1.0.0"
GROUP_DIR = "data/head-up-tilt"
LICENSE_PAGE_URL = "https://physionet.org/content/cves/1.0.0/"
LICENSE_VIEW_URL = "https://physionet.org/content/cves/view-license/1.0.0/"

SHA256SUMS_BYTES = 275
SHA256SUMS_SHA256 = "cf99b312e98e6d9c1358d3923ed2fb47bdd03be3da6bb20c49b95d6a76f4f0f2"
RECORDS_BYTES = 23312
RECORDS_SHA256 = "6d4f65e643142e42a1094512df5d8ad528198502d4a029fc35d479a9b81bc0e6"
# Conversion notebook (listed in SHA256SUMS.txt): documents that the head-up-tilt
# records were written by wfdb.wrsamp(fmt='16') from 10-channel big-endian
# float32 LabVIEW files, with calibration factors applied only to abp, o2, co2.
NOTEBOOK_NAME = "conversion/convert-final.ipynb"
NOTEBOOK_BYTES = 38785
NOTEBOOK_SHA256 = "35a6454e712fccceeead38315eabcec40abdfc5d696cdd9d20fbf4073e142b8d"

S3_PART_BYTES = 8 * 1024 * 1024

SIGNAL_NAMES = ("marker", "ecg", "abp", "mcar", "mcal", "radi", "thermst", "flow_rate", "o2", "co2")
N_SIGNALS = 10
SAMPLING_HZ = 500
KEPT_CHANNELS = (("mcar", 3), ("mcal", 4))  # by name; indices are asserted from each header
MCA_UNITS_LABEL = "cm/s"

# Activity rule (pinned 2026-11-30 from a range-request probe of four 3,000-frame
# windows per record: active MCA windows spread >= ~450 DAQ steps, flat or
# disconnected-probe windows <= 25 DAQ steps).
# The source floats lie on the 16-bit +/-10 V LabVIEW DAQ lattice
# DAQ_STEP_VOLTS = 20/65536 (residual <= 0.40 step after inverting the WFDB
# affine map), so one DAQ step is gain * DAQ_STEP_VOLTS stored codes.
# A 60 s window (30,000 samples, full windows only) is active when its
# 5th-95th percentile spread (order statistics at 0-based ranks 1,500 and
# 28,500 of the sorted window) is at least ACTIVE_MIN_DAQ_STEPS DAQ steps
# AND its median (order statistic at 0-based rank WINDOW_MID_RANK) sits at
# least ACTIVE_MIN_MEDIAN_DAQ_STEPS DAQ steps above the WFDB baseline
# (328 steps ~= 0.100 V above 0 V on the DAQ). The median condition rejects
# probe-loss dropout windows, where the TCD envelope output falls to ~0 V
# for most of the window while short pulsatile bursts keep the spread large.
# Window medians on the kept channels are bimodal (measured 2026-11-30):
# dropout windows at <= 0 V (most within +/-20 mV), none in (0.02, 0.245) V,
# all others >= 0.245 V, so the threshold decides no borderline window.
# A channel is kept when at least 3/4 of its windows are active and it has at
# least MIN_DISTINCT_CODES distinct stored codes.
DAQ_STEP_VOLTS = 20.0 / 65536.0
WINDOW_SAMPLES = 30000
WINDOW_LO_RANK = 1500
WINDOW_MID_RANK = 15000
WINDOW_HI_RANK = 28500
ACTIVE_MIN_DAQ_STEPS = 100
ACTIVE_MIN_MEDIAN_DAQ_STEPS = 328
# Disclosure only (not a keep criterion): near_zero_volt_fraction counts values
# with |code - baseline| < NEAR_ZERO_VOLTS * gain, i.e. within 20 mV of 0 V.
NEAR_ZERO_VOLTS = 0.02
KEEP_MIN_ACTIVE_NUM = 3
KEEP_MIN_ACTIVE_DEN = 4
MIN_DISTINCT_CODES = 256
LATTICE_CHECK_VALUES = 100000  # diagnostic: max DAQ-lattice residual over the first N values

# Scope: one TCD output regime only. The 68 head-up-tilt records split into
# two non-overlapping instrument setups at the subject-number gap s0295/s0305:
# s0064-s0295 (36 records) hold each envelope value for 10 samples (50 Hz
# update at 500 Hz), header gains 8,144-22,938 (DAQ step 2.49-7.00 codes);
# s0305-s0402 (32 records) change every ~4 samples (~125 Hz), gains
# 25,605-159,774 (step 7.81-48.76 codes). Only the first regime is collected.
# RECORDS must still list exactly the 68 pinned records; the kept records are
# those with subject number <= MAX_SUBJECT_NUMBER.
MAX_SUBJECT_NUMBER = 295
EXPECTED_KEPT_RECORDS = 36

# Pinned regime assertion, checked for every kept channel in build and verify:
# (a) header gain in [REGIME_GAIN_MIN, REGIME_GAIN_MAX);
# (b) envelope hold period == REGIME_HOLD_SAMPLES, defined as the lag in
#     [HOLD_LAG_MIN, HOLD_LAG_MAX] maximizing the autocorrelation of the jump
#     indicator over the whole channel (jump at n when |x[n] - x[n-1]| >
#     HOLD_JUMP_DAQ_STEPS DAQ steps; ties go to the smaller lag).
#     Measured: 10 on all 57 kept s0064-s0295 channels, 4 on all 58 s0305+
#     channels. (The alternative "most frequent jump interval, jumps > 8 DAQ
#     steps" is not robust here: in-hold noise makes the mode 1 on 12 kept
#     channels, so it is not used.)
REGIME_GAIN_MIN = 8000.0
REGIME_GAIN_MAX = 25000.0
REGIME_HOLD_SAMPLES = 10
HOLD_JUMP_DAQ_STEPS = 15
HOLD_LAG_MIN = 2
HOLD_LAG_MAX = 40

# Realized rule outcome on the kept records (2026-11-30), pinned: build and
# verify require the activity rule to exclude exactly these 17 (record,
# channel) pairs: 15 with zero active windows, plus s0204 mcal (29/41) and
# s0205 mcar (15/42), excluded by the median (probe-loss dropout) condition.
EXPECTED_EXCLUDED: tuple[tuple[str, str], ...] | None = (
    ("s0184-head-up-tilt", "mcar"),
    ("s0194-head-up-tilt", "mcar"),
    ("s0203-head-up-tilt", "mcar"),
    ("s0204-head-up-tilt", "mcal"),
    ("s0205-head-up-tilt", "mcar"),
    ("s0207-head-up-tilt", "mcar"),
    ("s0210-head-up-tilt", "mcal"),
    ("s0215-head-up-tilt", "mcar"),
    ("s0221-head-up-tilt", "mcal"),
    ("s0225-head-up-tilt", "mcal"),
    ("s0225-head-up-tilt", "mcar"),
    ("s0227-head-up-tilt", "mcar"),
    ("s0230-head-up-tilt", "mcal"),
    ("s0232-head-up-tilt", "mcar"),
    ("s0242-head-up-tilt", "mcar"),
    ("s0277-head-up-tilt", "mcal"),
    ("s0277-head-up-tilt", "mcar"),
)

RECORD_PINS = (
    # (record, hea_bytes, hea_sha256, dat_bytes, dat_s3_etag, nsamp)
    ("s0064-head-up-tilt", 837, "5aaed477fca7f7d8f8d70c84fc5cf5e7cd2e752ca55046fe8019192122612c84", 23618000, "78e61916222404f1021d78eae8885a44-3", 1180900),
    ("s0164-head-up-tilt", 840, "af29d56a1ec095605318b431d2f95433a864f6d8df9a79bb40a93aa4fabb6291", 14539000, "4a527890f5662925fb9f266db6f5c82e-2", 726950),
    ("s0165-head-up-tilt", 803, "0c807292e578bd16394ba4fd3ce74b6734727419e0c916be86d43504c8da9205", 26342000, "e2ca9dbe1b4c633f25483a8955102fd7-4", 1317100),
    ("s0172-head-up-tilt", 843, "2747bad80f9ceddd295e8188c480f0b62e78041dbaaf680a2fd313e12b85bb75", 26452000, "dc15f4e4b8c056a3f43ff63ce090a603-4", 1322600),
    ("s0184-head-up-tilt", 826, "25804ab896813989eb3d23141bc7ea3368d2114a6ea68f6ae45058b180a7e1c9", 23548000, "534dfd8259e8ef47589cc15bbdf99cbe-3", 1177400),
    ("s0194-head-up-tilt", 825, "b4a2aaf59f6ad453aafbf902c5ad299a2fbea71e1382acee88c0295ed5403f58", 23091500, "681f5f2e04cc6c8283016b303188ef80-3", 1154575),
    ("s0200-head-up-tilt", 821, "5ee1cf811cb775e4eea7fb266e364f6b381f7b749c0fcf9b3a5ad4052a22dc89", 28726440, "4ab84a18579bb949a173d34f38186c90-4", 1436322),
    ("s0203-head-up-tilt", 820, "ebe00d6f088813b94908a5433ccac4af816785e5e7663102b1694b7c8c52af81", 23312000, "8d9f3a218b6bd37b33d10fd14cc3400b-3", 1165600),
    ("s0204-head-up-tilt", 814, "f75107caa45bec4cae62853bd0a5838e8163c081b918ffcd1fb36ff8da076b04", 24843500, "11bec801d9d4ca654d5b8a5772c30fa3-3", 1242175),
    ("s0205-head-up-tilt", 830, "06fa259443a4ab565a66a16543988344f4c83ac727fca7054d409e870421915a", 25769000, "1c593e8296caee69410b96cd68af5ed8-4", 1288450),
    ("s0207-head-up-tilt", 838, "6ce400263e441c8d65b0ac28ce00ea8929c6646279c3ce1a068cad4dc92a4cda", 31533000, "175fd6be5cd58345522d3ade1e8efb9d-4", 1576650),
    ("s0208-head-up-tilt", 835, "259bfac636aeb20f9fd8fe5509a009e00c61d3c5e51a5778147493b3ed6be229", 25263000, "121db35fe2457d37cbb8221213ae26b3-4", 1263150),
    ("s0210-head-up-tilt", 828, "4acb7f7cbe9b12584a3d2ada5b9a31473a236dbfc78826c5a700764467c3da2c", 6866000, "ca2b3c3707976c7f3e0c63228025f67f", 343300),
    ("s0212-head-up-tilt", 830, "3d734c45f273f2a30d70a455b83926dbd532ed4e0231caa7659e318687d261cc", 23466000, "38dd41886642b10fb8167384a557418b-3", 1173300),
    ("s0213-head-up-tilt", 820, "b2035955d3952dd6f666da29478bb7107a995e2065bdc2b5dead21535ead439d", 24852000, "793243df53e161d9a53d7290edb01ec1-3", 1242600),
    ("s0214-head-up-tilt", 839, "3531cf2ff74a1dfde2b9b491a8a756f1b0958be9db49996d87e997d92cdb5946", 27895000, "bbfcdab146f23cf6691e5e2a1ce99e87-4", 1394750),
    ("s0215-head-up-tilt", 836, "9dc8c1192aea43621af34ee77ab21dba61f91b68c278b76b5e8fd0b2739d30a0", 24631460, "05383b2c58bec2fcb37fab1c6bfe366b-3", 1231573),
    ("s0218-head-up-tilt", 848, "41da20aba551fb0269dbefd0578682a4a544044f41e464bf6ad1cd66a6ba8b9a", 26339180, "5307a38c501f36cff53ad1c09c616ff3-4", 1316959),
    ("s0221-head-up-tilt", 791, "ebeeb436ee7004ab7ba33b8c3e59a7873f87cd4eaf2c1b757fd571103b49ca9e", 33017000, "a10077be042615a833cb584d504f71c0-4", 1650850),
    ("s0225-head-up-tilt", 809, "7a431e4e23a86e3fdcb7f88cb88594389d19c8df1d5501e79eb36ade3609d0ba", 15530000, "46295bc543bccd69249184941467693f-2", 776500),
    ("s0227-head-up-tilt", 840, "a5793fccb16b66b78e8dd295323410bb853dbcb5a42bb3c19909b2ce7ff6a7f2", 24310000, "d70051e96e9243ea4e662d03431845dc-3", 1215500),
    ("s0228-head-up-tilt", 822, "253c955a5f2d9d1467a8553679d54bcb7f8be96c55f6a0c798408d1c34ff51d2", 24818740, "42515ad44f62427ac842d5429918c9fb-3", 1240937),
    ("s0230-head-up-tilt", 837, "1b3b7c5fe53e6de1bd6563107d3779f86cc8f0cb2a5ed83bdb72163f57cadd2c", 7630000, "9c13a963a0fddda2c66ab496e3ad1047", 381500),
    ("s0231-head-up-tilt", 831, "53e5a630760a86070927b00223854eaf3283fd47685dc2681007b8124e3e0ac3", 23962000, "1e78047fd430b468258f0a64f4e463e3-3", 1198100),
    ("s0232-head-up-tilt", 841, "5d4153beccfb23c6449fe56d6d30923a0a80cbbf96509751f029acf2e39d7f27", 25146420, "f291a7a26517f96c46f68c326683a172-3", 1257321),
    ("s0239-head-up-tilt", 853, "08b72b9558a85e79c2ca85e74db63238cbaa8b27c34507c7d1d29e5eec7c172b", 23677000, "29010e8a2314d5b4c415bb7787eed6f3-3", 1183850),
    ("s0240-head-up-tilt", 839, "e93d9b46de30317ca69a4b5eec2789746ad1be91f4fe32cc2f4a843e5134e547", 25128000, "5214edfd1f70b21bafd9f4b32ff9051f-3", 1256400),
    ("s0242-head-up-tilt", 815, "b460079c9d74c3ee0639c6ad75cc2946e86ab8a672f40dfc011aff93e473d0ae", 22903000, "921c6b11505698e9481d63b9ff30e7ce-3", 1145150),
    ("s0243-head-up-tilt", 838, "c721bb686eb99294a95d924342dca1f02879bddae3b630d1690a43ea7ba32df1", 23682940, "9ca4bde3ca358566bb7de238ebff5fd1-3", 1184147),
    ("s0244-head-up-tilt", 842, "80dc055a6545665bfd673c9415f3ffcfac8b0a3b49df816455fb0d53289d690b", 24410860, "92a98ef619f3dec507ef6b008e5e07cc-3", 1220543),
    ("s0246-head-up-tilt", 850, "7ca14ef040a97e80ce5a1a7d866815dd5ceda2b7e814952978a288fe50a94cd6", 25128000, "01677628ad0ea96754f475dfa22e66d0-3", 1256400),
    ("s0247-head-up-tilt", 824, "61dc550b074e56b8158a3d350b495f96d3f04224287f166820ceac284a3f3bcf", 20055000, "12f02a994981769acc73a8751797749c-3", 1002750),
    ("s0248-head-up-tilt", 835, "d8a52f8c53c3bb6a7843b4963630367d50a19b50dd81fc5afed55344c48249e5", 28562960, "beef332d01e54350576a432d3284d4fc-4", 1428148),
    ("s0261-head-up-tilt", 835, "b6b7e66b7592eee06fd3cb5eb1f160efa7ecdc28ebf1e53a82af8238f222654c", 20145000, "30fae84c6644715ab29a7e9384e8393a-3", 1007250),
    ("s0277-head-up-tilt", 836, "18ee6ab41471f234ead1de3da69a1ab1d9b023b6ec699b755142ce21b39eca5a", 17070000, "02ff00fcd11e0c1fa68b22f7cccfa792-3", 853500),
    ("s0295-head-up-tilt", 825, "bca9f9fefe9fcd62e7d0224d1c76e26a2d0f573f1e536563bee7501745a49e1e", 29463620, "260279880c67261b7f5f71e275012af9-4", 1473181),
    ("s0305-head-up-tilt", 831, "82fb147c31dd5379d10ca3a06dd4bcb6a80bedd6f5304b548a2545f709de1740", 22976000, "f4a3f3963684ce51184076b1a6da3f6b-3", 1148800),
    ("s0321-head-up-tilt", 832, "b9a0fe60fa0901351a7981c155fe4fd8f72fcbdd20833a5c8422f49e5b91e3c4", 22667000, "1cc22e998dd7656e56081bcc564d0e83-3", 1133350),
    ("s0322-head-up-tilt", 830, "8ca1f8e3b9e066433e4437c25ebde23162385800120284c5e5a049ae018a17d7", 24138000, "1797014ca72d496370340aa782412830-3", 1206900),
    ("s0324-head-up-tilt", 835, "104cb9da3fb57f795dc347607a74785ab61cc857b5b8e437bca6c052c85f3a1c", 20098000, "c9afdada7037def93716c51fd62e7eb7-3", 1004900),
    ("s0331-head-up-tilt", 840, "211ac1fefd2d107c57c973b440c90ea62dd2c850aa39b7013775157139f81b15", 23054000, "5d4f2af2317da0b94a4f63e03fec07f4-3", 1152700),
    ("s0332-head-up-tilt", 825, "afd97b86adfb99da6790e6d68394c82ee24041f8f117f23f19639b89cf0c2246", 22081000, "4cc641367d39a2b7aa3e3b2d2b02e583-3", 1104050),
    ("s0334-head-up-tilt", 814, "ca0859a3b42bb440bb7e4cf5625c7cff65bae10d851481ea68f4bd9f79db9306", 25948020, "988991cbd7cd25025b67ded82b7ef723-4", 1297401),
    ("s0336-head-up-tilt", 840, "1cdd5fbd93cc42a0dff71280bb6f2640a242ee93c04692807940b40b3d0d375f", 29004860, "7f6791617ef621de34d7254fc4ad34f5-4", 1450243),
    ("s0337-head-up-tilt", 834, "7aa151673f71d68403152f90592d990d576c3e42d3d621edad78588006689027", 17827000, "6a0dcda88f2c2217396f7cca214f5e5a-3", 891350),
    ("s0340-head-up-tilt", 837, "c0700074b41b7c71b4c77dc05f99e29350d6da5837c6a07653ab77fc3859d06d", 19685000, "7b0328ac7cb5763d0ed1aab2e5e693cb-3", 984250),
    ("s0343-head-up-tilt", 848, "392d18d6a42ba505c83a97aad2e9be00b4a2956fca0fd1b6d98f7c082968f0fa", 23151000, "01227e28fbcf9ec8cdadb73070936b35-3", 1157550),
    ("s0348-head-up-tilt", 832, "d6e9eb761294168682cede87357e5afadd7dc8e97f5e5205c08e42a95c5f5009", 22624440, "b314064f667b2f63b999ebfa6da5cf47-3", 1131222),
    ("s0351-head-up-tilt", 833, "c05c2a78faaa9a4189b33d433860758a6b37af62e5985afe7efe1ad9cd5b5d84", 23196000, "a5ebb34ebdbe9644f126390faa095542-3", 1159800),
    ("s0352-head-up-tilt", 831, "f2f1c967e3769918092f13ea75b879d62f8f7b763f685099d6abf4be4bc305f9", 24620000, "3cd66c1f96010cb9a7819090675bc754-3", 1231000),
    ("s0353-head-up-tilt", 815, "7aa19b3c89dc76746e10ff091f6a19376d741ceffafb332093c68fa2f828f09a", 24436780, "47cced3696ae43dce4ca54615b6a8b29-3", 1221839),
    ("s0354-head-up-tilt", 840, "23559e08dee3743e6600d351014005d8dfca7ed7818e74c5022b2dd1c7655225", 23531000, "231414213e5dc577978f5c5fdaa4037d-3", 1176550),
    ("s0355-head-up-tilt", 827, "370e6fcdd4b097fc1f8fea337f85eab3c892d24f2b12d0af7533724ed9b317b0", 22464000, "5ab4348dbabeb3580ab3b26b811f717a-3", 1123200),
    ("s0358-head-up-tilt", 839, "2d280e4240ec7ef99225834efb031e10977ab6030d38d9f13286ad39c7154db7", 21577000, "e36ca6e9e92674ce8a376488fef2a783-3", 1078850),
    ("s0361-head-up-tilt", 821, "d08a65de88ad4f2564877ca2e47fd610db09154faf5b5283986c13ca45eb3d1c", 19357000, "88dfdd5ea4a7c0a9fac2167a8b81e77c-3", 967850),
    ("s0363-head-up-tilt", 831, "a07533d8b521847c89fbbafe52e350f1c1447545a6a72c24bf590ef21d0adeca", 21403000, "2df3f1ae360d7339c73492a7dd30067a-3", 1070150),
    ("s0364-head-up-tilt", 836, "492252f0a1bc6ca1a9c4f90ac5c518d9b20eb40bf6eed84e72e863df64852c9a", 23080000, "7742c0933e7dc5f6b5f31da918848cda-3", 1154000),
    ("s0371-head-up-tilt", 839, "0453ea3613980e68d89fd8687f6269320ee2f0f00f864a8124441161b762f33d", 15803000, "d40872f26dd9b07d202d02ed45214440-2", 790150),
    ("s0374-head-up-tilt", 827, "1d5db4f4306c9a41c4c3379e28aebdcad6fdea9e04ca764237c4c57d71e0e886", 21850820, "eda28c52f001941956ef07289bf450df-3", 1092541),
    ("s0376-head-up-tilt", 835, "648bc53643ce6fac6e09f362e18660d26f0a45eb87fd30067a85025a424397ef", 21148000, "56953321b257866e73fce5c94d048832-3", 1057400),
    ("s0378-head-up-tilt", 838, "e3b76cc2077e00118e0ad253f0dfa2e014a28c312844d83e5db7b4d6943f8059", 20683000, "3ca3b77a93eada35ec276d4718fd751b-3", 1034150),
    ("s0379-head-up-tilt", 823, "2e9628511174068325bd217d0765062f638759345f21b23abd2b9049c1165544", 20568540, "9d1a00e6ceafcc793dca94fc37043ef2-3", 1028427),
    ("s0380-head-up-tilt", 826, "1e1966c103aacffa4fa15f6e9ff73d91c4bb0206309ab2e40cdd55cdf9c001ed", 20998000, "325a986614270ab0ed2b431c83e1c98c-3", 1049900),
    ("s0388-head-up-tilt", 830, "5503630b05ca48b08b9e242da20b6743a90177bcf73500eff89a6e5a3009a87c", 24026540, "fbcafbf76854d037679afd405f130273-3", 1201327),
    ("s0389-head-up-tilt", 834, "eed4e763b0050a8a01a4c832d67a2bdf11a0931baa774502fdbaba6de0e4fc85", 23526000, "e9f243bdf29285753bc6f3fdc8fe069a-3", 1176300),
    ("s0397-head-up-tilt", 813, "9e50fe420a53702e1b3cfe4b6af5ff1b1bca2bb8d2cf6e34e9d57bf543c97188", 23156400, "4704888978336568316b715df3ccad34-3", 1157820),
    ("s0399-head-up-tilt", 839, "4ffff714e20eaba3499e5c211d2e55e400adec9faf3be6b12d520e8b6a0c541f", 22069000, "cd7b9d2c7d43dbec68f040c49004373c-3", 1103450),
    ("s0402-head-up-tilt", 851, "9506332e199843e1a87f1b305f3d57c432625f0208f8fea3d66cf2521e36ff46", 15275000, "09148731a83c6edb06e95c792b737d0f-2", 763750),
)


def record_rows() -> list[dict]:
    """All 68 pinned head-up-tilt records (used to check RECORDS)."""
    keys = ("record_id", "hea_bytes", "hea_sha256", "dat_bytes", "dat_etag", "nsamp")
    return [dict(zip(keys, row)) for row in RECORD_PINS]


def subject_number(record_id: str) -> int:
    m = re.fullmatch(r"s([0-9]{4})-head-up-tilt", record_id)
    if not m:
        raise ValueError(f"unexpected record id {record_id!r}")
    return int(m.group(1))


def kept_record_rows() -> list[dict]:
    """The records collected: subject number <= MAX_SUBJECT_NUMBER (36)."""
    rows = [r for r in record_rows() if subject_number(r["record_id"]) <= MAX_SUBJECT_NUMBER]
    if len(rows) != EXPECTED_KEPT_RECORDS:
        raise ValueError(f"{len(rows)} kept records, expected {EXPECTED_KEPT_RECORDS}")
    return rows


def s3_etag(path) -> str:
    """S3 ETag of a local file uploaded with 8 MiB multipart parts."""
    import hashlib
    digests = []
    with open(path, "rb") as handle:
        while True:
            block = handle.read(S3_PART_BYTES)
            if not block:
                break
            digests.append(hashlib.md5(block).digest())
    if len(digests) == 1:
        return digests[0].hex()
    return hashlib.md5(b"".join(digests)).hexdigest() + f"-{len(digests)}"
