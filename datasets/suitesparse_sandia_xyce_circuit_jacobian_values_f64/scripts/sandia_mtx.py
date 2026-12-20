#!/usr/bin/env python3
"""SuiteSparse Sandia (Xyce circuit simulation) Matrix Market tarball validation, build, verification.

Pure standard library. Subcommands:
  list            print '<name> <tar_gz_bytes>' for every pinned matrix (all 192 of the Sandia group)
  check-download  validate downloaded tarballs (size, R2 ETag, tar member, banner, name header, size line)
  build           stream every <name>/<name>.mtx, drop exact and near duplicates, emit kept value columns as '<d'
  verify          independently re-derive every sample, the duplicate decisions, and index/manifest totals
  selftest        exercise both parsers and the duplicate rule on synthetic Matrix Market tarballs

Two primary series, never mixed:
  xyce_seq2003_jacobian_values_f64   2003 submission: adder/fpga/oscil/mult DC-operating-point and
                                     transient Newton-step sequences (14-significant-digit tokens, no
                                     explicit zeros)
  xyce_asic2006_jacobian_values_f64  2006 submission: ASIC_100k/100ks/320k/320ks/680k/680ks single
                                     Jacobians (17-significant-digit tokens, explicit stored zeros)

Duplicate policy (both build and verify, independently implemented):
  1. a matrix whose decoded value stream is byte-identical to an earlier kept matrix is dropped;
  2. within one circuit (adder, fpga, oscil, mult), a matrix is dropped as a near duplicate when at
     least NEAR_DUP_AGREEMENT of its stored entries (i, j, value) occur with the identical value at
     the same (i, j) in some earlier kept matrix of the same circuit. Matrices are visited in the
     pinned sequence order (init_adder1 first, then the numbered steps).
"""
from __future__ import annotations

import argparse
import array
import collections
import hashlib
import io
import json
import math
import re
import struct
import sys
import tarfile
import tempfile
import tomllib
from decimal import Decimal
from pathlib import Path

DATASET_ID = "suitesparse_sandia_xyce_circuit_jacobian_values_f64"
SERIES_SEQ = "xyce_seq2003_jacobian_values_f64"
SERIES_ASIC = "xyce_asic2006_jacobian_values_f64"
SERIES_ORDER = [SERIES_SEQ, SERIES_ASIC]
BANNER = "%%MatrixMarket matrix coordinate real general"
R2_PART_BYTES = 8 * 1024 * 1024
FILL_LIMIT = 0.80
MIN_DISTINCT = 100
NEAR_DUP_AGREEMENT = 0.80
EXPECTED_MATRICES = 192
EXPECTED_TAR_BYTES = 74176566

