# snd_scania_componentx_hist397_counts_u32

The data are onboard operational histogram counters from a fleet of Scania heavy trucks. They come from the
**SCANIA Component X** predictive-maintenance dataset (Swedish National Data Service,
researchdata.se 2024-34, **version 3**, DOI 10.5878/bnh5-ka77, CC BY 4.0).

The recipe takes only anonymized histogram variable **397** (36 bins, `397_0..397_35`), the widest
histogram in the dataset. One little-endian **uint32** sample per vehicle holds the vehicle's
readouts in `time_step` order, 36 bin counts per readout (readout-major, bin-minor).

## Source and license

- Landing page: <https://researchdata.se/en/catalogue/dataset/2024-34/3> (status COMPLETED, published
  2025-04-09; v2 is DEPRECATED, and its data CSVs have the same sha256 as v3).
- The page states "License: Creative Commons Attribution 4.0 International (CC BY 4.0)" and "Data contains
  personal data: No". The JSON-LD `license` is `https://creativecommons.org/licenses/by/4.0/` and the
  publisher is Scania CV AB.
- Files (sizes and sha256 come from the page's schema.org `DataDownload` records and are pinned in `sources.tsv`):
  - `train_operational_readouts.csv`: 1,219,209,878 B
  - `validation_operational_readouts.csv`: 215,593,159 B
  - `test_operational_readouts.csv`: 214,897,259 B
  - Total download: 1,649,700,296 B.

## Material

Each CSV row is one readout `(vehicle_id, time_step)` with 105 anonymized counter and histogram bin
columns. The 397 cells are integer counts printed like `7413813.0`. Probe slices taken on 2026-12-20 (the
train head, the validation head and the test tail, about 2.9 MB in total) showed:

- every 397 cell is integer-valued, in the range 0..121,281,988, with 65 % of values >= 2^16 and 4.6 % >= 2^24;
- rows are contiguous per vehicle and `time_step` is strictly increasing within each vehicle;
- one test row had all 36 cells of 397 empty.

**Bin geometry.** The bin layout is not published. Empirically the 36 bins look like a flattened 6x6 joint
histogram: columns 0-2 of every 6-bin row dominate, and zlsim reports an advisory lag-6 periodicity. All
36 bins are counts of the same kind, so the sample holds one homogeneous quantity, and the published bin order is kept.

**Cumulative structure.** The counters are lifetime totals, so within a vehicle every bin is
non-decreasing from one readout to the next. The probes found 0 decreases in 98,820 transitions. A
sample is therefore a stack of growing snapshots of one histogram, taken at irregular, sparse
intervals (not resampled). The values are kept raw: de-cumulating or delta-coding them would be a
local remap. The build reports the measured monotonicity in `build_summary.json`.

Left out on purpose: the sibling histograms 167, 272, 291 and 158 (10 or 11 bins), the
non-integer histogram 459, and the scalar counters. They are different quantities, or sibling clones
of the same regime.

## Policy

- A row with any empty 397 cell is dropped whole and counted. A non-integral or negative value is fatal.
- A vehicle with any integer count >= 2^32 is excluded whole, with no clamping. This is train vehicle 613 (44 rows, up
  to 34,225,874,055) and test vehicle 32904 (3 rows, up to 13,653,107,252). Every other vehicle stays below
  1.45e9.
- Rows are grouped per vehicle. If a vehicle's block is non-contiguous or its time steps are not strictly
  increasing, its rows are stable-sorted by `time_step`, and the repairs are counted.
- Vehicles with no kept rows or with a constant payload are excluded and counted.
- If the pooled median over train+validation+test is >= 1,000 values (about 28 readouts), all splits are
  emitted. Otherwise only train is emitted, so that short truncated histories never count toward the
  median floor and vehicles are never concatenated. The probe slices gave a pooled median of 1,458 values.

## Realized output (build 2026-12-20)

- 33,639 samples: train 23,549, validation 5,046, test 5,044. Vehicle ids do not overlap between splits.
- 54,568,116 values, 218,272,464 B.
- Sample length: median 1,476 values (41 readouts), min 36, max 10,908. The pooled median is >= 1,000, so all splits are emitted.
- Value range: max 1,446,485,315; 64.3 % of values >= 2^16, 2.9 % >= 2^24, 0.45 % zeros.
- Dropped rows (all 36 cells empty): 610 in train, 110 in validation, 115 in test. No rows were partially empty.
- 0 non-contiguous vehicles, 0 re-sorts, 0 duplicate time steps.
- Cumulative check: 0 decreasing bin transitions in 53,357,112.

## Scripts

- `download.sh`: resumable curl into `.part`, then size, sha256 and header validation, then rename.
- `build.sh` → `scripts/scania_build.py` (csv + float).
- `verify.sh` → `scripts/scania_verify.py`: independent line-split + Decimal re-derivation, byte
  comparison, pinned-source re-hash (`SKIP_SOURCE_SHA=1` skips it), index and manifest totals, and
  degeneracy checks.
