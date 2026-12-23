# KIT wbk CNC milling: SINUMERIK Edge measured X-axis encoder position (int32 nm)

The measured position of the X feed axis of a DMG Deckel Maho **DMC 60 H**
3-axis horizontal machining centre (KIT wbk, retrofitted with a Siemens
SINUMERIK 840D), traced at **500 Hz** by the SINUMERIK Edge app "Analyze
MyWorkpiece/Capture" through whole milling experiments. The quantity is the
controller signal `ENC_POS|1`: the actual position of axis 1 (X) from the active
measuring system, here the direct linear scale. In every probed row
`ENC_POS|1 == ENC2_POS|1`, while `ENC1_POS|1` (the motor encoder) differs by a
few µm. One sample per milling experiment, as signed int32 nanometres.

- Source: Ströbel, Kuck, Oexle, Kader (2025), *A Multimodal Dataset for Process
  Monitoring and Anomaly Detection in Industrial CNC Milling*, KIT RADAR4KIT,
  <https://doi.org/10.35097/hvvwn1kfwf7qt48z>, version 1. Data descriptor:
  <https://pmc.ncbi.nlm.nih.gov/articles/PMC12621317/>.
- License: **CC BY 4.0**. The landing page says "Lizenz für das Datenpaket —
  Dieses Werk ist lizenziert unter CC BY 4.0". The RADAR descriptive metadata
  inside the archive (`data/descriptive-md/dataset.desc_md.xml`) declares
  `<controlledRights>CC BY 4.0 Attribution</controlledRights>`. `download.sh`
  re-checks both, and the metadata bytes are sha256-pinned.
- Scope: 33 experiments in the dataset (17 impeller, 9 injection-mould and
  7 thermoforming-mould runs; materials S235JR, Al2007 T4 and POM-C; eight
  anomaly types). This recipe keeps the **31** whose processed CSV contains ENC_POS data.

## What the values look like

The CSV writes mm as Python float reprs rounded to at most 6 decimals, for
example `-3.530037`, `-60.4999` (trailing zeros stripped), and possibly `1e-05`
near zero. `x × 10^6` is therefore an exact integer nm. The conversion uses
integer arithmetic only. A token finer than 1 nm, or outside int32, fails the
build.

Successive differences sit on the linear-scale increment lattice (about 9.77 nm,
rounded to 1 nm by the export). The delta histogram of 87k probed rows is
{0: 34%, ±10: 37%, ±9: 10%, ±20: 9%, ±19: 7%, ±29/30: 3%, ...}. The series
alternates between dither-only holds at rest, feed ramps, and rapid traverses
(deltas up to about 0.26 mm per 2 ms cycle). The X range is roughly -60..+46 mm,
or ±6e7 nm.

On TF-03-A02, the smallest experiment (57,065 rows, built end to end during
authoring), the build gives 22,805 distinct values, a 3.4% mode fraction,
no CYCLE gaps and no missing cells.

**Realized build (2026-12-22).** 31 samples, 6,928,359 int32 values,
27,713,436 bytes; median 168,569 values per experiment (range 57,065 to
610,343). No missing cells, no CYCLE gaps, and no fill warnings in any
experiment: the most common value covers 0.5% to 4.5% of a sample. Distinct
values per sample range from 22,805 (TF-03-A02) to 371,260 (IM-01R-A05).
Several samples are repeat runs of the same part program with or without an
injected anomaly (for example IMP-01 and IMP-01-A01 to A04). They follow the
same toolpath, but each is a separate physical run with its own dither,
following error and timing.

**Measured vs commanded.** The nearest local families are
`nist_ammt_overhang_x16_xypt_galvo_command_xy_i32` and
`hf_kpoc_fdm_gcodes_prusaslicer_toolpath_x_um_i32`. Both are **commanded**
paths: a scan-generator set-point every 10 µs, and slicer G-code coordinates.
Both are piecewise-linear and noise-free. This series is closed-loop **measured
feedback** from a linear scale on a machine tool, with quantization dither,
servo following error, and cutting-force disturbances.

## Source layout and what is fetched