# Source: https://sparse.tamu.edu/Sandia?per_page=All (192 matrices) and every per-matrix page
# https://sparse.tamu.edu/Sandia/<name> (Num Rows, Nonzeros, Pattern Entries = stored entries incl.
# explicit zeros), probed 2026-12-19. Byte sizes and ETags from HEAD on the R2 redirect target
# https://pub-1f9bd583e51348959c3322c3e515483d.r2.dev/MM/Sandia/<name>.tar.gz (Last-Modified 2026-11-25).
# Order: sequence order within each circuit (init_adder1 is the 'first:' of the adder_dcop chain
# per the matrix-page notes), then the ASIC matrices.
MATRICES = [
    # (name, suitesparse_id, n, listed_nnz, stored_entries, tar_gz_bytes, r2_etag)
    ("init_adder1", 1108, 1813, 11156, 11156, 60871, "b35ca3a018cdff354546c7594bf007c1"),
    ("adder_dcop_01", 984, 1813, 11156, 11156, 60871, "949afc44728154456c836262df8f926f"),
    ("adder_dcop_02", 985, 1813, 11246, 11246, 101599, "d1a4c1f9e7f71fb916137df872ea1459"),
    ("adder_dcop_03", 986, 1813, 11148, 11148, 113624, "341b8abd6c9448b48a64594a03cd838d"),
    ("adder_dcop_04", 987, 1813, 11107, 11107, 116464, "902289e29906b115b6c2af82a4ccd486"),
    ("adder_dcop_05", 988, 1813, 11097, 11097, 116862, "f65a5d7c34e2b1024ebd4ad77a449e9d"),
    ("adder_dcop_06", 989, 1813, 11224, 11224, 117385, "74bcd958570fb79871412fd29d2ac493"),
    ("adder_dcop_07", 990, 1813, 11226, 11226, 118513, "912970401d5d84a858210dcdc66409bf"),
    ("adder_dcop_08", 991, 1813, 11242, 11242, 117595, "5575aefc05484740a698ea2a07949c1d"),
    ("adder_dcop_09", 992, 1813, 11239, 11239, 116528, "9fbd8fabd9c693c133b0bc408c6b491e"),
    ("adder_dcop_10", 993, 1813, 11232, 11232, 117461, "241a15c590194aa16f4c20ad1b511536"),
    ("adder_dcop_11", 994, 1813, 11243, 11243, 116999, "0af0b3e7ca58f2ec43f72e55bd210247"),
    ("adder_dcop_12", 995, 1813, 11246, 11246, 115416, "d3acaebc743e6727a8e808b85c4e310d"),
    ("adder_dcop_13", 996, 1813, 11245, 11245, 114664, "2c49329803313cad21fd9556b5965c8f"),
    ("adder_dcop_14", 997, 1813, 11246, 11246, 113391, "856e9a1c433c7ec2c50c127861ed9f55"),
    ("adder_dcop_15", 998, 1813, 11246, 11246, 112880, "91094c31f1fb1d62028946322121d55b"),
    ("adder_dcop_16", 999, 1813, 11246, 11246, 114204, "8e6cda2644ad181531b86f1f02d4a8bf"),
    ("adder_dcop_17", 1000, 1813, 11246, 11246, 114490, "5ec5b5e7b25311ea746ffbfc2935693f"),
    ("adder_dcop_18", 1001, 1813, 11246, 11246, 111994, "6bc2df55053f4433e4e3ac1cdef7ca60"),
    ("adder_dcop_19", 1002, 1813, 11245, 11245, 109432, "d38b0ebbe3aa8dcbc5afa1104a010261"),
    ("adder_dcop_20", 1003, 1813, 11246, 11246, 110860, "759a4881b129232f3473f5db382f6b5c"),
    ("adder_dcop_21", 1004, 1813, 11246, 11246, 109150, "de143f92d8db51fced08933d0b22be28"),
    ("adder_dcop_22", 1005, 1813, 11246, 11246, 105987, "6bb009185de8531da2c7c203f5bd21f1"),
    ("adder_dcop_23", 1006, 1813, 11246, 11246, 105357, "7b6675157f02c4fab160c0275f1920a0"),
    ("adder_dcop_24", 1007, 1813, 11246, 11246, 100723, "999274bcde80d788992160b6382974dd"),
    ("adder_dcop_25", 1008, 1813, 11246, 11246, 100150, "4ab3df09e740b710f435c8f91e9c8781"),
    ("adder_dcop_26", 1009, 1813, 11246, 11246, 105305, "6379bbab64e516f217e81386f8a0ba26"),
    ("adder_dcop_27", 1010, 1813, 11246, 11246, 101892, "1d30408bdfb3b93b2ba61a9c327d8bbd"),
    ("adder_dcop_28", 1011, 1813, 11246, 11246, 100172, "4e967ea3da2ad5169ceb788558a6cd6c"),
    ("adder_dcop_29", 1012, 1813, 11246, 11246, 101568, "7fb51a723adc4255e0878d595667953e"),
    ("adder_dcop_30", 1013, 1813, 11246, 11246, 100343, "f008f6339ec30c546307c0182cabb133"),
    ("adder_dcop_31", 1014, 1813, 11246, 11246, 96170, "5529b0509480d2c5a6ec6b23f73ec76b"),
    ("adder_dcop_32", 1015, 1813, 11246, 11246, 97644, "ff08f51b84576f751a575dc279b9b0e9"),
    ("adder_dcop_33", 1016, 1813, 11246, 11246, 99419, "b09834d00d6983709507bc2b86f32125"),
    ("adder_dcop_34", 1017, 1813, 11246, 11246, 97060, "e0ef7fdd2089bb70885e92411d5fa552"),
    ("adder_dcop_35", 1018, 1813, 11246, 11246, 99646, "b7279011029dbb68d32169841fdddb6e"),
    ("adder_dcop_36", 1019, 1813, 11246, 11246, 97217, "4f8ee67f924406fb58ad7366207d7185"),
    ("adder_dcop_37", 1020, 1813, 11246, 11246, 101616, "b3153df73a304cf2ef3d3903bc7af2fd"),
    ("adder_dcop_38", 1021, 1813, 11246, 11246, 99102, "448fa34a31e0afaa25f7f1954f55dcd5"),
    ("adder_dcop_39", 1022, 1813, 11246, 11246, 96142, "da6c86176da13e24aaa7633d684526e9"),
    ("adder_dcop_40", 1023, 1813, 11246, 11246, 93833, "e5540356bfc0e4e22a8021a665ef0f19"),
    ("adder_dcop_41", 1024, 1813, 11246, 11246, 93666, "beb5b07140995895381dfe44daffd407"),
    ("adder_dcop_42", 1025, 1813, 11246, 11246, 94310, "3cec57c4009b3f270b5870aed2b78648"),
    ("adder_dcop_43", 1026, 1813, 11246, 11246, 91923, "cf36694263fbface045b042ed8af285c"),
    ("adder_dcop_44", 1027, 1813, 11245, 11245, 91620, "220a87fd9fd1403bcb3870ac65bef1e6"),
    ("adder_dcop_45", 1028, 1813, 11246, 11246, 88751, "ba12884dc8a2991176d5701709604141"),
    ("adder_dcop_46", 1029, 1813, 11246, 11246, 88541, "3b4ed2db421ffed848bf4b1e47229043"),
    ("adder_dcop_47", 1030, 1813, 11246, 11246, 86460, "80188b6374e88a18016bee2d4c3aa2e1"),
    ("adder_dcop_48", 1031, 1813, 11246, 11246, 87894, "6d7abf03325aeb3192a42e9518115a99"),
    ("adder_dcop_49", 1032, 1813, 11246, 11246, 89293, "1c5d6675b378767c6677f3a50e87b0d6"),
    ("adder_dcop_50", 1033, 1813, 11246, 11246, 89817, "2e9c26081eab8e93facbe1ac52723a7f"),
    ("adder_dcop_51", 1034, 1813, 11246, 11246, 90220, "8d305478560a43cebe2dd92be4dde0ae"),
    ("adder_dcop_52", 1035, 1813, 11246, 11246, 89173, "4677cf1129d9067e243e0511834a61f7"),
    ("adder_dcop_53", 1036, 1813, 11246, 11246, 88999, "331f2319f737726fa5f465d1aa65e6d6"),
    ("adder_dcop_54", 1037, 1813, 11246, 11246, 89603, "4398c35f2e509e3ee6ff185fdf61d9f1"),
    ("adder_dcop_55", 1038, 1813, 11246, 11246, 88602, "b2b86a2d9bf180503a47ba4a05e8b527"),
    ("adder_dcop_56", 1039, 1813, 11246, 11246, 88537, "92f93aa48570aac6d761c945ab96b00f"),
    ("adder_dcop_57", 1040, 1813, 11246, 11246, 87274, "41427d5fe9481207a3744a15ac81bd57"),
    ("adder_dcop_58", 1041, 1813, 11246, 11246, 84756, "7963924912660189e1712c95636803cd"),
    ("adder_dcop_59", 1042, 1813, 11246, 11246, 83691, "1e988577c92db493da2a4949c803712f"),
    ("adder_dcop_60", 1043, 1813, 11246, 11246, 83118, "4ab8eb8e10e82fc95643a83944f92148"),
    ("adder_dcop_61", 1044, 1813, 11246, 11246, 82649, "828f1afaf6c6a32269ec1a5bc7db702b"),
    ("adder_dcop_62", 1045, 1813, 11246, 11246, 82615, "596a122d3e3eb842f15ccc6a31dba2c6"),
    ("adder_dcop_63", 1046, 1813, 11246, 11246, 82201, "d5ee8cc75e34241e065c64a4fd879e15"),
    ("adder_dcop_64", 1047, 1813, 11246, 11246, 82269, "72c1c3934c24ce173a790b3f2939f1d3"),
    ("adder_dcop_65", 1048, 1813, 11246, 11246, 82123, "7535cf8cfaeda88da29d3b76dd0a8d85"),
    ("adder_dcop_66", 1049, 1813, 11246, 11246, 82077, "1cc9af7fcdb523cec08e5c794372170e"),
    ("adder_dcop_67", 1050, 1813, 11246, 11246, 82102, "beff802a22eb99ddefc8f2af291fb0b2"),
    ("adder_dcop_68", 1051, 1813, 11246, 11246, 82209, "d982fe7635290ef4cba2abd01592dacc"),
    ("adder_dcop_69", 1052, 1813, 11246, 11246, 81893, "fd5d91fa14f270c3c5fc103e2306fe4a"),
    ("adder_trans_01", 1053, 1814, 14579, 14579, 131432, "cdc751385d4b51a76a4bf31222d79d7c"),
    ("adder_trans_02", 1054, 1814, 14579, 14579, 131444, "bd18dc999349529364a5b55db60d391f"),
    ("fpga_dcop_01", 1055, 1220, 5892, 5892, 29173, "a3dc4d1cd6179befae9a215c9635050b"),
    ("fpga_dcop_02", 1056, 1220, 5892, 5892, 61349, "5ea3bd78106ac0f4b2c17da25bde5900"),
    ("fpga_dcop_03", 1057, 1220, 5892, 5892, 62103, "044b981cdbdb42c1cbe1c04dc140b532"),
    ("fpga_dcop_04", 1058, 1220, 5884, 5884, 61875, "1946c20868286dbbb8f86eb38d34db38"),
    ("fpga_dcop_05", 1059, 1220, 5852, 5852, 61497, "dbc3f487e8d411e47cc915f01771ec2d"),
    ("fpga_dcop_06", 1060, 1220, 5860, 5860, 61763, "9d6e3c6d2f8c5245887bd69cebc9c5c0"),
    ("fpga_dcop_07", 1061, 1220, 5855, 5855, 61776, "db51682a4f8b52c819a1cdb7f329b300"),
    ("fpga_dcop_08", 1062, 1220, 5888, 5888, 62073, "881e7ae9f230fff3a1ba4d72b63184b2"),
    ("fpga_dcop_09", 1063, 1220, 5888, 5888, 61989, "01364ec227855c7e8a941cc441cba31e"),
    ("fpga_dcop_10", 1064, 1220, 5884, 5884, 61768, "c5bd9686896a3df7af0f8ba08248149b"),
    ("fpga_dcop_11", 1065, 1220, 5892, 5892, 61447, "8ef32944a33cd8cc61b9240d57c34b08"),
    ("fpga_dcop_12", 1066, 1220, 5892, 5892, 61569, "a11d742073e75b66a74e4177f1118654"),
    ("fpga_dcop_13", 1067, 1220, 5892, 5892, 61654, "7ed9279a8beb01910ccdff29365a4e5f"),
    ("fpga_dcop_14", 1068, 1220, 5892, 5892, 61804, "ba2026b15fe6265c9d2442270e062e74"),
    ("fpga_dcop_15", 1069, 1220, 5892, 5892, 61061, "a38a94b61b68bc9651473ba508ec70bb"),
    ("fpga_dcop_16", 1070, 1220, 5892, 5892, 60292, "babf00093af50c519352f90182ef5c5d"),
    ("fpga_dcop_17", 1071, 1220, 5892, 5892, 60260, "68683d9f57f74a1fe856dfe0cf93b246"),
    ("fpga_dcop_18", 1072, 1220, 5892, 5892, 59722, "4b4d38f322f6b363cb4c220ed9cc5c94"),
    ("fpga_dcop_19", 1073, 1220, 5892, 5892, 58627, "1af810be7b502c2fbea9486a7da16bda"),
    ("fpga_dcop_20", 1074, 1220, 5892, 5892, 57735, "41da88ee3b1c43729acee931f8b27e96"),
    ("fpga_dcop_21", 1075, 1220, 5892, 5892, 57602, "7511855ed6fb07c849e75643425126a4"),
    ("fpga_dcop_22", 1076, 1220, 5892, 5892, 57497, "b9b455747031cfac15a8a1151891aa00"),
    ("fpga_dcop_23", 1077, 1220, 5892, 5892, 57386, "3fbdfcdd1e564a63919574f6d23514b7"),
    ("fpga_dcop_24", 1078, 1220, 5892, 5892, 56785, "3818b2aee1317c30d79c93eeafcff448"),
    ("fpga_dcop_25", 1079, 1220, 5892, 5892, 56813, "d63103e34cda5ef98b037d7f2b6e49a7"),
    ("fpga_dcop_26", 1080, 1220, 5892, 5892, 56126, "bc8cb3300326c49d83f80a4a64ce3a37"),
    ("fpga_dcop_27", 1081, 1220, 5892, 5892, 55207, "b5497036445281a8eeea1193884ea29a"),
    ("fpga_dcop_28", 1082, 1220, 5892, 5892, 54970, "6555ac3e9e363027d543d44669b905cd"),
    ("fpga_dcop_29", 1083, 1220, 5892, 5892, 53582, "73b0e7da9b52db9af04e60fdeb8f4b87"),
    ("fpga_dcop_30", 1084, 1220, 5892, 5892, 53894, "8a83e6835f49d194d403df00c20811d7"),
    ("fpga_dcop_31", 1085, 1220, 5892, 5892, 53974, "4ed674cd4b9a97757a5cf54cf35ad246"),
    ("fpga_dcop_32", 1086, 1220, 5892, 5892, 54137, "da1718d6a385e59fb0fa0b277a00197e"),
    ("fpga_dcop_33", 1087, 1220, 5892, 5892, 53276, "9d9e050e5a4bc16bead0687888ed652e"),
    ("fpga_dcop_34", 1088, 1220, 5892, 5892, 53652, "69d227ae5c7308ac1b8177354514be82"),
    ("fpga_dcop_35", 1089, 1220, 5892, 5892, 51068, "eb15c406e134f52b8508f53c373d9a13"),
    ("fpga_dcop_36", 1090, 1220, 5892, 5892, 48744, "785e482dee3edbc4aa96d70c9fdb658e"),
    ("fpga_dcop_37", 1091, 1220, 5892, 5892, 49190, "a131e4f4c45945408ff5974bcfa7f4fa"),
    ("fpga_dcop_38", 1092, 1220, 5892, 5892, 47754, "acc20bebb5bb709197e0d1db319dc583"),
    ("fpga_dcop_39", 1093, 1220, 5892, 5892, 46624, "e51552d8438101d1d5f5fb253e1c10af"),
    ("fpga_dcop_40", 1094, 1220, 5892, 5892, 45974, "3c7920792e9041e7cd0091512a9dba01"),
    ("fpga_dcop_41", 1095, 1220, 5892, 5892, 45849, "e250b19fdec0a8053148448a1805507d"),
    ("fpga_dcop_42", 1096, 1220, 5892, 5892, 44894, "135f95a98880a3142ce4ce2760330621"),
    ("fpga_dcop_43", 1097, 1220, 5892, 5892, 44579, "20c8a4c268305fedefc92ceec4e80826"),
    ("fpga_dcop_44", 1098, 1220, 5892, 5892, 44272, "0896f0eeb97331cbbb4ac9cd7515afff"),
    ("fpga_dcop_45", 1099, 1220, 5892, 5892, 43802, "206904c87b905331e4a382b557cd1d97"),
    ("fpga_dcop_46", 1100, 1220, 5892, 5892, 43248, "c6f040e1c6fd353bc5d5ad5d66500050"),
    ("fpga_dcop_47", 1101, 1220, 5892, 5892, 43161, "60c16fca67af1e4f75ae9f5af7412774"),
    ("fpga_dcop_48", 1102, 1220, 5892, 5892, 42551, "334e844679531139fadb6b8880a6cfa4"),
    ("fpga_dcop_49", 1103, 1220, 5892, 5892, 41940, "bd4cbd3d2d7deda02115bee88e1bc361"),
    ("fpga_dcop_50", 1104, 1220, 5892, 5892, 42097, "35b61d54047862925018b56ba1293960"),
    ("fpga_dcop_51", 1105, 1220, 5892, 5892, 41406, "ddecef8d19c4dcdc07a5ecf3900c6259"),
    ("fpga_trans_01", 1106, 1220, 7382, 7382, 55852, "63e3dd2fed41238c8db862aa6dde66f9"),
    ("fpga_trans_02", 1107, 1220, 7382, 7382, 76667, "6452bfd8b4345b7dcb9e409b9acdad50"),
    ("oscil_dcop_01", 1112, 430, 1544, 1544, 9142, "8c52ef64ef28a1c278211e9d9a029d71"),
    ("oscil_dcop_02", 1113, 430, 1544, 1544, 13011, "82546eb97223ce296a23bc532fb05e0a"),
    ("oscil_dcop_03", 1114, 430, 1544, 1544, 13707, "5a89af8b645940e099da40ab8ff46e44"),
    ("oscil_dcop_04", 1115, 430, 1544, 1544, 13849, "33d9a0776be542a261c342559a984a8f"),
    ("oscil_dcop_05", 1116, 430, 1544, 1544, 14037, "7405d42351b9a4b8f91df80efed3c65d"),
    ("oscil_dcop_06", 1117, 430, 1544, 1544, 14116, "cb6c428cc7e922a0caf1dbd97d6f66d4"),
    ("oscil_dcop_07", 1118, 430, 1544, 1544, 14173, "892a1eddb7af12c4888b164ab6262771"),
    ("oscil_dcop_08", 1119, 430, 1544, 1544, 14262, "c280a958ab910fbcde480f670631a4c6"),
    ("oscil_dcop_09", 1120, 430, 1544, 1544, 14237, "c5b05a7e1368a610103b2bd439c98fd5"),
    ("oscil_dcop_10", 1121, 430, 1544, 1544, 14499, "30ef652db47177bac330482439b8a158"),
    ("oscil_dcop_11", 1122, 430, 1544, 1544, 14681, "bacaaa14de4398c981ba749665459324"),
    ("oscil_dcop_12", 1123, 430, 1544, 1544, 14916, "420093588b07a5100e1d12332d689193"),
    ("oscil_dcop_13", 1124, 430, 1544, 1544, 15113, "d4323246a194895724d035779472927d"),
    ("oscil_dcop_14", 1125, 430, 1544, 1544, 15130, "95c72f44c98fd9c067e696713d75ddb6"),
    ("oscil_dcop_15", 1126, 430, 1544, 1544, 15200, "f48f5138b400047de5aa01ce9079bf29"),
    ("oscil_dcop_16", 1127, 430, 1544, 1544, 15222, "fc5369178a6405766eb5b6d89319dc5a"),
    ("oscil_dcop_17", 1128, 430, 1544, 1544, 15204, "d2f95696862e802010e1d46a889836cf"),
    ("oscil_dcop_18", 1129, 430, 1544, 1544, 15278, "0d1767d4e185c9603eaa3d00ed3f2660"),
    ("oscil_dcop_19", 1130, 430, 1544, 1544, 15343, "2f881330454c164f3b9ae5ec5cab5654"),
    ("oscil_dcop_20", 1131, 430, 1544, 1544, 15252, "2e13ace4fc1711b709c9cf1f4e4208de"),
    ("oscil_dcop_21", 1132, 430, 1544, 1544, 15185, "a3adbd04e3db82a1795bf1b0815f5da6"),
    ("oscil_dcop_22", 1133, 430, 1544, 1544, 15219, "37d11c1e509a33f09b4e441e9184ca2f"),
    ("oscil_dcop_23", 1134, 430, 1544, 1544, 15282, "b67b4f35d3a96ab8abbc893145332532"),
    ("oscil_dcop_24", 1135, 430, 1544, 1544, 15217, "cf5e310d512a150241782da24f1370b9"),
    ("oscil_dcop_25", 1136, 430, 1544, 1544, 15255, "2c2a105b3fde44a6cb6c004f409401d2"),
    ("oscil_dcop_26", 1137, 430, 1544, 1544, 15201, "55cd4c4ca77da776b656684234a494b1"),
    ("oscil_dcop_27", 1138, 430, 1544, 1544, 15202, "3e93adf6b3894f6c58772fc4c94434f5"),
    ("oscil_dcop_28", 1139, 430, 1544, 1544, 15153, "0ff452d7b2a1dd4bf627da6448d7e658"),
    ("oscil_dcop_29", 1140, 430, 1544, 1544, 15146, "ca26bbc5a597c912e315f5aa9e9fbe63"),
    ("oscil_dcop_30", 1141, 430, 1544, 1544, 15164, "16cdee1814aaab6c5df4449feae540aa"),
    ("oscil_dcop_31", 1142, 430, 1544, 1544, 15152, "ca996d6a4cbf1556988f8caa271ddcc4"),
    ("oscil_dcop_32", 1143, 430, 1544, 1544, 15162, "393d345bf4c204cf4d4898b9f1b314c6"),
    ("oscil_dcop_33", 1144, 430, 1544, 1544, 15088, "d659cca2df2c061deebd055a043e62f6"),
    ("oscil_dcop_34", 1145, 430, 1544, 1544, 15132, "e60617aa4e0b61667e5f0b3201cb74a2"),
    ("oscil_dcop_35", 1146, 430, 1544, 1544, 15069, "1ba7f250b68d79eb94e0d8b06ac54b65"),
    ("oscil_dcop_36", 1147, 430, 1544, 1544, 15086, "9118456045ff1dfe96172ee7d973ee2b"),
    ("oscil_dcop_37", 1148, 430, 1544, 1544, 15009, "af03a802a322b9e9edfe2932e61fa48f"),
    ("oscil_dcop_38", 1149, 430, 1544, 1544, 14887, "8fd42f354a43334d8562278c682ba0be"),
    ("oscil_dcop_39", 1150, 430, 1544, 1544, 14704, "4afb2d0007bb95157f40070b03fb58b9"),
    ("oscil_dcop_40", 1151, 430, 1544, 1544, 14723, "24a10f4cbd49c23fda40ffff17cf035b"),
    ("oscil_dcop_41", 1152, 430, 1544, 1544, 14632, "e45f1c7019ca2bd1f7bbeb078f98b34b"),
    ("oscil_dcop_42", 1153, 430, 1544, 1544, 14534, "6b64971a60812259e63cd014dad84d2e"),
    ("oscil_dcop_43", 1154, 430, 1544, 1544, 14605, "a0ba81c65d4c9d42ffc3603ab9794b57"),
    ("oscil_dcop_44", 1155, 430, 1544, 1544, 14505, "74cfa20325a0e6a430ab3ee75a8f3e7e"),
    ("oscil_dcop_45", 1156, 430, 1544, 1544, 14447, "140e4c2ad2cb2c48a035caac9a9abbde"),
    ("oscil_dcop_46", 1157, 430, 1544, 1544, 14480, "2d60f3dcc1e170e95f3fd2cf3b8cc1d2"),
    ("oscil_dcop_47", 1158, 430, 1544, 1544, 14372, "61a6de78c191ea01dd1878c805c3ac93"),
    ("oscil_dcop_48", 1159, 430, 1544, 1544, 14418, "0fe457c22d48d2a3873b665162c4a7d0"),
    ("oscil_dcop_49", 1160, 430, 1544, 1544, 14390, "f69c726bb85da1ea441739f67879d25d"),
    ("oscil_dcop_50", 1161, 430, 1544, 1544, 14330, "d07c6691807aff0d97b90fd3c37fe949"),
    ("oscil_dcop_51", 1162, 430, 1544, 1544, 14278, "cda9f1b1573c9a174f108ccb4171887b"),
    ("oscil_dcop_52", 1163, 430, 1544, 1544, 14294, "902acca81dcf7c6363b929c84f669495"),
    ("oscil_dcop_53", 1164, 430, 1544, 1544, 14285, "3a4ec3c5065a159cb37b8aa048d3fbfe"),
    ("oscil_dcop_54", 1165, 430, 1544, 1544, 14207, "6aa5df3c518f351367527daeb07598c2"),
    ("oscil_dcop_55", 1166, 430, 1544, 1544, 14124, "3a08ba8a8215f62c0f642682c9c28328"),
    ("oscil_dcop_56", 1167, 430, 1544, 1544, 13880, "a4374b2f0fcbf884ea23bbbd4422b4e3"),
    ("oscil_dcop_57", 1168, 430, 1544, 1544, 13794, "bf369d7524ea3a393581865d1c7265bc"),
    ("oscil_trans_01", 1169, 430, 1614, 1614, 15301, "2a0956a969d008974a39169bbe9f715d"),
    ("mult_dcop_01", 1109, 25187, 193276, 193276, 1032450, "e163bfae408dc34520b2421584297587"),
    ("mult_dcop_02", 1110, 25187, 193276, 193276, 1858803, "4ef2e431eea8d1790f001feece415ec3"),
    ("mult_dcop_03", 1111, 25187, 193216, 193216, 1746271, "a3e3443420ee4a76e908faa073db223f"),
    ("ASIC_100k", 1415, 99340, 940621, 954163, 5124797, "df2b84bd54eaa3e64af2691b22251dd9"),
    ("ASIC_100ks", 1416, 99190, 578890, 578890, 3570228, "c88f84119f2b0bef7a81f473937e6e9d"),
    ("ASIC_320k", 1417, 321821, 1931828, 2635364, 11301444, "0b50498e92ede50894b21d9e74e4a95c-2"),
    ("ASIC_320ks", 1418, 321671, 1316085, 1827807, 8782494, "974cf2abe9e3c282fd66d0a87820164b-2"),
    ("ASIC_680k", 1419, 682862, 2638997, 3871773, 17087627, "7d5690749f6521123481a8602291ded5-3"),
    ("ASIC_680ks", 1420, 682712, 1693767, 2329176, 12881197, "e13a459b08c9825351f669fe5551ba54-2"),
]


