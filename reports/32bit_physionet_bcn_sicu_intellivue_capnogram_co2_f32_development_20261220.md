# PhysioNet Barcelona SICU IntelliVue capnogram (CO2 waveform) float32 development

## Outcome

Accepted `physionet_bcn_sicu_intellivue_capnogram_co2_f32`. Each sample is the complete airway CO2 partial-pressure waveform (a capnogram, mmHg, 62.5 Hz) of one ICU recording. It was recorded by Philips IntelliVue bedside monitors with VitalRecorder in the surgical ICU of Hospital Clínic de Barcelona, and is stored as the publisher's native little-endian float32.

Novelty is `new_source`: the barcelona-sicu-signals archive is new to the corpus. The breath-resolved capnogram is also a new quantity. The only CO2 capnometry family is `vitaldb_solar8000_etco2_mmhg_u8`, a ~2 s end-tidal integer trend (also downstream as `solar8000_etco2_mmhg_u8`). Clinical bedside waveforms already exist at other widths (PPG, respiration, ICP, ABP), so this is not a new modality.

Strict v2 verdict: OK.
- Nearest family: `local:bike_sharing_uci:bike_temp`, fdist 0.3038, d_bf 0.1745, c_top3 0.2138.
- best_bf 11.769, top operation `zl.tokenize_numeric_sorted`, gap 7.81%.
- No redundant, sibling-clone, fill or interleave flags.

## Source and rights

- Source: PhysioNet `barcelona-sicu-signals` 1.0.0, open access, served anonymously from `https://physionet.org/files/barcelona-sicu-signals/1.0.0/`.
- License: CC BY 4.0.
  - `LICENSE.txt` is the full "Creative Commons Attribution 4.0 International Public License" text (sha256 `9a78e7f2…0b35fb2`, listed in the pinned `SHA256SUMS.txt`).
  - The project README (also sha-pinned) says: "Creative Commons Attribution 4.0 International (CC BY 4.0). The data may be freely used, shared and adapted, provided appropriate credit is given."
  - The live project page shows the Open access policy: "Anyone can access the files, as long as they conform to the terms of the specified license."
- De-identification: no absolute dates or times, no device or bed ids, no patient information, k-anonymity k ≥ 10. Ethics approval CEIm HCB/2026/0496. Only the CO2 waveform samples are emitted.
- Pinning: `SHA256SUMS.txt` is pinned by size and sha256. `sources.tsv` (sha256 `ed341200…`) pins the filename, exact size, publisher sha256 and CO2 track id of 65 recordings, 1,192,132,246 B in total. The download total, including provenance files, is 1,193,865,780 B.

## Shape and conversion

- **Selection** (`discover.sh`, reproducible):
  1. Start from `metadata.json` sessions of at least 60 min, with at least 3 waveform tracks and at most 40 MB: 1,803 files.
  2. Keep files whose 16 KB partially gunzipped head lists a `CO2` waveform track (rectype 1, float32, 62.5 Hz, gain 1, offset 0) together with an `AWAY_CO2_ET` numeric track: 195 files.
  3. Take 65 evenly spaced entries by filename.
- **Decode**: stream-gunzip each file and check the `VITA` magic. Parse type-0 trkinfo and type-1 rec packets, keeping only rec packets with that file's CO2 tid. Stable-sort them by `dt`, skip exact re-emissions (same `dt`, same bytes), and copy the float32 samples verbatim. There is no gap filling, resampling, scaling or remapping. Each recording becomes one natural-record sample, `vitals_NNNNN_co2.bin`.
- **Keep rule** (re-derived by verify): no non-finite values, at least 112,500 values, at least 20 distinct values, at least 5% of values ≥ 20 mmHg, and a mode share below 0.8.
- **Values**: all values sit on one 100/4095 mmHg grid with a 97.68 mmHg (4000-unit) clamp. The effective quantization step is 6 grid units in 35 recordings, alternating 7/8 units in 27 and 10 units in 2. All three variants share identical track headers, the same waveform shape and overlapping compression statistics.
- **Width**: float32 is the publisher's stated native storage ("Waveform samples are stored as 32-bit floats in physical units"). No value is float16-exact. Recovering integer codes would be a local remap.

