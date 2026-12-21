# BatteryDigitalTwin EV BMS per-cell voltage uint16 development

## Outcome

Accepted `hf_batterydigitaltwin_lfp_ev_bms_cell_voltage_mv_u16`. It holds the per-cell voltages that the BMS of 102-cell-series LFP traction packs reports frame by frame, for an electric-vehicle fleet. The values are stored as native millivolt codes in little-endian uint16, one complete vehicle-day per sample.

No local or downstream family carries EV-fleet BMS per-cell voltage frames, and nothing battery-related exists at 16 bits. The existing battery families all come from other instruments:

- `rwth_isea_home_storage_battery_voltage_f32`: home-storage pack voltage
- `kollmeyer_panasonic18650pf_drive_cycle_voltage_f64`: single-cell cycler voltage
- `zenodo_battery_eis_complex_f32`: impedance spectra
- `bsebench_tri_attia_oed_arbin_cell_current_f32` and `borealis_mcmaster_a123_hev_wltp_aging_ah_current_f64`: cycler current and charge throughput

Strict v2 returns STRONG with no clone.

## Source and rights

- Source: Hugging Face dataset `BatteryManagerX/BatteryDigitalTwin`, commit `db92286f67df66a7af5ef80684991f09eaf395d1`. It holds 30 files, `vehicle11.csv` to `vehicle40.csv` (696,910,252 to 4,365,897,390 bytes, 39.5 GB in total), plus a 28-byte `README.md`.
- License: Apache-2.0. The whole dataset card is the front matter `---\nlicense: apache-2.0\n---` (sha256 `98b45ea81164d1e1a1dd82255207053b15cd6c69d922a1c5cf3387ce604d4b74`), and the HF API cardData agrees. The repository is public and ungated.
- Provenance caveat: the uploader, `fudaocheng` (member of the Shanghai AI Lab KnowledgeXLab and InternScience orgs; the BatteryManagerX org also includes battery researchers), names no upstream collector or fleet. The column names resemble GB/T 32960 EV-monitoring message fields. That is an observation, not a sourcing claim. No conflicting terms were found.
- No personal data: vehicles appear only as `vehicleNN`, there are no GPS, VIN or plate fields, and only cell voltages are emitted.

## Shape and conversion

- Download: one 40,000,000-byte window per vehicle CSV, starting at the largest MiB multiple at or below half the file size (1.2 GB in total). Each range response must be HTTP 206 with a Content-Range total equal to the pinned file size. Every window passes a semantic CSV check and is sha256-pinned in `scripts/windows.tsv`.
- Parsing: `csv.reader` reads the rows, because the 102-element cell array is a quoted, multi-line numpy-style field. Volts with at most 3 decimals become integer mV by exact string arithmetic. A kept frame off the 1 mV lattice is fatal; none occurred.
- Frame validity: 17 fields, `cell_battery_total == 102.0`, exactly 102 cells, and each cell 0 or in 2000..4000 mV. This excludes blank rows, 1-cell rows and misdecoded frames carrying protocol header words.
- Days: the first and last calendar day of each window are dropped as partial. Exact duplicate rows are removed and frames are stably sorted by acqtime. A day is kept only with at least 360 frames, at least 20 distinct values and a most-common value under 50 %.
- 0 mV is the source's missing cell reading. It is kept natively and counted per sample.

## Accepted output

- Rows parsed: 1,552,205. Dropped: 272,485 edge-day frames, 4,561 blank rows, 442 duplicates, 114 out-of-range (misdecoded) frames and 21 frames without exactly 102 cells. 5 interior days failed the day policy (4 too short, 1 mostly at rest).
- Primary samples: 284 vehicle-days from 28 vehicles (2025-04-19 to 2025-08-03). Vehicles 20 and 35 yield none because their windows span only two calendar days.
- Primary values: 129,675,252 (1,271,326 frames × 102)
- Primary bytes: 259,350,504
- Sample size: minimum 40,902, median 443,190, maximum 2,001,240 values
- Values: non-zero cells span 2,493..3,656 mV. Zeros (missing readings) are 41,362 values (0.03 %) in 216 samples.
- zlib-6 ratio: min 2.89, p10 3.44, median 4.24, p90 6.53, max 24.29
- Strict v2: STRONG. best_bf 5.0457, top op `zl.range_pack`, gap_pct -12.53. Nearest family is local `mitbih_arrhythmia_physionet:mitbih_v2_1d_var` (fdist 0.386, d_bf 0.27, c_top3 0.28). No redundant series, sibling clones, fill warnings or interleave warnings.

## Judge checks

- **Gate:** `tools/autocollect/gate.py` passed with no warnings.
- **Verify:** I re-ran `verify.sh` and got verify=ok in 99 s. Its independent decoder (byte row cutting, hand-written quote-aware splitter, float() plus lattice check) byte-matches all 284 samples, the index fields, the dropped-day list and the manifest totals.
- **Local-only build:** `build.sh` and the scripts make no network calls, and no script contains credentials.
- **Rights:** I fetched the pinned README myself (28 bytes, sha256 matches) and checked the HF API metadata, the commit authors and the org membership. A web search found no upstream release with conflicting terms.
- **Bytes and physical consistency:**
  - In all 30 windows, the 102 cell voltages sum to the `total_voltage` column (median ratio 0.9995..1.0010, p1/p99 within about ±1.5 %). This confirms the unit, the cell count and slot alignment.
  - I spot-checked three raw CSV rows against decoded first frames; all match exactly.
- **Zeros:** they fall in aligned 4-cell groups (one BMS message), plus 87 all-zero frames. Zero-led frames are not 8-slot-shifted header frames (46 matched aligned, 2 matched shifted).
- **Low values:** values below 2,950 mV occur in whole low frames (frame median about 2,990 mV), i.e. real deep discharge.
- **Duplicates:** all 284 sample sha256s are unique. The 16,946 cross-vehicle identical frames all have at most 4 distinct values (balanced resting packs), so they are not copied data.
- **Homogeneity:** the 2 s cadence days of vehicles 23 and 38 (4 samples, 4 % of values) compress within the family's spread (zlib about 8..11), so they do not form a separate regime.
- **Novelty:** `novelty.py` (run through a tolerant URL wrapper, because the tool crashes on a malformed URL in another recipe) matches the source only to this staging recipe. Lookups by measurement type, instrument and archive return 0 families. No downstream battery family exists.