def fail(msg: str) -> None:
    raise SystemExit(f"FATAL: {msg}")


def is_asic(name: str) -> bool:
    return name.startswith("ASIC_")


def series_of(name: str) -> str:
    return SERIES_ASIC if is_asic(name) else SERIES_SEQ


def circuit_of(name: str) -> str:
    """Circuit key used by the near-duplicate rule; every ASIC matrix is its own circuit."""
    if is_asic(name):
        return name
    if name == "init_adder1":
        return "adder"
    m = re.fullmatch(r"(adder|fpga|oscil|mult)_(dcop|trans)_\d\d", name)
    if not m:
        fail(f"unexpected matrix name {name}")
    return m.group(1)


def sample_rel(spec: tuple) -> str:
    name, ssid = spec[:2]
    return f"samples/{DATASET_ID}/{series_of(name)}/{ssid}_{name}.f64"


def check_table() -> None:
    if len(MATRICES) != EXPECTED_MATRICES:
        fail(f"pinned table has {len(MATRICES)} matrices, expected {EXPECTED_MATRICES}")
    names = [m[0] for m in MATRICES]
    if len(set(names)) != len(names) or len({m[1] for m in MATRICES}) != len(names):
        fail("duplicate names or ids in pinned table")
    if sum(m[5] for m in MATRICES) != EXPECTED_TAR_BYTES:
        fail("pinned tarball bytes do not sum to EXPECTED_TAR_BYTES")
    for m in MATRICES:
        circuit_of(m[0])
        if m[4] < m[3]:
            fail(f"{m[0]}: stored entries {m[4]} < listed nnz {m[3]}")
        if not is_asic(m[0]) and m[4] != m[3]:
            fail(f"{m[0]}: 2003 matrices have no explicit zeros on the matrix pages")


