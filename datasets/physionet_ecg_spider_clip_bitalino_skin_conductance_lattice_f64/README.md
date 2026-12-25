# PhysioNet ecg-spider-clip 1.0.0: BITalino raw skin conductance (EDA), float64

Source: PhysioNet "Electrocardiogram, skin conductance and respiration from
spider-fearful individuals watching spider video clips" 1.0.0 (Ihmig et al.,
Saarland University / htw saar, 2020, DOI 10.13026/sq6q-zg04), open access
under ODC-By 1.0.

## What is collected

- One sample per subject: `VPxx/BitalinoGSR.txt` column 1, which holds skin
  conductance in uS from a PLUX BITalino EDA sensor (100 Hz, 10-bit ADC).
  Every row is kept in file order and each recording covers one whole
  spider-video exposure session.
- Values are the publisher's transfer-function output, printed with 15
  significant digits. Every value sits on one affine 10-bit lattice
  `v = -12.5689449347195 + k * 0.05194481382978723` uS, with `k` from 0 to
  1023. The step equals `50 / (0.94 * 1024)`. It fits all 1,000 levels seen in
  the head and tail range probes to within 2e-12 code units. Because the step
  is not dyadic, 0 % of the values are float32-exact, so float64 is the
  faithful width.
- Negative values come from the sensor offset that the project page documents
  ("value range from -12.6 uS to 41 uS (negative values are sensor-related
  ...)"). They are kept. The recipe never snaps, shifts, filters or resamples
  values.
- Not emitted: the timestamp column (irregular Windows timestamps), the
  constant `Raw` label, and the ECG, respiration and trigger files. The ECG
  and respiration values are dyadic and float32-exact, so they form a
  different regime.

## Homogeneity and the keep rule

The probes covered the first and last 64 KB of all 57 files. They found one
transfer function in 56 files. VP80 is the exception: it uses a dyadic
0.09765625 uS step and all of its values are float32-exact, which is a
different regime. Build and verify implement the same per-file rule in
independent code, scan every row, and exclude a subject whole when any of
these holds:

- any row is malformed;
- any value falls outside [-20, 60] uS;
- fewer than 99.9 % of rows are on the lattice;
- more than 1 % of values are float32-exact;
- the file has fewer than 1,000 rows or is bit-constant.

Exclusions, and per-file lattice and float32 fractions, go to
`filtered/<id>/ingest_stats.json`.

## Realized output (build of 2026-12-25)

- 56 subjects kept. VP80 is excluded: 0 of its 209,650 rows are on the
  lattice and all of them are float32-exact.
- Every kept file is 100 % on the lattice, with 0 off-lattice rows and 0 %
  float32-exact values.
- 12,919,821 float64 values, 103,358,568 bytes. Samples hold 196,639 (VP41)
  to 405,454 (VP64) values; the median is 224,516.5. At 100 Hz that is
  32.8 to 67.6 min per session (median about 37 min), in line with the
  publisher's "approximately 35 minutes" per record.
- Global range: -12.5689449347195 to 40.3628203578337 uS.
- 3,172,166 values (24.6 %) are negative, all in the documented offset
  region. VP39 and VP47 are entirely negative, VP74 is 99.7 % negative,
  VP12 97.1 % and VP76 90.4 %; VP53 (86.0 %), VP51 (80.1 %), VP62 (78.9 %),
  VP05 (74.0 %), VP08 (60.8 %) and VP65 (55.7 %) are also mostly negative.
  18 of the 56 subjects never go negative.
- Each subject has 81 (VP47) to 751 (VP68) distinct levels, and 69.8 % (VP72)
  to 89.2 % (VP29) of consecutive values repeat.
- Strict v2: verdict STRONG, not redundant, no fill or interleave warnings.
  The nearest family is noaa_coops_water_temperature_f64 at fdist 0.449.

## Scripts

- `discover.sh`: regenerates `scripts/spider_pins.py` from SHA256SUMS.txt and
  the 57 folder listings. It fetches metadata only.
- `download.sh`: fetches SHA256SUMS.txt, LICENSE.txt and the 57 GSR files,
  434,606,841 bytes in total. Each file is pinned by size and SHA-256. The
  fetch uses `curl -L -C -`, is bounded by stall detection, and promotes a
  `.part` file only on an exact match. The script also saves the landing page
  and checks the license and description strings. `scripts/spider_download_check.py`
  checks the row format and writes `download_inventory.json`.
- `build.sh` runs `scripts/spider_build.py`: `float()` parsing, `struct '<d'`,
  then the samples, the index and ingest_stats.json.
- `verify.sh` runs `scripts/spider_verify.py`, which re-derives everything with
  its own parsing:
  - a byte-level CRLF splitter;
  - an exact rational decimal decoder, self-tested against `float()`;
  - exact rational lattice arithmetic;
  - a float32-exactness test based on `as_integer_ratio`.

  It then compares the bytes, the index fields, the exclusions, the totals and
  the manifest totals.
- `scripts/spider_synth.py`: synthetic self-test input with two lattice files,
  one VP80-like dyadic file and one malformed file.

## Self-test (from /tmp)

```
python3 -I scripts/spider_synth.py --data-root /tmp/x
python3 -I scripts/spider_build.py --download-dir /tmp/x/downloads/<id> --samples-root /tmp/x/samples/<id> \
  --index /tmp/x/index/<id>/samples.jsonl --stats /tmp/x/filtered/<id>/ingest_stats.json --data-root /tmp/x --min-kept 2
python3 -I scripts/spider_verify.py ...same paths... --min-kept 2
```

## Novelty

This is the first BITalino and the first 64-bit EDA family in the corpus. The
only EDA family so far is `physionet_bigideas_e4_eda_f32` (Empatica E4, 4 Hz,
float32-exact). The nearest f64 ADC-lattice physiology families are
`physionet_cogwear_muse_s_raw_eeg_microvolt_lattice_f64`,
`physionet_cpap2022_venturi_respiratory_flow_f64`, and the dandi
ABP/TCD and accelerometer lattices. Whether this family is truly distinct is
decided by the Strict v2 gate. The very high hold fraction (about 70-89 %)
and slow tonic drift are what set it apart.
