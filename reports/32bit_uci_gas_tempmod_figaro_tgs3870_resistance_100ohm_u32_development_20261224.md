# UCI 487 Figaro TGS 3870-A04 heater-modulated gas-sensor resistance uint32 development

## Outcome

Accepted `uci_gas_tempmod_figaro_tgs3870_resistance_100ohm_u32` from UCI ML
Repository dataset 487, *Gas sensor array temperature modulation* (Burgués and
Marco, IBEC Barcelona; DOI 10.24432/C5S302).

This family is the first raw metal-oxide (MOX) chemoresistive gas-sensor
waveform in the corpus. The only related material is the accepted
`gas_sensor_array_drift_uci` (and downstream `gas_feat`). That is an engineered
per-exposure feature table from a different UCI dataset (224), with one row per
gas exposure and steady-state and transient features. This recipe instead keeps
the continuous resistance trace of each sensor as published.

## Source and rights

- Source: `https://archive.ics.uci.edu/static/public/487/gas+sensor+array+temperature+modulation.zip`
- Bytes: 183,298,753
- SHA-256: `cb5ce4a6af1a51b933d1979952d7845f0e9baac54e15a81a1e3599e8b85905d4`
- Layout: the outer zip holds one stored inner zip with 13 deflated day CSVs
  (46.36-46.63 MB each) and README.txt.
- License: CC BY 4.0. The dataset page says "This dataset is licensed under a
  Creative Commons Attribution 4.0 International (CC BY 4.0) license. This
  allows for the sharing and adaptation of the datasets for any purpose,
  provided that the appropriate credit is given" and links the legalcode.
  Neither the API `additional_info` nor the bundled READMEs carry a
  research-only or non-commercial clause.
- download.sh re-checks the UCI id, DOI, the R1-R7 = TGS 3870-A04 mapping, the
  license name and the absence of restriction wording on every run.

## Shape and conversion

- Each natural record is one measurement-day CSV: a 25.25 h experiment of 100
  random CO (0-20 ppm) x humidity (15-75 % r.h.) steps, with about 0.31 s rows
  (nominal 3.5 Hz).
- One sample is the full series of one TGS 3870-A04 unit (columns R1..R7) in
  that CSV, in file row order. 13 days x 7 units = 91 samples.
- Each cell must match `[0-9]+\.[0-9]{4}` (MOhm) and is stored as
  `int(a)*10000 + int(b)`: exact integer 100-ohm units, with no floating point.
  Samples are written as little-endian uint32.
- Excluded:
  - R8..R14, which are FIS SB-500-12 units, a different sensor model.
  - The time, CO set point, humidity, temperature, flow and heater-voltage
    columns.
- Any malformed, empty, negative or zero cell is fatal. None occurred.

## Accepted output

- Primary samples: 91
- Primary values: 26,902,120
- Primary bytes: 107,608,480
- Minimum sample: 295,391 values
- Median sample: 295,653 values
- Maximum sample: 295,881 values
- Value range: 297 to 2,287,794 (0.0297-228.78 MOhm)
- Share of values above 65,535 per sample: 32-72 %, median 65 %
- Distinct values per sample: 7,310-8,541
- Modal share: 0.22-0.60 %

## Judge checks

- `gate.py` passed with no warnings.
- I ran `verify.sh` myself (status=ok). It re-derives all 91 samples through a
  separate csv plus Decimal path and compares them element by element. It also
  checks sha256, counts, min/max from the stored uint32 and the manifest totals.
- build.sh and tempmod.py read only local files. No scripts contain
  credentials.
- Decoding the bytes with `struct`:
  - Each sample is a bimodal heater-pulse waveform: about 10^3 units during
    the 0.9 V pulse, recovering to 10^5-10^6.
  - The dominant autocorrelation lag is 72-75 samples, consistent with the
    alternating 20/25 s heater cycles.
  - Values sit on a non-uniform DAQ voltage-divider lattice.
  - All sha256s are unique. Replicate units on the same day correlate at
    0.87-0.99 in log space, but only 0.4 % of their values are exactly equal.
- The Time column in the sampled CSVs is monotonic over one 25.25 h session,
  with no backward steps.
- I read the license text in the downloaded page, the API JSON and both
  README.txt files.
- Novelty:
  - `novelty.py --url` crashes on a malformed reference URL, so I grepped
    `datasets/`, `staging/`, `attempts/dataset_status.tsv` and
    `pipeline/candidates.tsv` by hand for UCI 487 and the DOI. No other hit.
  - `--terms` finds only the drift feature table and the screened-out UCI 251.
  - `--type/--instrument/--archive` return 0/0/0.
- Strict v2 (driver): OK. Nearest family is
  `fiskeridir_ers_dca_haul_catch_round_weight_kg_u32` at fdist 0.307,
  best_bf 4.36, gap -1.38 %. No redundant, sibling, fill or interleave flags.
- Minor documentation notes, not blocking:
  - The manifest quotes the source's nominal 3.5 Hz; the observed row step is
    about 0.31 s (about 3.2 Hz).
  - The README range "295,000-315,000 values" is looser than the realized
    295,391-295,881, which the README also states exactly.