def r2_etag(path: Path, etag: str) -> str:
    """Recompute an S3/R2 ETag: plain MD5, or MD5-of-part-MD5s '-N' for multipart uploads."""
    multipart = "-" in etag
    digests = []
    whole = hashlib.md5()
    with path.open("rb") as handle:
        while True:
            block = handle.read(R2_PART_BYTES)
            if not block:
                break
            whole.update(block)
            digests.append(hashlib.md5(block).digest())
    if not multipart:
        return whole.hexdigest()
    return hashlib.md5(b"".join(digests)).hexdigest() + f"-{len(digests)}"


def open_member(tar_path: Path, name: str):
    tf = tarfile.open(tar_path, "r:gz")
    member_name = f"{name}/{name}.mtx"
    try:
        member = tf.getmember(member_name)
    except KeyError:
        tf.close()
        fail(f"{tar_path.name}: missing member {member_name}")
    if not member.isfile():
        tf.close()
        fail(f"{tar_path.name}: {member_name} is not a regular file")
    handle = tf.extractfile(member)
    return tf, member, io.BufferedReader(handle, buffer_size=1 << 20)


def read_header(handle, spec: tuple) -> list[str]:
    name, _ssid, n, _listed, stored_expected = spec[:5]
    banner = handle.readline().decode("ascii").strip()
    if banner.lower() != BANNER.lower():
        fail(f"{name}: unexpected banner {banner!r}")
    comments = []
    while True:
        line = handle.readline()
        if not line:
            fail(f"{name}: no size line")
        if line.startswith(b"%"):
            comments.append(line.decode("ascii", "replace").rstrip())
            continue
        if not line.strip():
            continue
        break
    parts = line.split()
    if len(parts) != 3:
        fail(f"{name}: malformed size line {line!r}")
    rows, cols, stored = (int(p) for p in parts)
    if rows != n or cols != n or stored != stored_expected:
        fail(f"{name}: size line {rows} {cols} {stored} != pinned {n} {n} {stored_expected}")
    if not any(c.strip() == f"% name: Sandia/{name}" for c in comments):
        fail(f"{name}: header comment '% name: Sandia/{name}' missing")
    if not any(c.strip().lower() == "% author: r. hoekstra" for c in comments):
        fail(f"{name}: header comment '% author: R. Hoekstra' missing")
    return comments


