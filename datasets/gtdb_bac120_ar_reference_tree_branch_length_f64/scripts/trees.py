"""Pinned GTDB reference-tree inventory shared by download, build and verify.

Each row: (series_id, file_name, release_dir, md5sum_file, size_bytes, md5,
generator).

Sizes come from HTTP HEAD and MD5s from each release's own MD5SUM file
(probed 2026-12-20).

Excluded trees and the reasons (prefix probes, 200 KB range GETs):
- bac120_r95.tree: 3-decimal output (1e-3 lattice, modes 0.001-0.004), a
  coarser quantization regime.
- bac120_r214.tree, ar53_r214.tree, bac120_r220.tree: 9-10 decimal output
  (about 1.5% on the 1e-5 lattice).
- ar53_r232.tree: 6-7 decimal output (about 3% on the 1e-5 lattice).
- ar122_r86.2.tree: archaeal tree whose generator is undocumented. Its
  0.00055 floor mode (18% of values) is the FastTree signature, so it fits
  neither the bacterial (FastTree, bac120) series nor the IQ-TREE archaeal
  series.
- *.sp_labels.tree: identical topology and lengths with relabelled tips
  (duplicates).
- release80/83 have no archaeal tree.
"""
from __future__ import annotations

DATASET_ID = "gtdb_bac120_ar_reference_tree_branch_length_f64"
BASE_URL = "https://data.gtdb.ecogenomic.org/releases"

SERIES_BAC = "gtdb_bac120_fasttree_branch_length_f64"
SERIES_AR = "gtdb_archaea_iqtree_branch_length_f64"

TREES = [
    (SERIES_BAC, "bac120_r80.tree", "release80/80.0", "MD5SUM", 1070959, "0cbd13d817996ef905d6e4a72978b674", "FastTree WAG, bac120"),
    (SERIES_BAC, "bac120_r83.tree", "release83/83.0", "MD5SUM", 1135999, "d140fe4f4e06a5656088bddafb28ce6f", "FastTree WAG, bac120"),
    (SERIES_BAC, "bac120_r86.2.tree", "release86/86.2", "MD5SUM", 1321134, "fa71a60ba01f1d26e8e6a3dc759bf525", "FastTree WAG, bac120"),
    (SERIES_BAC, "bac120_r89.tree", "release89/89.0", "MD5SUM", 1054209, "e81b23d10b48fa7f60a2c439803fc3df", "FastTree v2.1.10 WAG, bac120"),
    (SERIES_BAC, "bac120_r202.tree", "release202/202.0", "MD5SUM", 2015717, "aebfc092ff6f2d81ef1226da6f1477c9", "FastTree v2.1.10 WAG, bac120"),
    (SERIES_BAC, "bac120_r207.tree", "release207/207.0", "MD5SUM.txt", 2741434, "12fab8ba201d200aada9c8d61dafda4b", "FastTree v2.1.10 WAG, bac120"),
    (SERIES_BAC, "bac120_r226.tree", "release226/226.0", "MD5SUM.txt", 5798736, "ca90b1749dba19330046dd272d3f9fed", "FastTree v2.1.10 WAG, bac120"),
    (SERIES_BAC, "bac120_r232.tree", "release232/232.0", "MD5SUM.txt", 9409978, "a8b589ffabbf41ebd7e8ab45795b8e6a", "FastTree v2.1.10 WAG, bac120"),
    (SERIES_AR, "ar122_r89.tree", "release89/89.0", "MD5SUM", 57701, "0e67d093d12467fa561bd334f0bcbb6d", "IQ-TREE v1.6.9 PMSF, ar122"),
    (SERIES_AR, "ar122_r95.tree", "release95/95.0", "MD5SUM", 75013, "2f5e072b9095617e7b5cff09653f8bec", "IQ-TREE v1.6.9 PMSF, ar122"),
    (SERIES_AR, "ar122_r202.tree", "release202/202.0", "MD5SUM", 108709, "5b2dd87b0836fd63a223a556eae2906d", "IQ-TREE v1.6.9 PMSF, ar122"),
    (SERIES_AR, "ar53_r207.tree", "release207/207.0", "MD5SUM.txt", 156871, "e6e493882a067e18d1d6fd50be89c047", "IQ-TREE v2.1.2 PMSF, ar53"),
    (SERIES_AR, "ar53_r220.tree", "release220/220.0", "MD5SUM.txt", 252989, "d2686760a3f53ae2a814edde2f0a2ca2", "IQ-TREE v2.1.2 PMSF, ar53"),
    (SERIES_AR, "ar53_r226.tree", "release226/226.0", "MD5SUM.txt", 305110, "a87beadde7ec501c5c900b3757cfe7ab", "IQ-TREE v2.1.2 PMSF, ar53"),
]

# Regime assertions applied per tree by build and verify.
LATTICE_MIN_FRACTION = 0.99   # values within 1e-6 relative of k*1e-5
FINE_MIN_FRACTION = 0.50      # nonzero values whose 1e-5 digit is nonzero (rejects 1e-3 trees)
ROUNDTRIP_MIN_FRACTION = 0.999  # source token == repr(float(token))
MIN_EDGES = 1000
MIN_DISTINCT = 500


def release_dir_name(release_dir: str) -> str:
    return release_dir.split("/")[1]


def sample_name(file_name: str) -> str:
    return file_name[: -len(".tree")] + ".f64"


if __name__ == "__main__":
    # Machine-readable listing for download.sh.
    for s, f, rd, m, size, md5, _ in TREES:
        print(f"{s}|{f}|{rd}|{m}|{size}|{md5}")
