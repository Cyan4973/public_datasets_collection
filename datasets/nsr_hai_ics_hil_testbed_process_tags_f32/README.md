# HAI ICS HIL Testbed Process Tags (float32)

Per-second float32 values of two single control-system tags from the HAI
(HIL-based Augmented ICS) security testbed of NSR/ETRI, Korea. The testbed
couples an Emerson Ovation boiler DCS, a GE Mark VIe turbine controller,
Siemens S7 PLCs and a dSPACE SCALEXIO hardware-in-the-loop simulator. All tags
are logged at 1 Hz through an OPC-UA gateway into CSV files, and each file is
documented as time-continuous.

Source: <https://github.com/icsdataset/hai>, pinned at commit
`2a814cebc9a66b06c9e5cd545e2d72e65d383737`. All 25 resources, with sizes and
hashes, are listed in `sources.tsv`.

## Series (one sample = one tag column of one source CSV, file row order)

| series | tag | versions | regime |
|---|---|---|---|
| `hai_p4_st_po_f32` | `P4_ST_PO` | 21.03, 22.04, 23.05 (24 of 24 files; 21.03 overlap rows deduplicated) | HIL steam-turbine power output, ~230-500, load-following ramps; 0-500 scaling of an S7 27648-count analog code (lattice step 500/27648) |
| `hai_p1_pp04_f32` | `P1_PP04` | 22.04, 23.05 (13 of 16 files; 3 dropped at fill >= 80%) | boiler pump demand: exact 0.0 off periods, constant-slope (rate-limited) ramps, flat plateaus at the limit (35.0 in 22.04, 40.0 in 23.05) |

The two are different regimes, not symmetric siblings. Deliberately excluded:
- `P1_FCV01D` (Ovation valve PID demand), which was drafted as a third series and
  then removed at build time. The full-file build showed it pinned at exactly
  `100` for 53-76% of rows in 22.04 train3-6 (and 25-69% in every 21.03 file),
  while the 22.04 test files and 23.05 modulate continuously (mode <= 6%, lzma
  ~1.4x, the generic noisy-float band). The series was internally mixed and
  added little novelty.
- sibling PID demands (`P1_LCV01D`, `P1_PCV01D`, `P1_FCV03D`)
- `P4_LD`, the load demand that `P4_ST_PO` follows (same range, near-clone)
- valve-position feedback `*Z` and the `P1_PIT*`/`P1_TIT*` sensors. These are
  left out to keep the recipe to two distinct regimes and to avoid sibling
  series of the same sensor/actuator family. This is not a representation
  judgement: `P4_ST_PO` is itself an analog-code lattice float (see below).
- the P3 S7-300 integer tags
- all attack-label columns

### Version homogeneity (probe, 2026-12-20)

Windows of 10-21k rows from 21.03 train1/test5, 22.04 train1/train6 and 23.05
hai-train1/hai-test2 were compared:

- `P4_ST_PO`: the same 5-decimal rendering in all versions (~90% 5 decimals,
  the rest trailing-zero-stripped), ranges 237-494, lzma ratio of float32
  bytes 1.88-1.99. Kept from all three versions.
- `P4_ST_PO` representation (full-file measurement): the published values are
  a 0-500 engineering scaling of an integer analog code on the Siemens S7
  nominal 27648-count scale (step 500/27648 ≈ 0.0180845), consistent with the
  S7-1500/ET200 HIL I/O path described in the HAI README. All 22.04 and 23.05
  values, and at least 99.9% of 21.03 values (minimum 0.99918, hai2103_train3),
  lie within 6e-5 of k·500/27648, with k from 12,804 to 27,585 (14,279
  distinct codes overall). The remaining 21.03 values sit at half or quarter
  steps. The series keeps the published 5-decimal engineering value rounded
  once to binary32, with no code recovery or remap (as in the accepted
  lattice-float family `fairmast_xsx_tcam_soft_xray_f32`). `verify.sh` prints
  the lattice fraction per sample and fails below 0.998.
- `P1_PP04` does not exist in 21.03. In 22.04 it plateaus at 35.0 (40.0 is
  reached briefly in test1/test4), and one 3-hour window of train6 was 100% at
  35. In 23.05 it plateaus at 40.0 (23-31% of rows), with 45.0 in about 0.3%
  of rows. Between plateaus the series consists of exact 0.0 off periods
  (4-34% of rows) and constant-slope linear (rate-limited) ramps. The unit,
  decimal lattice and generator are the same, and only the configured limit
  differs. Any (file, tag) sample whose most
  frequent value fills >= 80% of rows is dropped as a whole, never trimmed.
  This uniform rule applies to all series, and the list of dropped files goes
  to `filtered/<id>/build_stats.json`. Realized: 22.04 train3/train5/train6
  were dropped (35.0 fills 92.7/86.8/89.3%). The remaining 22.04 files have
  modes of 34.7-79.0% (train4 at 79.0% is just under the cut), and 23.05 has
  modes of 22.7-29.4%.