SUBNORMAL_LIMIT = 2.2250738585072014e-308  # smallest positive normal binary64


def token_roundtrips(token: bytes, value: float) -> bool:
    """True when the decimal token re-renders from its decoded binary64 value.

    Subnormal values (0 < |x| < 2^-1022) carry fewer than 53 significand bits, so a
    6-digit token such as '-1.33398e-322' cannot re-render; it is accepted when float()
    maps it to this value (the nearest subnormal). parse_matrix counts such tokens.
    """
    if value != 0.0 and abs(value) < SUBNORMAL_LIMIT:
        return float(token) == value
    dec = Decimal(token.decode("ascii"))
    return dec == Decimal(repr(value)) or dec == Decimal("%.16g" % value) or dec == Decimal("%.17g" % value)


def parse_matrix(tar_path: Path, spec: tuple, want_keys: bool) -> tuple[array.array, array.array | None, dict]:
    """Primary parser used by build: strict structural checks, float(token) decode.

    Returns the value column ('d'), optionally the linear position keys ('q', (j-1)*n + (i-1)), and stats.
    """
    name, ssid, n, listed, stored_expected = spec[:5]
    tf, member, handle = open_member(tar_path, name)
    try:
        comments = read_header(handle, spec)
        values = array.array("d")
        keys = array.array("q") if want_keys else None
        append = values.append
        kappend = keys.append if keys is not None else None
        isfinite = math.isfinite
        prev_i = 0
        prev_j = 0
        diag = 0
        count = 0
        zeros = 0
        roundtrip_fail = 0
        subnormals = 0
        digits = collections.Counter()
        for raw in handle:
            parts = raw.split()
            if not parts:
                continue
            if len(parts) != 3:
                fail(f"{name}: malformed entry line {raw[:80]!r}")
            i = int(parts[0])
            j = int(parts[1])
            tok = parts[2]
            x = float(tok)
            if not isfinite(x):
                fail(f"{name}: non-finite value {tok!r} at ({i},{j})")
            if not (1 <= i <= n and 1 <= j <= n):
                fail(f"{name}: entry ({i},{j}) out of bounds for {n}x{n}")
            if j < prev_j or (j == prev_j and i <= prev_i):
                fail(f"{name}: entry ({i},{j}) breaks column-major order after ({prev_i},{prev_j})")
            if i == j:
                diag += 1
            if x == 0.0:
                zeros += 1
            else:
                if abs(x) < SUBNORMAL_LIMIT:
                    subnormals += 1
                mant = tok.lower().split(b"e")[0].lstrip(b"+-").replace(b".", b"").lstrip(b"0").rstrip(b"0")
                digits[len(mant)] += 1
            if not token_roundtrips(tok, x):
                roundtrip_fail += 1
            prev_i, prev_j = i, j
            append(x)
            if kappend is not None:
                kappend((j - 1) * n + (i - 1))
            count += 1
        if count != stored_expected:
            fail(f"{name}: stored entries {count} != size line {stored_expected}")
        if count - zeros != listed:
            fail(f"{name}: nonzero values {count - zeros} != listed nnz {listed}")
        if roundtrip_fail:
            fail(f"{name}: {roundtrip_fail} value tokens do not round-trip through binary64")
    finally:
        tf.close()
    stats = {
        "name": name,
        "suitesparse_id": ssid,
        "series_id": series_of(name),
        "circuit": circuit_of(name),
        "n": n,
        "listed_nnz": listed,
        "stored_entries": count,
        "diagonal_entries": diag,
        "explicit_zero_entries": zeros,
        "subnormal_entries": subnormals,
        "significant_digit_histogram_nonzero": {str(k): v for k, v in sorted(digits.items())},
        "member_bytes": member.size,
        "header_comments": comments,
    }
    return values, keys, stats


def to_le_bytes(values: array.array) -> bytes:
    if sys.byteorder != "little":
        values = array.array("d", values)
        values.byteswap()
    return values.tobytes()


def value_stats(values) -> dict:
    counter = collections.Counter(values)
    top = counter.most_common(5)
    f32_exact = 0
    pack_f, unpack_f = struct.Struct("<f").pack, struct.Struct("<f").unpack
    for v in counter:
        try:
            if unpack_f(pack_f(v))[0] == v:
                f32_exact += counter[v]
        except OverflowError:
            pass
    return {
        "min": min(values),
        "max": max(values),
        "negative_count": sum(c for v, c in counter.items() if v < 0),
        "positive_count": sum(c for v, c in counter.items() if v > 0),
        "distinct_values": len(counter),
        "top_value": top[0][0],
        "top_value_fraction": top[0][1] / len(values),
        "top5": [[v, c] for v, c in top],
        "float32_exact_fraction": f32_exact / len(values),
    }