The RADAR content URL
`https://radar.kit.edu/radar-backend/archives/hvvwn1kfwf7qt48z/versions/1/content`
serves one **uncompressed 44.6 GB BagIt tar**. HEAD answers 401, a ranged GET
answers 206, and request bursts get HTTP 429. The tar member
`10.35097-hvvwn1kfwf7qt48z/data/dataset/Data.zip` (44,584,069,153 bytes,
ZIP64, 434 entries) starts at tar offset 17920.

`download.sh` never fetches the tar whole. It fetches:

1. the landing page, which must contain "CC BY 4.0";
2. tar bytes 0..17919 (sha256-pinned): the readme, the metadata XML with the
   rights statement, and the `Data.zip` tar header with its size;
3. the last 64,441 bytes of `Data.zip` (sha256-pinned): the central directory,
   which must reproduce `members.tsv` exactly;
4. for each `keep` row of `members.tsv`, the range from the local header to the
   end of the compressed data, plus 512 bytes of slack. The data offset is
   `17920 + lho + 30 + n + e`, with `n` and `e` read from the **local** header.
   The member is trimmed to header + data and fully inflated in memory as a
   stream. Its size and CRC-32 are checked against the central directory, and
   the CSV header and first row are checked.

The fetch is 825,522,244 compressed member bytes plus about 140 KB of metadata.
The inflated CSVs (3.84 GB) are never written to disk. Ranged fetches resume
by requesting only the missing tail, with curl `--retry` and
`--speed-limit/--speed-time` and no `--max-time`. A pause between requests
avoids 429s. Re-runs reuse members whose sha256 matches their sidecar.

### Excluded experiments

`IM-01R-A03` and `IM-01R-A04` (57 MB compressed each) have a 61-name header,
but every probed data row has only **49 fields**. The ENC2_POS, ENC_POS and LOAD
groups are absent, so `ENC_POS|1` does not exist there. They are pinned as
`exclude` in `members.tsv` and not downloaded. `scripts/probe.py` documents the
check: it fetches 64 KiB of every member and prints the header width and the
row field counts.

## Build and verify

- `build.sh`: self-test, central-directory re-check, then `scripts/build.py`
  stream-inflates each member and selects the column named exactly
  `ENC_POS|1`. Its index is 1, 5 or 37 depending on the file. Every row must
  have the header's field count, and `CYCLE` must be strictly increasing (gaps
  are counted). It writes `samples/<id>/enc_pos_x_nm_i32/<EXP>.bin` (int32 LE)
  and `index/<id>/samples.jsonl`, with per-sample rows, missing-cell counts,
  CYCLE gaps, min/max, distinct count, mode fraction and sha256. It also writes
  `filtered/<id>/build_stats.json`, including fill warnings (mode ≥ 80%).
- Missing values: an empty or NaN `ENC_POS|1` cell skips the row (counted), and
  more than 0.1% missing per experiment is fatal. Nothing is filled or
  interpolated.
- `verify.sh`: pinned hashes of the metadata and central directory, the
  self-test, then `scripts/verify.py`. It re-derives every sample with
  independent code (an inflating file object, `csv.reader`, `decimal.Decimal`
  scaled by 10^6, and a CRC-32 of the whole inflated CSV). It requires
  byte-identical samples, the exact set of 31 files, matching index fields,
  no duplicate content, the floors, and manifest totals equal to the realized
  output.

## Deliberately not included

- `ENC_POS|2/3` (Y, Z), `DES_POS`, `CTRL_POS`, `ENC1_POS`, `ENC2_POS`: sibling
  axes or near-duplicates of the same quantity, which would be intra-recipe
  clones.
- Spindle `|6` (µdeg overflows int32).
- The companion dataset (DMG Mori CMX 600V, doi:10.35097/vnnu3n9z7ndsnhfd): a
  different machine and scale, so a different regime.
- The 10 kHz force and acceleration `.mat` files.

## Scripts

- `download.sh`, `build.sh`, `verify.sh`: the recipe contract.
- `members.tsv`: the 33 pinned hfdata members (CRC-32, sizes, offsets,
  keep/exclude).
- `scripts/zipcd.py`: ZIP64 central-directory parser (`table`, `check`).
- `scripts/member.py`: range computation, trimming, inflate validation, reuse
  check.
- `scripts/build.py`, `scripts/verify.py`, `scripts/selftest.py`.
- `scripts/probe.py`: documentation of how the member table and exclusions were
  resolved. It is not run by the pipeline and transfers about 2.2 MB.
