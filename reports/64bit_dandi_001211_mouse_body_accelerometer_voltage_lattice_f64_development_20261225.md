# DANDI:001211 mouse body-accelerometer voltage float64 development

## Outcome

Accepted `dandi_001211_mouse_body_accelerometer_voltage_lattice_f64`. The family comes from the CC BY 4.0 DANDI:001211 draft dandiset (Rauscher et al., "Neurovascular impulse response function (IRF) during spontaneous activity differentially reflects intrinsic neuromodulation across cortical regions", Devor and Boas labs).

The family is the analog accelerometer output voltage that records the body movement of head-fixed Thy1-jRGECO1a mice during resting-state widefield cortical imaging. The DAQ samples it at 30 kHz and stores it as calibrated volts on an affine ADC lattice. Accelerometry already exists in the corpus at 64 bits (Valve Index IMU, GRACE-FO ACH1B, HAR smartphone), and so do f64 DAQ-voltage lattices (sniff thermistor 000217, Allen running-wheel encoder, uOttawa encoder pulses). This recipe is a new source of accelerometry in a known representation: `new_content_same_modality`. Strict v2 measured it OK: nearest family `citibike_2024_trip_geocoords_f64:end_latitude_f64` at fdist 0.2022, d_bf 0.418, best_bf 17.24, Transformer gap +0.14%.

## Source and rights

- Source: DANDI Archive dandiset 001211, draft version only (no published DOI version). There are 77 assets of 10–51 GB, 2.19 TB in total, from 15 subjects with sessions dated 2023-07-12 to 2024-08-20.
- License: CC-BY-4.0. The version metadata states `"license": ["spdx:CC-BY-4.0"]` and access `dandi:OpenAccess`, every asset reports `dandi:OpenAccess`, and the embargo status is OPEN.
- Draft-drift protection: `sessions.tsv` pins asset id, path, size, blob id, dandi-etag and sha2-256 for all 77 files. `chunks.tsv` pins the address, stored size and sha256 of all 1,361 leading compressed chunks. Every 206 response must carry `Content-Range START-END/<pinned size>` and the pinned ETag. The manifest pins the aggregate sha256.
- Attribution: the citation is copied verbatim from the draft's `citation` field.

## Shape and conversion

- Natural record: one widefield-imaging session NWB file, containing `/processing/behavior/BehavioralTimeSeries/accelerometer/data`, an `<f8` (N, 1) array with N = 17,991,099–89,991,060 (10–50 min at 30 kHz).
- Bounded prefix: whole sessions are 144–720 MB each as float64, so all 77 together would far exceed the 1 GB cap. Each sample is the leading 750,000 values (25.0 s), taken from the leading ceil(750000 / C) whole deflate chunks, which are fetched as one contiguous byte range per file.
- Decode: pure-stdlib HDF5 subset reader, reused from the accepted `dandi_haesemeyer_zebrafish_plaid_fish_heading_f64` recipe. It validates the TimeSeries description, unit V, conversion 1.0, offset 0.0, rate 30000.0, deflate-3 as the only filter, and a complete chunk grid.
- Chunk layouts: (C, 1) with C = 117176, 87882 or 70313 (23 sessions), and zero-padded (C, 2) with C = 35139–63282 (54 sessions). In (C, 2) chunks, column 1 lies outside the (N, 1) dataspace; it must be all 0x0 bits and is dropped.
- Values: emitted unchanged as little-endian float64, with no rescaling, offset removal or ADC-code recovery.
- Lattice groups (steps agree to within 0.08%):

  | group | sessions | step (mV) | baseline (V) |
  |---|---|---|---|
  | A | 17 | 0.3223058 | 2.15–2.22 |
  | B | 16 | 0.3223069 | 2.99–3.09 |
  | C | 44 (2024) | 0.3220394 | 1.79–1.99 |

- Excluded: the pupil and whisking series of the same BehavioralTimeSeries, and all imaging data.

## Accepted output

- Pinned sessions: 77. Kept: 77. Dropped (flatline or duplicate): 0.
- Subjects: 15
- Primary samples: 77 × 750,000 values
- Primary values: 57,750,000
- Primary bytes: 462,000,000
- Value range: 1.789051–3.424388 V
- Distinct values per sample: 35–1,578. Top value share: at most 0.1327.
- Zeros: 0. Float32-exact values: 0.
- Maximum same-subject equal-value share: 0.0634. Maximum equal-step share: 0.1233.
- Downloaded: 89,623,638 bytes (81,495,968 B of leading-chunk runs plus 4 KiB HDF5 metadata blocks).
- Aggregate SHA-256: `5fe18b66a918cd73632c35c0e58f14bdc947945655fe42f875beeb4cfa9af561`

## Judge checks

- **Gate:** `python3 tools/autocollect/gate.py` PASS with no warnings.
- **verify.sh:** I ran `bash staging/<id>/verify.sh`, which re-ran the selftest and then `verify_accel.py`: 77/77 samples, byte-compared, and the aggregate matches the manifest pin.
- **Local-only build:** grep finds no network I/O in the Python scripts, and build.sh reads cached metadata and runs only. download.sh, accel.py, range_lib.sh and selftest.py all predate the download run. The pins added afterwards (the chunk sha256 column and the aggregate) are enforced by the same `decode_session` that build uses.
- **Independent decode:** I re-decoded sessions 2 (117176x1), 23 (35157x2) and 75 (35155x2) with my own stdlib code: chunks.tsv addresses, sha256 check, `zlib.decompress`, `struct.iter_unpack('<dQ')`. All three are byte-identical to the samples, and the padding words are all zero.
- **Byte inspection of 11 samples:**
  - Full 52-bit mantissas (low 32 bits nonzero in 1000/1000 words) and exponents 0x3FF/0x400.
  - Every sample lies on its affine lattice. Noise is 3–84 LSB std, and lag-1 autocorrelation is 0.64–0.995.
  - Runs of equal consecutive values are at most 4–11 long and decay geometrically, so this is natural noise, not a held or upsampled signal.
  - The difference-code distribution is consistent with the measured noise.
- **Duplicates:** my search for time-shifted copies, matching 16-value lattice-difference windows across every same-subject pair (including all obj-* siblings), found 0 matches. Same-position equal-value share is at most 6.3%.
- **Rights:** I fetched the version metadata myself (CC-BY-4.0, OpenAccess, embargo OPEN, 77 assets). Running the recipe's `check-metadata` against a fresh live asset listing passed for all 77 pins. No credentials appear in any script. The subjects are laboratory mice; the genotype tg.Thy1_jRGECO1a in the listing confirms the recipe, and the scout card's "GCaMP" was wrong.
- **Novelty:**
  - `novelty.py --terms` finds no other DANDI:001211 recipe.
  - `--type inertial_vibration` lists 13 families, including three at f64; instrument line and archive have 0 matches.
  - `novelty.py --url` crashed with "Invalid IPv6 URL" on some other recipe's URL. This is a tooling defect, and the term search covers the same ground.
  - The driver's Strict v2 result is OK, with no redundant, sibling-clone, fill or interleave flags.
- **Homogeneity:**
  - One quantity, unit, rate and NWB field.
  - The three calibration groups share the converter step to 0.08% and differ only in DC baseline and rig noise floor, which I judge to be content variation, not separate regimes. The recipe's optional narrowing to group C alone was not needed.
  - The quietest sample (Thy1-302 2024-07-29, 35 levels) passes the flatline rule and is 1 of 77.
