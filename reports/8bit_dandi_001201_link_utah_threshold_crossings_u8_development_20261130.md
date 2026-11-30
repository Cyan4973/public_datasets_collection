# DANDI:001201 LINK Utah-array threshold-crossing counts uint8 development

## Outcome

Accepted `dandi_001201_link_utah_threshold_crossings_u8`. Each sample is one recording session of the Chestek Lab LINK dataset: the complete `/analysis/ThresholdCrossings/data` matrix. Each value counts the multiunit threshold crossings (-4.5 x RMS) on one of 96 Utah-array channels in macaque primary motor cortex (Monkey N) within one 20 ms bin.

This is a new quantity in extracellular electrophysiology. The corpus already holds raw extracellular voltage (i16), spike times (f64), spike amplitudes (f64) and Kilosort templates (f32). Neither the local corpus nor the downstream corpus holds binned multiunit count matrices at any width. The measured breadth is OK: the nearest family is downstream CMS `Electron_lostHits` at feature distance 0.0498, but with a 19% compression loss, so the two are not compression-equivalent.

## Source and rights

- Source: DANDI Archive dandiset 001201, "LINK: Long-Term Intracortical Neural Activity and Kinematics", published version `0.261026.1912` (DOI 10.48324/dandi.001201/0.261026.1912). It has 312 session NWB files, 12.56 GB in total.
- License: CC-BY-4.0. The version metadata says `"license": ["spdx:CC-BY-4.0"]`, access is `dandi:OpenAccess` and embargo_status is OPEN, and this is the most recent published version. `download.sh` re-checks the license, the access status, the full 312-asset listing and each of the 60 pinned asset records on every run.
- Citation: copied verbatim from the version metadata, plus the NeurIPS 2025 LINK paper and Nason et al. (2021).
- The subjects are non-human primates. There is no personal data, and the scripts contain no credentials.

## Shape and conversion

- Natural record: one session (one NWB file). The sample is the stored `(T, 96)` matrix in row-major order: time bin major, 96 consecutive bytes per bin.
- Selection: the 312 assets are sorted by path, which is date order. The recipe keeps ranks `floor(312 (2j+1) / 120)` for j = 0..59: ranks 2..309, dates 2020-02-04 to 2023-06-20. That gives 33 center-out and 27 random-target sessions, and nothing is picked by activity or quality.
- Decode: the pure-stdlib HDF5 subset reader is identical, apart from its docstring, to the reader in accepted `dandi_000021`. The decode requires:
  - the ElectricalSeries description to be exactly `Threshold crossings (threshold = -4.5RMS) across time, in 20ms bins`;
  - the data to be contiguous, unfiltered H5T_IEEE_F64LE with conversion 1.0 and offset 0.0.
- Fetching: only the data span and the timestamps span are range-fetched. Every response must carry the pinned ETag and the exact Content-Range.
- Narrowing: each float64 bit pattern goes through a 256-entry table (0.0..255.0 → 0..255). Any other value is fatal, including fractions, negatives, -0.0, NaN, Inf and values above 255, so the narrowing is lossless.
- Excluded: SpikingBandPower and the kinematics are never fetched. Timestamps are used only for validation and for counting recording pauses: 5 sessions have pinned pauses.

## Accepted output

- Samples: 60
- Values = bytes: 139,442,112 (uint8)
- Sample size: 2,001,408 to 2,751,456 values (T = 20,848..28,661); median 2,302,416
- Aggregate SHA-256: `d783e6631baea6532b59d8efa65930a310b861b9179c3ddf438de80ba238bedf`
- Value histogram:

  | Value | Count |
  |---|---|
  | 0 | 130,689,483 |
  | 1 | 7,046,342 |
  | 2 | 1,283,207 |
  | 3 | 258,925 |
  | 4 | 57,352 |
  | 5..9 | 40,908 |
  | 10..12 | 65,874 |
  | 13 | 20 |
  | 14 | 1 |

- Zero share: 0.9372 overall, 0.897–0.973 per session
- Download: 1,151,744,548 bytes on disk. That is 1,115,536,896 bytes of data spans, 11,620,176 bytes of timestamps spans, and the HDF5 metadata blocks plus API JSON.

## Judge checks

- **Gate:** `gate.py` gives PASS with no warnings.
- **verify.sh:** I re-ran it myself and it exited 0. The selftest rejected all 15 corrupted variants. The independent re-walk and re-narrowing (`int()` plus a round-trip check) byte-matched all 60 samples. `build.sh` and its Python read only cached `.data` files.
- **Bytes:** I unpacked the float64 spans of 3 sessions with `struct`. They match the uint8 samples with 0 mismatches, the float64 values are exact integers, and the timestamp steps are 20 ms (19/21 ms from millisecond rounding).
- **Genuine neural data:**
  - Population lag-1 autocorrelation is 0.16–0.54.
  - Channel rates run from a ~0.3 Hz noise floor to ~69 Hz.
  - Channels above 5 Hz fall from 24 (2020) to 3–13 (2023), consistent with array aging.
  - Silent channels per session are at most 3, and no two sessions share a date.
- **Fill warning (mode share 0.95 in the zlsim measurement):** I rule these zeros genuine measurements, "no crossing in this bin", not fill.
  - There is no sentinel.
  - The longest run of all-zero time bins in any session is 6 bins (120 ms); only 9,267 of 1,452,522 bins are all-zero.
  - Channel rates of a few Hz leave most 20 ms bins empty.
  - These counts are the standard intracortical BCI decoder input.
- **High counts (10 and above):** three sustained noisy electrodes, ch94 in ses-20220418 and ses-20230608 and ch25 in ses-20220926, each in about 94–98% of bins, plus sporadic bins in three other sessions. All are kept as source content, as documented. Their share of all values is negligible.
- **Rights:** I fetched the live DANDI version and dandiset records. They report CC-BY-4.0, OpenAccess and embargo OPEN.
- **Novelty:**
  - `novelty.py --url` finds only other DANDI recipes on the same host.
  - The terms match nothing locally or downstream.
  - The type/instrument/archive lookups return 0 matches.
  - The vocabulary and the downstream directories contain no binned spike counts.
- **Homogeneity:** one subject, the same 96 channels, one threshold, one bin size and one writer. CO and RD are two styles of the same task.
- **Volume:** 60 of 312 sessions, stratified evenly over 3.5 years, about 139 MB, sized above the downstream ~100 MB need. The download is an 8x float64 inflation of a large absolute signal; no leaner source exists.
