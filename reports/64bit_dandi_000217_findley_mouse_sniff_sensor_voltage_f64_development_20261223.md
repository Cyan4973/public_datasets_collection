# DANDI:000217 mouse intranasal thermistor sniff voltage float64 development

## Outcome

Accepted `dandi_000217_findley_mouse_sniff_sensor_voltage_f64` after one repair cycle.

Each sample is one distinct behavioural-session recording of the raw nasal sniff signal from Findley et al. (2021): a freely moving mouse doing two-alternative odour-gradient search. The values are the amplified output voltage of an intranasally implanted thermistor (TE GAG22K7MCD419, custom TLV2460 amplifier), sampled at 800 Hz and stored as native little-endian float64. This is the first nasal-respiration signal in the corpus at any width. The only other respiration families are 16-bit clinical impedance waveforms, so the novelty is a new quantity, not a new modality.

The repair cycle added an amplifier rail-saturation exclusion, implemented separately in build and verify. It removed one recording that was pinned at the rails for most of its length. The same cycle corrected the README and manifest on rails, front-end regimes, float32 exactness and Strict v2 numbers.

## Source and rights

- Source: DANDI Archive dandiset 000217, published immutable version `0.220125.2004`, "Sniff-synchronized, gradient-guided olfactory search by freely moving mice -- Behavioral Dataset". It has 1,121 NWB assets, 25 subjects and 2,152,038,728 bytes.
- License: version metadata `"license": ["spdx:CC0-1.0"]`, access `dandi:OpenAccess`, status Valid. I confirmed this on both the cached `version.json` and a live `/info/` query. `download.sh` re-checks license, access, the assets summary and the full listing on every run, and checks OpenAccess per asset.
- Transport: the public S3 blob URLs listed in each asset's `contentUrl`, with no presigned URLs. Fetches are resumable and stall-bounded. Each file must match its pinned size and DANDI sha2-256.
- Subjects are laboratory mice, so there is no personal data.

## Shape and conversion

- Selection: all 122 assets larger than 1 MB, the session files of 11 mice, pinned in `sessions.tsv` and re-derived from the live listing.
- The source repeats sniff arrays byte for byte across consecutive sessions, an upstream conversion defect. The 122 files hold only 27 distinct arrays, and the build keeps the first carrier of each.
- Decode: the pure-stdlib strict HDF5 subset reader `nwb_hdf5.py`, imported from the accepted `dandi_allen_openscope_npx_running_wheel_encoder_voltage_f64` recipe, resolves `/acquisition/sniff_signal/data`. It requires a contiguous, unfiltered H5T_IEEE_F64LE dataset with unit V, conversion 1.0, resolution -1.0 and no offset. The stored span at byte 3,464 is copied unchanged.
- Value policy, applied identically in build and verify; a failing session is excluded whole:
  - rate attribute 0.00125 s (it is the sample interval, mislabelled as `rate`);
  - finite values on the common affine lattice v=(k+0.9741124168)*0.0006362598384555 V;
  - range within ±10 V, at least 64 distinct values, top value at most 50%, float32-exact values at most 1%;
  - at most 5% of values within 8 codes of the amplifier rails (codes -2198 / 5585, i.e. -1.398 / +3.554 V);
  - no whole, head or tail duplicate of an earlier kept session.
- Realized exclusions: 95 identical copies, plus `mouse2070_ses01_obj-1rgzk14` for rail saturation (67.3% of values at the rails).
- float64 is the native and honest width: the step is non-dyadic, so a float32 rewrite would be lossy, and integer-code re-encoding would be a local numericization.

## Accepted output

- Session files fetched and validated: 122, 1,964,202,076 bytes
- Distinct sniff arrays: 27; excluded for rail saturation: 1
- Primary samples: 26, from 11 mice. Per mouse: 2054: 6, 2073: 4, 2064/2065/2066/2068/2070/2071/2072: 2 each, 2069: 1, 2086: 1.
- Primary values: 52,155,925
- Primary bytes: 417,247,400
- Sample size: minimum 1,930,825 values (2068_ses08), median 1,976,400, maximum 2,239,825 (2054_ses12); 40-46 min at 800 Hz
- Value range kept: -1.4017 .. 3.5656 V (codes -2204 .. 5603); 556-3,373 distinct values per session
- Strict v2: OK.
  - Own ratio 11.77, production geomean 12.22, gap +0.44%; top op `zl.tokenize_numeric_sorted`; mode share 0.0075.
  - Nearest `household_power_uci:power_voltage` at fdist 0.1758, then NOAA CORS signal strength at fdist 0.345 (d_bf 0.149).
  - No redundant series, sibling-clone, fill or interleave flags.

## Caveats carried into the corpus

- Two analog front-end regimes share one DAQ step, phase, unit and rate:
  - 6 early recordings (2054 ses02/03/06, 2065 ses01, 2066 ses01/02): baseline at or below 0 V, smooth; first-difference lag-1 AC +0.17..+0.67, difference SD 4.5-5.8 codes.
  - 20 later recordings: white-noise dominated at the sample level; AC -0.25..-0.49, SD 8.5-14.7 codes.
  - The README documents this. It has one small slip: its skew range for the later group (-2.1..+1.5) omits mouse2086_ses08 at -16.7.
- Two kept sessions touch a rail:
  - mouse2069_ses04: 2.01%, the last ~1.5 min of an upward baseline drift.
  - mouse2086_ses08: 0.28%, brief downward artifact spikes.
- Per-mouse coverage is uneven.
- The recipe depends on `nwb_hdf5.py` in another accepted recipe's scripts directory.

## Judge checks

- `python3 tools/autocollect/gate.py staging/<id>`: PASS, no warnings.
- `bash staging/<id>/verify.sh`: run by me, exit 0, 26 samples / 52,155,925 values / 417,247,400 bytes, 95 identical copies. `build.sh` reads only cached metadata and local NWB files.
- Byte inspection (stdlib `array`/`struct`, all 26 samples):
  - maximum lattice error 3.6e-10 codes; index min, max, distinct, top_count and rail_share all reproduced;
  - f32-exact values only in 5 early sessions (at most 3,160 occurrences);
  - per-minute code profiles show no flat or dead minutes;
  - rail contact confirmed as above;
  - two-regime statistics reproduced;
  - 2073_ses04 and 2054_ses02 samples are byte-equal to `src[3464:3464+8N]`;
  - content-anchored 256-value window hashing found no content shared between any two samples.
- Rights: cached and live DANDI version metadata both give CC0-1.0, OpenAccess and status Valid. No credentials in the scripts.
- Novelty:
  - `novelty.py --terms sniff thermistor Findley 000217 olfactory nasal`: no matches besides this candidate and unrelated thermistor-temperature families.
  - `--type/--instrument/--archive`: 0/0/0.
  - The vocabulary has no respiration type at 64 bits.
  - `novelty.py --url` crashed on URL parsing ('Invalid IPv6 URL'). I replaced it with a grep of `datasets/` and `attempts/dataset_status.tsv` for 000217: no DANDI manifest or registry row refers to it.
- Repair compliance:
  - The rail rule is implemented separately in `sniff.py` (exact integer test) and `verify_sniff.py` (codes from the inferred step).
  - The self-test covers an 8% rejection case and a 3% acceptance case.
  - `rail_share` is in the index and recomputed by verify.
  - Manifest counts are updated to 26 / 417,247,400.
  - The README corrections on rails, exclusion, regimes, float32 and Strict v2 are present.