## Conversion

- Columns are located by header name. The first column is `time` (21.03) or
  `timestamp` (22.04/23.05). 23.05 adds `x10xx_*` columns and has a different
  column order.
- Overlap deduplication: within each HAI version, recordings are processed
  in order of their first timestamp. A row whose timestamp is not strictly
  later than the last timestamp already emitted by an earlier recording of
  that version is skipped, and build and verify fail unless its float32 value
  is bit-identical to the value already emitted at that timestamp. Realized
  (21.03 only): train1 skips its first row (2020-07-11 00:00:00, identical to
  the last row of test2), 216,001 → 216,000 values; test3 skips its first
  43,201 rows (2020-07-13 00:00:00..12:00:00, byte-identical to the tail of
  train1), 108,001 → 64,800 values. 22.04 and 23.05 have no overlaps.
  `skipped_overlap_rows` is recorded in every index row and in
  `build_stats.json`; `first_timestamp` is the first emitted row. The fill
  rule applies to emitted rows. `verify.sh` asserts that no timestamp appears
  in two samples of the same series.
- Every row must advance the timestamp by exactly +1 s. Blank, non-numeric
  or non-finite values and short rows are fatal. Nothing is imputed,
  reordered or concatenated across files.
- `float(text)` (the published engineering value) is rounded once to IEEE-754 binary32 and written
  little-endian. Index `min`/`max` are computed from the stored float32.

Samples: `samples/<id>/<series>/hai<version>_<file>.bin`. Index:
`index/<id>/samples.jsonl` (standard fields plus source file, hash,
first/last emitted timestamp, skipped_overlap_rows, min/max, distinct count,
mode fraction, sha256). Realized: 37 samples, 5,750,410 values, 23,001,640
bytes (P4_ST_PO 24 / 3,826,808 values / 15,307,232 bytes; P1_PP04 13 /
1,923,602 values / 7,694,408 bytes).

## Scripts

- `download.sh` fetches the 16 Git LFS CSVs via `media.githubusercontent.com`
  and the 8 in-tree `.csv.gz` plus `README.md` via `raw.githubusercontent.com`,
  all at the pinned commit. It uses resumable curl (`-C -`, speed-limit stall
  detection). Each file is checked against its size and its LFS sha256 or
  git blob sha1. The script also checks gzip integrity, that the CSV header
  carries the required tags, and that the README license sentence is present.
  Total: 1,635,908,006 bytes.
- `build.sh` → `scripts/hai_build.py` (csv module, `datetime.fromisoformat`,
  `array('f')`).
- `verify.sh` → `scripts/hai_verify.py` is an independent re-derivation
  (plain line split, sliced timestamps, `struct.pack('<f')`). It re-applies
  the fill rule and the overlap deduplication, checks the P4_ST_PO lattice
  fraction and that no timestamp repeats within a series, and compares bytes,
  counts, min/max, sha256 and the manifest totals. It rejects constant or
  duplicate samples.

## License

The README License section says: "This work is licensed under a Creative Commons
Attribution-ShareAlike License (CC BY-SA 4.0)". The README's schema.org block
lists CC BY 4.0. The explicit BY-SA 4.0 text is treated as governing. Cite:

- HAI 22.04 / 23.05: Shin, Lee, Choi, Yun, Min, *HAI security datasets*,
  https://github.com/icsdataset/hai (2023).
- HAI 21.03: Shin, Lee, Yun, Min, *Two ICS Security Datasets and Anomaly
  Detection Contest on the HIL-Based Augmented ICS Testbed*, CSET '21,
  doi:10.1145/3474718.3474719.

## Novelty notes

No HAI, SWaT/WADI or other ICS-testbed recipe exists in `datasets/`,
`attempts/dataset_status.tsv` or `pipeline/candidates.tsv`. The nearest local
families are `aemo_nem_fpp_bess_4s_measured_mw_f32` (4-second grid SCADA MW
of real batteries) and `rieth_tep_faultfree_process_variables_f64` (simulated
Tennessee Eastman, 64-bit). `novelty.py --url` crashed on the GitHub URLs in
the screener's environment, so novelty was checked by terms and grep.
`P1_FCV01D` was dropped at build time (see above).
