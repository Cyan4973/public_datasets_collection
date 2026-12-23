# physionet_shareedb_holter_ecg_fmt80_i8

Lead III of 24 complete nominal-24-hour ambulatory Holter ECG recordings from
the PhysioNet **SHAREE** database 1.0.0 (Smart Health for Assessing the Risk of
Events via ECG; 139 hypertensive outpatients aged 55+, Centre of Hypertension,
University Hospital Federico II, Naples). The data is the recorder's native
8-bit WFDB **format 80** values, stored as signed int8. One sample is one
complete record.

- Source: <https://physionet.org/content/shareedb/1.0.0/>, with data fetched
  from PhysioNet's anonymous open-data bucket
  `https://physionet-open.s3.amazonaws.com/shareedb/1.0.0/`.
- License: Open Data Commons Attribution License v1.0 (ODC-By 1.0). The
  project page says: "Anyone can access the files, as long as they conform to
  the terms of the specified license." `download.sh` keeps the landing page
  as evidence. Cite Melillo et al., PLoS ONE 2015
  (doi:10.1371/journal.pone.0118504), and the database
  (doi:10.13026/C2RC7C).
- Output: one primary series, `sharee_holter_ecg_lead_iii_fmt80_i8`:
  24 samples and 251,692,032 int8 values. Each sample has 9.8 M to 11.1 M
  values, which is about 21 to 24 h at 128 Hz.
- Download: 755 MB of `.dat` plus a few KB of headers and lists. All three
  interleaved leads have to be fetched in order to keep one.

## Record selection

Every one of the 139 release headers declares 3 signals at 128 Hz, all in
format 80 with 8-bit ADC resolution, with leads `III`, `V3`, `V5` in that order.
The only difference between records is the calibration:

| gain string | records |
|---|---|
| `35(-5)/mV` | 48 |
| `36(-5)/mV` | 75 |
| `39(-5)/mV` | 16 |

Different gains put a different voltage on each code. They also come in
contiguous blocks of record numbers, which suggests a recorder or calibration
batch. To keep one tick lattice, the recipe uses only the 48 records at
`35(-5)/mV`. It takes every 2nd of them in `RECORDS` order (positions 0, 2,
..., 46), which gives 24 records and about 252 MB. That is well above the
roughly 100 MB that downstream selection samples per family, and stays well
under the 1 GB cap. Each record is pinned in `scripts/sharee_pins.py` by
frame count, `.hea` and `.dat` size and SHA-256 (these match the release
`SHA256SUMS.txt`, which is pinned as well), and the header checksums of all
three leads. `scripts/sharee_discover.py` re-derives the selection from the
headers. It is an author-time tool and is not run by download, build or
verify.

## Conversion

Format 80 stores one offset-binary byte per sample, interleaved as
`III V3 V5` frames. For each record, the recipe:

1. requires `.dat` size == 3 x frames, and that the size and SHA-256 match the
   pins;
2. checks the 16-bit WFDB checksum of **all three** leads against the header,
   and checks that the first frame equals the header initial values
   `(0, 10, 20)`;
3. keeps bytes 0, 3, 6, ... (lead III) and writes `byte XOR 0x80`, which
   equals `byte - 128`, as int8. This is the WFDB digital value.

Physical voltage = `(value + 5) / 35` mV. The baseline is **-5**, so 0 mV is
code -5, and one code is about 28.6 uV. Gain and baseline are stored as index
metadata. Nothing is rescaled, filtered, resampled, clipped or cut.

V3 and V5 are not emitted. They are precordial leads from the same recorder
with the same calibration and statistics, so they would be symmetric sibling
series. Lead III is the single representative.

## Missing values and artefacts

- `-128` is the WFDB invalid-sample value for format 80. It stays in place
  and is counted per record (`invalid_count` in the index and in
  `ingest_stats.json`). It is never clamped or remapped. In the realized
  build, every one of the 24 records ends with a trailing run of at least
  256 invalid values (2 s, the recorder's end-of-recording fill; 1,097 in
  01911). A few records also have short mid-record bursts (for example 6
  and 8 values in 02031), and 02274 and 02285 have about 9,000 each. In
  total there are 24,793 invalid values (0.0099% of 251,692,032). The
  trailing run is left in place: it is part of the stored record.
- The saturation codes `+127` and `-127` are kept and counted.
- This is ambulatory material. Besides normal beats, it contains motion and
  electrode artefacts from daily activity, baseline wander, posture changes,
  and occasional saturated or invalid stretches. All of it is kept as
  recorded.
- Content sanity limits are fatal and are never used to cut data: at most 5%
  `-128`, at least 32 distinct codes, no code above 50% of values, and at most
  20% flat 1 s windows.

## Scripts

- `download.sh`: curl with resume (`-C -`, `--speed-limit/--speed-time`, no
  `--max-time` for the `.dat` files). Each file is promoted only on an exact
  size and SHA-256 match. It then fetches the landing page and requires the
  license text, and runs `scripts/sharee_download_check.py`, which re-hashes
  every file, checks the pins against `SHA256SUMS.txt` and the `RECORDS`
  order, and validates every header.
- `build.sh`: `scripts/sharee_build.py`. Self-tests the decoder on synthetic
  records, then writes `samples/<id>/<series>/<record>.bin`, `samples.jsonl`
  and `filtered/<id>/ingest_stats.json`.
- `verify.sh`: `scripts/sharee_verify.py`. A separate implementation (regex
  header tokenizer, `array('b')` decode, set/count statistics) with its own
  self-test. It re-derives and compares every byte, index field, stat and
  manifest total, and checks for stray files and duplicate payloads.

All scripts honour `DATA_DIR` (default `.data`) and log to
`$DATA_DIR/logs/physionet_shareedb_holter_ecg_fmt80_i8/`.

## Safety

The data is de-identified clinical material. The recipe never downloads
`info.txt` (per-patient demographics and outcomes) or the `.qrs` annotations.
Header start times are not copied into the outputs.

## Novelty

The nearest local neighbours are:

- `mitbih_arrhythmia_u8`: 360 Hz MIT-BIH data, locally requantized from
  12 bits to 8.
- `physionet_mimic3wdb_abp_i8`: format-80 ICU arterial pressure, a different
  quantity.

SHAREE is a genuine 8-bit acquisition at 128 Hz and 35 codes/mV, recorded
ambulatory over 24 h. No recipe, registry entry, ledger row or downstream
family draws on shareedb; the scout's novelty check is recorded in the
candidate card. The novelty kind is a new source within a known modality
(surface ECG). Strict v2 decides whether its bytes differ enough from the
two neighbours above.
