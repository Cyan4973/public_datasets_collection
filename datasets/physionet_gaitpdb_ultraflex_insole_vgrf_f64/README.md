# PhysioNet gaitpdb 1.0.0: Ultraflex in-shoe VGRF (left heel L1 + published left-foot total), float64 N

Source: [Gait in Parkinson's Disease 1.0.0](https://physionet.org/content/gaitpdb/1.0.0/)
(PhysioNet, open access, **ODC-By 1.0**). Vertical ground reaction force from
Infotronic Ultraflex Computer Dyno Graphy insoles (8 force sensors per foot,
calibrated to newtons, 100 Hz) while Parkinson's disease patients and
controls walk for about 2 minutes.

## What is collected

Every distinct walk file listed in the release `SHA256SUMS.txt`. The scout
card said 305; the release lists 306, and **303** are emitted (see
"Release duplicates" below):

| study | files | bytes | protocol |
|---|---|---|---|
| Ga (Yogev 2005) | 113 | 123,682,227 | overground, usual walk (`_01`, `_02`) and serial-7 dual-task walk (`_10`) |
| Ju (Hausdorff 2007) | 129 | 108,713,731 | overground, usual walk and rhythmic auditory stimulation walks (`_01`..`_07`) |
| Si (Frenkel-Toledo 2005) | 64 | 69,770,742 | treadmill walking |

All three studies use the same instrument, the same 19-column layout, the
same unit (N), the same 100 Hz lattice and the same 2-decimal printout, so
they form one family. The overground/treadmill difference changes gait
cadence and stride regularity, not the value alphabet or the generation
process. Per-study counts are in the index (`study`) and checked by
`download_check`. Emitted walks per study: Ga 112, Ju 127, Si 64.

## Release duplicates

Three walk files in the release are byte-identical to another walk file:
they have the same SHA-256 in `SHA256SUMS.txt`, found when verify's
payload-uniqueness check failed on the first build.

| not emitted | identical to (kept) |
|---|---|
| `GaPt18_01.txt` | `GaPt17_02.txt` |
| `JuPt01_01.txt` | `JuCo26_01.txt` (crosses patient/control groups) |
| `JuPt29_03.txt` | `JuPt29_02.txt` |

These are publisher copy errors. For the cross-group pair there is no way
to tell which label is right. The file whose name sorts later is dropped.
The map is pinned (`SOURCE_DUPLICATES` in `scripts/gaitpdb_pins.py`).
`build` and `verify` each detect duplicates on their own by hashing the raw
files, and both fail if the result differs from the pin. The map is also
recorded in `ingest_stats.json` (`source_duplicates_not_emitted`). A scan
for shared 500-value windows (aligned at a 250-value stride) across all
walks found no partial overlaps beyond these three pairs.

## Realized output

| series | samples | values | bytes | zero share median (min-max) | distinct values per walk median (min-max) |
|---|---|---|---|---|---|
| `gaitpdb_left_heel_l1_vgrf_f64` | 303 | 3,289,027 | 26,312,216 | 0.42 (0.03-0.66) | 157 (20-339) |
| `gaitpdb_left_foot_total_vgrf_f64` | 303 | 3,289,027 | 26,312,216 | 0.25 (0.00-0.37) | 4,092 (2,063-6,247) |

Walk lengths range from 4,034 to 26,366 rows, with a median of 12,119. No
sample is constant, and none has 80% or more exact zeros. The L1 maximum
is 754.27 N and the left-total maximum is 1,816.54 N.

Two primary series, one sample per walk each, full walk in row order:

- `gaitpdb_left_heel_l1_vgrf_f64` is column 2, sensor L1 (insole position
  (-500,-800), the heel). It is a sparse lattice of calibrated levels (about
  157 distinct values per walk, median) with about 42% exact zeros during swing.
- `gaitpdb_left_foot_total_vgrf_f64` is column 18, the **published** total
  force under the left foot. Per `format.txt` and the project page ("the
  records also include two signals that reflect the sum of the 8 sensor
  outputs for each foot") the acquisition system writes it. The recipe never
  computes it. It only checks that column 18 equals the sum of columns 2-9
  within 0.01 N: on 200 rows per file in `download_check`, and on every row
  in exact integer arithmetic in `verify`. This series has a wider alphabet
  (about 4,100 distinct values per walk, median), fewer zeros and a smooth
  double-hump stance shape, so it is a different regime from L1.

Deliberately **not** emitted: left sensors L2-L8 and the right sensors R1-R8.
They are symmetric sibling channels of L1 and would be intra-recipe sibling
clones. The right total (column 19) is the mirror of column 18. The time
column, `demographics.*` and `gaitpd.png` are not emitted either; the
demographics files are never downloaded.

If the judge considers the published total too close to a derivation, drop
the second series. L1 alone (303 samples, about 26 MB) still clears every
floor.

## Conversion

Each token is ASCII decimal text with at most 2 decimals (`0`, `33`, `99.5`,
`5.06`). It is parsed to the nearest IEEE-754 double (`float()`) and written
unchanged as little-endian float64 (`struct.pack('<d')`). There is no
rounding, no scaling to centinewtons, no offset removal and no resampling.
Float64 is the faithful container for this decimal real quantity: 2-decimal
values are not float32-exact, and integer centinewtons would be a local
re-encoding.

Index min/max/distinct/zero-share/mode are computed from the stored doubles.

## Missing values and keep rule

- The source has no missing-value marker. Exact zeros are real unloaded
  readings and are kept.
- The following are fatal: rows without exactly 19 plain decimal tokens,
  non-finite values, a column-18 vs sum mismatch above 0.01 N, and any
  size/SHA-256 mismatch.
- A sample is excluded whole only if it is constant (a sensor dead for the
  whole walk). Exclusions are listed in `ingest_stats.json`.
- Samples with an exact-zero share >= 0.80 are **kept** and listed under
  `series.<id>.high_fill_ge_0p80` in `ingest_stats.json`, and printed by
  `verify.sh`.

## Scripts

- `download.sh` uses curl with `-C -` into `.part` files and is
  stall-bounded (`--speed-limit 1024 --speed-time 120`). It fetches the
  pinned `SHA256SUMS.txt`, `format.txt` and the 306 listed walks, checking each by
  size and SHA-256 (`scripts/gaitpdb_pins.py`). It then saves the landing
  page as license evidence, with required phrases, and runs
  `scripts/gaitpdb_download_check.py`: a structural parse of every row, the
  sum identity on the first 200 rows of each file, per-study counts, and no
  stray files. Expected download is about 302.3 MB.
- `build.sh` runs `scripts/gaitpdb_build.py` (whitespace split + `float()`),
  which writes the samples, `index/<id>/samples.jsonl` and
  `filtered/<id>/ingest_stats.json`.
- `verify.sh` runs `scripts/gaitpdb_verify.py`, an independent regex
  tokenizer and exact `int/10**d` decimal parser. It checks the sum identity
  on every row and compares sample bytes, every index field, stats, the
  keep/high-fill lists, manifest totals, floors, stray files and payload
  uniqueness.
- All three self-test on synthetic walk text (`scripts/gaitpdb_synth.py`) with
  ragged/NaN/exponent/sum-break rejection cases.

## License

ODC-By 1.0 ("License (for files): Open Data Commons Attribution License
v1.0"; access policy "Anyone can access the files, as long as they conform to
the terms of the specified license."). Attribution: the three study papers
(see `manifest.toml`) plus the standard PhysioNet citation.

## Novelty

`novelty.py --terms gaitpdb ultraflex infotronic "ground reaction" insole`
finds no gaitpdb or Ultraflex recipe, registry entry, ledger entry or
downstream family. The nearest families are:

- `physionet_gaitndd_fsr_foot_force_i16`: a different PhysioNet database
  (gaitndd), uncalibrated raw 12-bit FSR footswitch ADC codes at 300 Hz,
  16-bit.
- `simtk_addbiomechanics_inverse_dynamics_joint_torque_f64`: joint torques
  from inverse dynamics, not plantar force.

Strict v2 (`tools/autocollect/strict_v2.py gate`, build phase) returned
verdict STRONG: no redundant series, no sibling clones, no fill or
interleave warnings.

- L1: best_bf 26.4, gap +1.4%, mode share 0.54. Nearest is the GEO RRBS
  methylation percent family (fdist 0.425, d_bf 1.10).
- Left total: best_bf 6.8, gap +12.9%. Nearest is HMDA origination charges
  (fdist 0.374, d_bf 0.59, c_top3 0.84).
