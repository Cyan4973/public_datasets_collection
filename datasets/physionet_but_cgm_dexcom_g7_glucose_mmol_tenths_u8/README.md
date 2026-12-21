# BUT CGM: Dexcom G7 interstitial glucose, integer tenths of mmol/L (uint8)

Source: PhysioNet, *BUT CGM: Brno University of Technology Continuous Glycaemia,
ECG, Activity and Food Intake Database*, version 1.0.0
(<https://physionet.org/content/but-cgm/1.0.0/>). Open access, CC BY 4.0
(`LICENSE.txt` at the version root is the full CC BY 4.0 legal code; download.sh
pins its sha256).

## What is collected

Sixty healthy, mostly physically active adults wore a Dexcom G7 CGM on the
non-dominant upper arm for about ten consecutive free-living days. Upstream
README: "Every 5th minute, the interstitial glucose value was recorded using a
Dexcom G7 CGM sensor." Each measurement folder `<subject:3><period:3>` contains
`<id>_CGM.csv`:

```
Timestamp;Glycemia
2139-03-02 12:22:17;3.7
2139-03-02 12:27:17;3.8
```

- **One sample = one participant measurement period** (one `_CGM.csv`). The
  root listing has 65 folders. Two of them (150001, 158001) have no CGM file,
  and upstream `data_completness.csv` marks them CGM=0. That leaves **63
  samples**, including the repeat periods 154001-154004 and 155001-155003.
- **Value**: `code = int(integer part)*10 + int(tenths)`, computed exactly on the
  one-decimal mmol/L text and stored as uint8. `mmol/L = code / 10`. The G7
  reporting range of 2.2-22.2 mmol/L maps to 22-222. Release 1.0.0 spans
  22-170.
- **Representation**: `derived_operational_numeric`. This is a lossless
  decimal fixed-point x10 of the device-reported 0.1 mmol/L lattice, not raw
  sensor current/ADC. Dexcom's mmol/L is probably converted internally from
  mg/dL, and the recipe keeps exactly what the release publishes.
- **Order and gaps**: rows are stable-sorted by timestamp (the release is
  already strictly increasing, with no duplicates). There is no interpolation
  or gap filling. 1,568 inter-reading intervals over 330 s (warm-up, sensor
  change, signal loss) simply shorten the stream; 77 intervals are under 270 s.
  Timestamps are shifted upstream into 2100-2199 for de-identification. They
  are used for ordering and validation only and are not emitted (the index
  records the first/last shifted timestamp and gap count per sample).

Realized scope: 63 samples, 176,539 uint8 values (176,539 bytes). Median 2,866
readings per sample, minimum 1,239 (151001), maximum 3,815 (149001).

## Missing-value policy

Nothing is dropped or imputed. The parser counts non-numeric glucose tokens
(`Low`, `High`, blank), values without exactly one decimal, codes outside
22..222, wrong field counts and duplicate timestamps, and treats any of them
as fatal. Release 1.0.0 has none (checked on all 63 files during authoring).
Only 31 readings sit at the 2.2 mmol/L floor. Two files differ only in
encoding details: 156001 has no BOM and uses LF line endings; both are
accepted.

## Files and scripts

- `sources.tsv`: the 63 CGM files with byte size, SHA-256 (identical to the
  upstream `SHA256SUMS.txt`) and data-row count, resolved on 2026-12-20 from
  `SHA256SUMS.txt` and checked against the root listing.
- `download.sh`: fetches `SHA256SUMS.txt`, `LICENSE.txt` and
  `data_completness.csv` (all pinned), the root HTML listing (a 65-folder
  check), and the 63 CSVs (each size- and sha-pinned, about 4.4 MB). It then
  runs `but_cgm.py check-download`, which checks that the listing,
  `SHA256SUMS.txt` and the completeness table agree on the folder and CGM-file
  sets, parses every CSV strictly, and matches the pinned row counts. The ECG,
  ACC and HR day files are never requested.
- `build.sh`: runs the parser self-test on synthetic inputs (Low/High/blank,
  two decimals, out-of-range, duplicate timestamps, bad header, comma decimal,
  BOM/CRLF and LF), then writes
  `samples/<id>/dexcom_g7_glucose_mmol_tenths_u8/but_cgm_<mid>_dexcom_g7_glucose_tenths_n<count>.bin`,
  `index/<id>/samples.jsonl` and `filtered/<id>/ingest_stats.json` (code
  histogram and per-file interval stats).
- `verify.sh`: re-derives every sample with an independent whole-file regex
  parser and compares bytes. It checks the index fields (min/max from the
  stored uint8, sha256), that the manifest's `sample_count`/`total_size_bytes`
  match the output, the pinned total, the floors, and the sample directory
  contents. It rejects samples with fewer than 10 distinct values, samples
  where one value reaches 80%, and duplicate samples.

## Novelty and gate

There is no continuous-glucose family in the local recipes, the registry or
the downstream corpus (`novelty.py --terms glucose glycemia glycaemia dexcom
but-cgm`: only this candidate's own ledger entry). A pre-build Strict v2 run on
identical bytes gave verdict OK. The nearest family is Safecast bGeigie CPM
u8 (fdist 0.267, d_bf 0.175, c_top3 0.187), then Safecast CPM in TR OOD (fdist
0.282) and BTS taxi-out minutes (fdist 0.292); none is a clone. The best
depth-3 ratio is about 1.95 (top op `zl.delta_int`).

## Caveats

- Thin in absolute terms (about 177 KB), but this is the whole population of
  the release, not a truncation.
- Glucose in healthy adults rarely leaves 3.5-9 mmol/L, so the series is a
  slowly varying bounded integer stream on a coarse lattice.