def _bits(values: array.array) -> array.array:
    """Reinterpret a 'd' array as int64 bit patterns (so -0.0 != 0.0, matching byte comparison)."""
    out = array.array("q")
    out.frombytes(values.tobytes())
    return out


def agreement(keys: array.array, values: array.array, ref_keys: array.array, ref_values: array.array) -> float:
    """Share of (key, value) entries of the candidate that occur with the bit-identical value in the reference."""
    values = _bits(values)
    ref_values = _bits(ref_values)
    if keys == ref_keys:
        same = sum(1 for a, b in zip(values, ref_values) if a == b)
    else:
        ref = dict(zip(ref_keys, ref_values))
        get = ref.get
        same = sum(1 for k, v in zip(keys, values) if get(k) == v)
    return same / len(values)


def check_sample(name: str, vstats: dict) -> None:
    if vstats["distinct_values"] < MIN_DISTINCT:
        fail(f"{name}: degenerate, only {vstats['distinct_values']} distinct values")
    if vstats["top_value_fraction"] >= FILL_LIMIT:
        fail(f"{name}: top value fills {vstats['top_value_fraction']:.3f} >= {FILL_LIMIT}")
    if vstats["negative_count"] == 0 or vstats["positive_count"] == 0:
        fail(f"{name}: expected mixed-sign Jacobian entries")


def cmd_check_download(args: argparse.Namespace) -> None:
    check_table()
    downloads = Path(args.downloads)
    names = set(args.name or [])
    for spec in MATRICES:
        name, size, etag = spec[0], spec[5], spec[6]
        if names and name not in names:
            continue
        path = downloads / f"{name}.tar.gz"
        if not path.is_file():
            fail(f"missing {path}")
        actual = path.stat().st_size
        if actual != size:
            fail(f"{path.name}: size {actual} != pinned {size}")
        got = r2_etag(path, etag)
        if got != etag:
            fail(f"{path.name}: R2 ETag {got} != pinned {etag}")
        tf, member, handle = open_member(path, name)
        try:
            read_header(handle, spec)
            first = handle.readline().split()
            if len(first) != 3:
                fail(f"{path.name}: first entry line malformed")
            float(first[2])
        finally:
            tf.close()
        if names or args.verbose:
            print(f"payload_ok name={name} bytes={actual} etag={etag} member_bytes={member.size}")
    if not names:
        print(f"payload_ok_all matrices={len(MATRICES)} bytes={EXPECTED_TAR_BYTES}")