## Accepted output

- Recordings pinned: 65. Kept: 64. Dropped: 1 (`vitals_00408`, shorter than 30 min, 34,064 values).
- Primary samples: 64.
- Primary values: 55,811,712.
- Primary bytes: 223,246,848, about 249 h of waveform.
- Sample size: minimum 229,248 values (vitals_02605), median 760,720, maximum 2,323,392 (vitals_01831).
- Value range: 0.0–97.68 mmHg, with 265–643 distinct values per sample.
- Exact re-emitted packets skipped: 6 files (00009, 00283, 00337, 00368, 00388, and the dropped 00408). In each, every CO2 packet appears twice. Coverage after dedup is 1.00.
- Out-of-order packets reordered: 2, in vitals_03005. No truncated tails.
- Coverage (values / (62.5 Hz × packet span)): 0.96–1.00 per file.
- Device-floor flat runs at 2.442 mmHg (each ≥ 30 s): 61.7% of vitals_02724, 45.7% of vitals_00009 and 22.3% of vitals_03658, about 2% of values dataset-wide. The maximum mode share is 0.617, under the 0.8 guard.

## Judge checks

- `tools/autocollect/gate.py staging/<id>`: PASS, no warnings (values 55,811,712, bytes 223,246,848, 64 samples, median 760,720).
- I ran `verify.sh` myself: exit 0 in 47.7 s, "verify ok: 64 samples, 55811712 values, 223246848 bytes, drops={'shorter_than_30min': 1}". The verifier uses an independent `gzip.open` reader and checks source size and sha256, sample bytes, index fields, drops, stray files and manifest totals.
- `build.sh` reads only local `.data/downloads`. The download log shows 65/65 files fetched with the semantic head-check passing, and the failures file is empty. No script contains credentials.
- Bytes, read with struct/array:
  - Every distinct value in all 64 samples is an integer multiple of 100/4095 mmHg.
  - No distinct value has a zero low 16-bit mantissa, so the float32 is not hollow.
  - Breath autocorrelation peaks at 2.5–4.6 s.
  - Upstroke counts match about 20 breaths/min over each recording's duration.
  - The packet-boundary/interior |diff| ratio is 0.96–1.04, so there are no ordering or dedup seams.
  - Content-anchored window hashes show 1 shared hash out of 293,377, and all 64 sample sha256 values are unique: no overlap or duplicates.
  - The sequential values are smooth, so each sample holds a single component, not an interleave.
- Homogeneity:
  - I parsed the CO2 trkinfo of one or more files per lattice variant (00283, 02303, 00836, 02682, 01329, 04210). All read mmHg, display 0–50, 62.5 Hz, with no device info.
  - Median 25→75% upstroke is 5–6 samples in every variant.
  - Median zlib ratio is 6.48 for the 6-unit step and 6.02 for the 7/8-unit step; within-variant ranges are 4.7–15.0 and 4.5–11.6.
  - Delta entropy is 3.08 vs 3.62 bits, with within-variant ranges of 1.6–4.0 and 2.4–4.4.
  - The effective-step variants are therefore one compression regime on a common grid, not separate scales.
- Rights: I read `LICENSE.txt` and the project README locally (sha256 matches `SHA256SUMS.txt`) and confirmed the access policy and license on the live PhysioNet project page.
- Novelty: `novelty.py` ran through a /tmp wrapper because it crashes with "Invalid IPv6 URL" on another recipe's URL.
  - `--url`: same-host PhysioNet recipes only.
  - `--terms` capnogram, capnography, intellivue, barcelona-sicu, vitalrecorder, etco2, airway: only the ETCO2 trend and the rejected Primus AWP.
  - `--type`, `--instrument` and `--archive`: 0 matches each.
  - `--vocabulary`, plus a grep of downstream `transformer/source_data` and `numeric_datasets`: no CO2 waveform at any width.
- Non-blocking nit: the manifest `semantic_meaning` names only the 600/4095 and 700/800 steps. The 1000/4095 step in 2 recordings is documented in the README.