def cmd_build(args: argparse.Namespace) -> None:
    check_table()
    downloads = Path(args.downloads)
    data_root = Path(args.data_root)
    for series_id in SERIES_ORDER:
        out_dir = Path(args.samples_dir) / series_id
        out_dir.mkdir(parents=True, exist_ok=True)
        for stale in out_dir.glob("*"):
            stale.unlink()
    index_path = Path(args.index)
    stats_path = Path(args.stats)
    index_path.parent.mkdir(parents=True, exist_ok=True)
    stats_path.parent.mkdir(parents=True, exist_ok=True)
    rows = []
    per_matrix = []
    digests: dict[str, str] = {}
    kept_by_circuit: dict[str, list[tuple[str, array.array, array.array]]] = collections.defaultdict(list)
    aggregate = {s: hashlib.sha256() for s in SERIES_ORDER}
    dropped = []
    for spec in MATRICES:
        name, ssid = spec[:2]
        circuit = circuit_of(name)
        asic = is_asic(name)
        values, keys, stats = parse_matrix(downloads / f"{name}.tar.gz", spec, want_keys=not asic)
        payload = to_le_bytes(values)
        digest = hashlib.sha256(payload).hexdigest()
        stats["sha256"] = digest
        decision = {"kept": True, "reason": "", "reference": "", "max_agreement": 0.0, "max_agreement_with": ""}
        if digest in digests:
            decision.update(kept=False, reason="identical_value_stream", reference=digests[digest])
        elif not asic:
            best, best_name = 0.0, ""
            for ref_name, ref_keys, ref_values in kept_by_circuit[circuit]:
                a = agreement(keys, values, ref_keys, ref_values)
                if a > best:
                    best, best_name = a, ref_name
            decision["max_agreement"] = round(best, 6)
            decision["max_agreement_with"] = best_name
            if best >= NEAR_DUP_AGREEMENT:
                decision.update(kept=False, reason="near_duplicate_same_circuit", reference=best_name)
        stats["decision"] = decision
        if not decision["kept"]:
            dropped.append({"name": name, "reason": decision["reason"], "reference": decision["reference"],
                            "max_agreement": decision["max_agreement"]})
            per_matrix.append(stats)
            print(f"drop name={name} reason={decision['reason']} ref={decision['reference']} "
                  f"agreement={decision['max_agreement']:.4f}", flush=True)
            continue
        digests[digest] = name
        if not asic:
            kept_by_circuit[circuit].append((name, keys, values))
        vstats = value_stats(values)
        check_sample(name, vstats)
        rel = sample_rel(spec)
        out_path = data_root / rel
        tmp = out_path.with_suffix(".tmp")
        tmp.write_bytes(payload)
        tmp.replace(out_path)
        series_id = series_of(name)
        aggregate[series_id].update(payload)
        rows.append({
            "dataset_id": DATASET_ID,
            "series_id": series_id,
            "sample_path": rel,
            "numeric_kind": "float",
            "bit_width": 64,
            "float_format": "ieee754",
            "endianness": "little",
            "element_size_bytes": 8,
            "sample_size_bytes": len(payload),
            "value_count": len(values),
            "matrix_name": f"Sandia/{name}",
            "suitesparse_id": ssid,
            "circuit": circuit,
            "matrix_order": spec[2],
            "explicit_zero_entries": stats["explicit_zero_entries"],
            "source_member": f"{name}/{name}.mtx",
            "min": vstats["min"],
            "max": vstats["max"],
            "sha256": digest,
        })
        stats.update(vstats)
        per_matrix.append(stats)
        print(
            f"sample name={name} series={series_id} values={len(values)} distinct={vstats['distinct_values']} "
            f"top_frac={vstats['top_value_fraction']:.4f} f32_exact={vstats['float32_exact_fraction']:.3f} "
            f"zeros={stats['explicit_zero_entries']} max_agree={decision['max_agreement']:.4f}"
            f"({decision['max_agreement_with']}) min={vstats['min']!r} max={vstats['max']!r}",
            flush=True,
        )
    series_summary = {}
    for series_id in SERIES_ORDER:
        srows = [r for r in rows if r["series_id"] == series_id]
        if not srows:
            fail(f"{series_id}: no samples kept")
        counts = sorted(r["value_count"] for r in srows)
        series_summary[series_id] = {
            "sample_count": len(srows),
            "total_values": sum(counts),
            "total_size_bytes": sum(r["sample_size_bytes"] for r in srows),
            "median_values": counts[len(counts) // 2],
            "aggregate_sha256": aggregate[series_id].hexdigest(),
        }
        print(f"series {series_id}: {series_summary[series_id]}")
    with index_path.open("w", encoding="utf-8") as handle:
        for row in rows:
            handle.write(json.dumps(row, sort_keys=True) + "\n")
    summary = {
        "dataset_id": DATASET_ID,
        "near_duplicate_agreement_threshold": NEAR_DUP_AGREEMENT,
        "series": series_summary,
        "dropped": dropped,
        "matrices": per_matrix,
    }
    stats_path.write_text(json.dumps(summary, indent=2, sort_keys=True) + "\n", encoding="utf-8")
    reasons = collections.Counter(d["reason"] for d in dropped)
    print(f"dropped total={len(dropped)} {dict(reasons)}")
    print(f"build_ok samples={len(rows)} values={sum(r['value_count'] for r in rows)} "
          f"bytes={sum(r['sample_size_bytes'] for r in rows)}")


def rederive(tar_path: Path, spec: tuple, want_entries: bool):
    """Independent second decode: text-mode tokens -> struct '<d'.

    Returns (sha256 of the '<d' stream, count, dict {(i, j): packed bytes} or None).
    """
    name, _ssid, n, listed, stored = spec[:5]
    pack = struct.Struct("<d").pack
    digest = hashlib.sha256()
    count = 0
    nonzero = 0
    entries = {} if want_entries else None
    with tarfile.open(tar_path, "r:gz") as tf:
        handle = tf.extractfile(f"{name}/{name}.mtx")
        text = io.TextIOWrapper(handle, encoding="ascii", newline=None)
        banner = text.readline().split()
        if [t.lower() for t in banner] != ["%%matrixmarket", "matrix", "coordinate", "real", "general"]:
            fail(f"verify {name}: banner {banner!r}")
        header_done = False
        buf = bytearray()
        for line in text:
            if not header_done:
                if line.startswith("%") or not line.strip():
                    continue
                dims = [int(t) for t in line.split()]
                if dims != [n, n, stored]:
                    fail(f"verify {name}: size line {dims}")
                header_done = True
                continue
            fields = line.split()
            if not fields:
                continue
            row, col, val = fields
            r, c = int(row), int(col)
            if r > n or c > n or r < 1 or c < 1:
                fail(f"verify {name}: bad index ({r},{c})")
            x = float(val)
            if x != x or x in (math.inf, -math.inf):
                fail(f"verify {name}: non-finite value")
            if x != 0.0:
                nonzero += 1
            b = pack(x)
            buf += b
            if entries is not None:
                entries[(r, c)] = b
            count += 1
            if len(buf) >= 1 << 22:
                digest.update(buf)
                buf.clear()
        digest.update(buf)
    if count != stored or nonzero != listed:
        fail(f"verify {name}: count {count}/{stored} or nonzero {nonzero}/{listed} mismatch")
    return digest.hexdigest(), count, entries


def entry_agreement(cand: dict, ref: dict) -> float:
    hit = 0
    for pos, b in cand.items():
        if ref.get(pos) == b:
            hit += 1
    return hit / len(cand)


def cmd_verify(args: argparse.Namespace) -> None:
    check_table()
    downloads = Path(args.downloads)
    data_root = Path(args.data_root)
    index_path = Path(args.index)
    manifest = tomllib.loads(Path(args.manifest).read_text(encoding="utf-8"))
    stats = json.loads(Path(args.stats).read_text(encoding="utf-8"))
    rows = [json.loads(line) for line in index_path.read_text(encoding="utf-8").splitlines() if line.strip()]
    by_name = {}
    for row in rows:
        nm = row.get("matrix_name", "")
        if not nm.startswith("Sandia/") or nm in by_name:
            fail(f"index row with bad or repeated matrix_name {nm!r}")
        by_name[nm] = row
    # Independent re-derivation of every matrix and of the duplicate decisions.
    seen_sha: dict[str, str] = {}
    kept_entries: dict[str, list[tuple[str, dict]]] = collections.defaultdict(list)
    kept_names = []
    dropped_names = []
    for spec in MATRICES:
        name = spec[0]
        asic = is_asic(name)
        sha, count, entries = rederive(downloads / f"{name}.tar.gz", spec, want_entries=not asic)
        if sha in seen_sha:
            dropped_names.append(name)
            continue
        if not asic:
            circuit = circuit_of(name)
            best = max((entry_agreement(entries, ref) for _r, ref in kept_entries[circuit]), default=0.0)
            if best >= NEAR_DUP_AGREEMENT:
                dropped_names.append(name)
                continue
            kept_entries[circuit].append((name, entries))
        seen_sha[sha] = name
        kept_names.append(name)
        row = by_name.get(f"Sandia/{name}")
        if row is None:
            fail(f"{name}: re-derived as kept but missing from index")
        expect = {
            "dataset_id": DATASET_ID,
            "series_id": series_of(name),
            "sample_path": sample_rel(spec),
            "numeric_kind": "float",
            "bit_width": 64,
            "float_format": "ieee754",
            "endianness": "little",
            "element_size_bytes": 8,
            "value_count": count,
            "sample_size_bytes": count * 8,
            "sha256": sha,
        }
        for key, val in expect.items():
            if row.get(key) != val:
                fail(f"{name}: index {key}={row.get(key)!r} expected {val!r}")
    if sorted(by_name) != sorted(f"Sandia/{n}" for n in kept_names):
        fail("index matrices differ from the independently re-derived kept set")
    if [r["matrix_name"] for r in rows] != [f"Sandia/{n}" for n in kept_names]:
        fail("index order differs from pinned matrix order")
    if sorted(d["name"] for d in stats.get("dropped", [])) != sorted(dropped_names):
        fail("dropped set in ingest_stats.json differs from the independent re-derivation")
    print(f"dedup_ok kept={len(kept_names)} dropped={len(dropped_names)}", flush=True)
    # Sample files: bytes, stats, degeneracy.
    aggregate = {s: hashlib.sha256() for s in SERIES_ORDER}
    totals = {s: [0, 0, 0] for s in SERIES_ORDER}
    for row in rows:
        name = row["matrix_name"].split("/", 1)[1]
        payload = (data_root / row["sample_path"]).read_bytes()
        if len(payload) != row["sample_size_bytes"]:
            fail(f"{name}: file size {len(payload)} != index {row['sample_size_bytes']}")
        if hashlib.sha256(payload).hexdigest() != row["sha256"]:
            fail(f"{name}: sample sha256 differs from re-derived stream")
        values = array.array("d")
        values.frombytes(payload)
        if sys.byteorder != "little":
            values.byteswap()
        if not all(math.isfinite(v) for v in values):
            fail(f"{name}: non-finite stored value")
        vstats = value_stats(values)
        check_sample(name, vstats)
        if vstats["min"] != row["min"] or vstats["max"] != row["max"]:
            fail(f"{name}: min/max differ from index")
        sid = row["series_id"]
        aggregate[sid].update(payload)
        totals[sid][0] += 1
        totals[sid][1] += len(values)
        totals[sid][2] += len(payload)
        print(f"verified name={name} series={sid} values={len(values)} distinct={vstats['distinct_values']} "
              f"top_frac={vstats['top_value_fraction']:.4f}", flush=True)
    index_paths = {r["sample_path"] for r in rows}
    for series_id in SERIES_ORDER:
        got = totals[series_id]
        summ = stats["series"][series_id]
        if got != [summ["sample_count"], summ["total_values"], summ["total_size_bytes"]]:
            fail(f"{series_id}: totals {got} differ from ingest_stats.json")
        if aggregate[series_id].hexdigest() != summ["aggregate_sha256"]:
            fail(f"{series_id}: aggregate sha256 differs from ingest_stats.json")
        sdir = data_root / f"samples/{DATASET_ID}/{series_id}"
        extra = sorted(p.name for p in sdir.iterdir()
                       if f"samples/{DATASET_ID}/{series_id}/{p.name}" not in index_paths)
        if extra:
            fail(f"unindexed files in {series_id}: {extra[:5]}")
        mseries = [s for s in manifest.get("series", []) if s.get("id") == series_id]
        if len(mseries) != 1 or mseries[0].get("role") != "primary":
            fail(f"manifest must declare exactly one primary series {series_id}")
        if mseries[0].get("sample_count") != got[0] or mseries[0].get("total_size_bytes") != got[2]:
            fail(f"manifest {series_id} sample_count/total_size_bytes {mseries[0].get('sample_count')}/"
                 f"{mseries[0].get('total_size_bytes')} do not match realized {got[0]}/{got[2]}")
        print(f"verify_series_ok {series_id} samples={got[0]} values={got[1]} bytes={got[2]}")
    print(f"verify_ok samples={len(rows)} values={sum(t[1] for t in totals.values())} "
          f"bytes={sum(t[2] for t in totals.values())}")


def _synthetic_tar(path: Path, name: str, body: str, extra: str | None = None) -> None:
    with tarfile.open(path, "w:gz") as tf:
        members = [(f"{name}/{name}.mtx", body)]
        if extra is not None:
            members.append((f"{name}/{name}_b.mtx", extra))
        for member_name, text in members:
            data = text.encode("ascii")
            info = tarfile.TarInfo(member_name)
            info.size = len(data)
            tf.addfile(info, io.BytesIO(data))


def _mtx(name: str, n: int, entries: list[tuple[int, int, str]]) -> str:
    head = (BANNER + "\n%-------\n% UF Sparse Matrix Collection, Tim Davis\n"
            f"% name: Sandia/{name}\n% author: R. Hoekstra\n%-------\n{n} {n} {len(entries)}\n")
    return head + "".join(f"{i} {j} {v}\n" for i, j, v in entries)


def cmd_selftest(_args: argparse.Namespace) -> None:
    check_table()
    good_entries = [
        (1, 1, "1.7913656503184e-5"), (347, 1, "-1.7119262127584e-5"), (2, 2, ".00038333333333333334"),
        (3, 2, "-9.999999999999999e-19"), (1, 3, "1"), (3, 3, "-1"), (2, 4, "0"), (4, 4, "2.4638834713740997e-10"),
    ]
    expect = [1.7913656503184e-5, -1.7119262127584e-5, 0.00038333333333333334, -9.999999999999999e-19,
              1.0, -1.0, 0.0, 2.4638834713740997e-10]
    n = 400
    spec = ("adder_dcop_99", 1, n, 7, 8, 0, "")
    with tempfile.TemporaryDirectory() as tmp:
        p = Path(tmp) / "x.tar.gz"
        _synthetic_tar(p, "adder_dcop_99", _mtx("adder_dcop_99", n, good_entries),
                       extra=BANNER + "\n3 1 1\n1 1 999.5\n")
        values, keys, stats = parse_matrix(p, spec, want_keys=True)
        assert list(values) == expect, values
        assert stats["explicit_zero_entries"] == 1
        payload = to_le_bytes(values)
        assert payload == b"".join(struct.pack("<d", v) for v in expect)
        sha, count, entries = rederive(p, spec, want_entries=True)
        assert sha == hashlib.sha256(payload).hexdigest() and count == len(expect)
        assert struct.unpack("<f", struct.pack("<f", values[0]))[0] != values[0]
        # Duplicate rule: both implementations agree on a crafted near-duplicate / distinct pair.
        near = [(i, j, v) for i, j, v in good_entries]
        near[0] = (1, 1, "1.5e-5")  # 7/8 = 0.875 agreement -> near duplicate
        far = [(i, j, ("-" + v if not v.startswith("-") else v[1:])) for i, j, v in good_entries]
        for body, label, want_dup in ((near, "near", True), (far, "far", False)):
            q = Path(tmp) / f"{label}.tar.gz"
            _synthetic_tar(q, "adder_dcop_99", _mtx("adder_dcop_99", n, body))
            v2, k2, _s = parse_matrix(q, spec if label == "near" else ("adder_dcop_99", 1, n, 7, 8, 0, ""),
                                      want_keys=True)
            a1 = agreement(k2, v2, keys, values)
            _sha2, _c2, e2 = rederive(q, spec, want_entries=True)
            a2 = entry_agreement(e2, entries)
            assert abs(a1 - a2) < 1e-12, (a1, a2)
            assert (a1 >= NEAR_DUP_AGREEMENT) == want_dup, (label, a1)
        # Different pattern path of agreement() (dict lookup)
        shifted = [(i, j + 1 if j < n else j, v) for i, j, v in good_entries]
        shifted.sort(key=lambda e: (e[1], e[0]))
        q = Path(tmp) / "shift.tar.gz"
        _synthetic_tar(q, "adder_dcop_99", _mtx("adder_dcop_99", n, shifted))
        v3, k3, _s = parse_matrix(q, spec, want_keys=True)
        a3 = agreement(k3, v3, keys, values)
        _sha3, _c3, e3 = rederive(q, spec, want_entries=True)
        assert abs(a3 - entry_agreement(e3, entries)) < 1e-12 and a3 < NEAR_DUP_AGREEMENT
        bad = {
            "order": [good_entries[1], good_entries[0]] + good_entries[2:],
            "bounds": good_entries[:-1] + [(n + 1, 4, "1")],
            "nan": good_entries[:-1] + [(4, 4, "NaN")],
            "inf": good_entries[:-1] + [(4, 4, "-inf")],
            "nnz": good_entries[:-2] + [(2, 4, "0.5"), good_entries[-1]],
            "precision": good_entries[:-1] + [(4, 4, "0.100000000000000000001")],
        }
        for label, body in bad.items():
            _synthetic_tar(p, "adder_dcop_99", _mtx("adder_dcop_99", n, body))
            try:
                parse_matrix(p, spec, want_keys=False)
            except SystemExit:
                continue
            raise AssertionError(f"selftest: {label} case was accepted")
        text = _mtx("adder_dcop_99", n, good_entries)
        for label, body in (
            ("banner", text.replace("general", "symmetric")),
            ("name", text.replace("Sandia/adder_dcop_99", "Sandia/other")),
            ("author", text.replace("R. Hoekstra", "someone")),
            ("count", text.replace(f"{n} {n} 8", f"{n} {n} 9")),
            ("short", text.rsplit("\n", 2)[0] + "\n"),
        ):
            _synthetic_tar(p, "adder_dcop_99", body)
            try:
                parse_matrix(p, spec, want_keys=False)
            except SystemExit:
                continue
            raise AssertionError(f"selftest: {label} case was accepted")
    assert token_roundtrips(b"-9.999999999999999e-19", -9.999999999999999e-19)
    assert token_roundtrips(b"2.4638834713740997e-10", 2.4638834713740997e-10)
    assert not token_roundtrips(b"0.10000000000000000001", 0.2)
    assert token_roundtrips(b"-1.33398e-322", float("-1.33398e-322"))
    assert not token_roundtrips(b"-1.33398e-322", float("-2.65313e-321"))
    assert circuit_of("init_adder1") == "adder" and circuit_of("fpga_trans_02") == "fpga"
    assert circuit_of("ASIC_680ks") == "ASIC_680ks" and series_of("ASIC_100k") == SERIES_ASIC
    assert series_of("mult_dcop_03") == SERIES_SEQ
    print("selftest_ok")


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    sub = parser.add_subparsers(dest="cmd", required=True)
    p = sub.add_parser("check-download")
    p.add_argument("--downloads", required=True)
    p.add_argument("--name", action="append")
    p.add_argument("--verbose", action="store_true")
    p.set_defaults(func=cmd_check_download)
    for label, func in (("build", cmd_build), ("verify", cmd_verify)):
        p = sub.add_parser(label)
        p.add_argument("--downloads", required=True)
        p.add_argument("--samples-dir", required=True)
        p.add_argument("--index", required=True)
        p.add_argument("--stats", required=True)
        p.add_argument("--data-root", required=True)
        p.add_argument("--manifest", required=label == "verify")
        p.set_defaults(func=func)
    p = sub.add_parser("selftest")
    p.set_defaults(func=cmd_selftest)
    p = sub.add_parser("list")
    p.set_defaults(func=lambda _a: (check_table(), print("\n".join(f"{m[0]} {m[5]}" for m in MATRICES))))
    args = parser.parse_args()
    args.func(args)


if __name__ == "__main__":
    main()
