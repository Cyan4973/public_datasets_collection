# PhysioNet SensSmartTech ECG lead II integer codes (ADS1298, 500 Hz) — int32

Limb lead II of every ECG recording in the
[SensSmartTech database 1.0.0](https://physionet.org/content/senssmarttech/1.0.0/)
(CC BY 4.0). There are 338 recordings of about 30 s each, from 32 healthy volunteers.
Each recording becomes one little-endian int32 sample of about 15,000 values.

## Source

- The data was recorded with a custom multisensor polycardiograph. Its ECG front end is a
  TI ADS1298 sampling at 500 Hz. The same device also records PCG, PPG and accelerometer
  signals, and this recipe does not use them.
- The release ships two copies of the data:
  - `CSV/` holds the original acquisitions ("CSV files contain original sensor
    acquisition times and recordings"). Each `<subject>_<HH-MM-SS>_ecg.csv` has CRLF
    lines with the header `t,lead_I,lead_II,v3,v4`. `t` is the acquisition time in ms.
    The four lead columns are decimal integers.
  - `WFDB/` is resampled to 1 kHz onto a common time axis and rescaled (gain 6990.5).
    **It is never used.**
- Files come from the anonymous PhysioNet open-data S3 mirror
  (`physionet-open.s3.amazonaws.com/senssmarttech/1.0.0/`). Its `SHA256SUMS.txt` is
  byte-identical to the one on physionet.org. Setting `SENSSMARTTECH_BASE_URL` switches
  the download to physionet.org.
- License: the release `LICENSE.txt` is the CC BY 4.0 legal code. Its hash is pinned and
  it is listed in `SHA256SUMS.txt`. The release README and the project page also state
  CC BY 4.0 with open access. Attribution is in `manifest.toml`.

## What the values are (read this)

- **Native DC-coupled ADC-scale output.** The DC offset is stored as recorded and is not
  subtracted. Across the release, lead II values run from −303,515 to +236,416 codes,
  and the level of each recording depends on the electrode contact (per-recording
  midpoints from about −299,000 to +231,000, median about −13,500). Within one
  recording the waveform spans 8,017 to 140,324 codes (median 21,931). 56.9% of all
  values (2,885,415 of 5,068,011) fall outside the int16 range, but 93 of the 338
  recordings sit entirely inside int16 because their offset is small. These figures come
  from the realized build (`ingest_stats.json`).
- **Publisher filtering.** The release README says the ECG was low-pass filtered at
  150 Hz and notch filtered at 50/100/150 Hz with zero-phase filters (scipy
  `butter` + `sosfiltfilt`) before export. The integers are therefore
  publisher-filtered values on the ADC code scale, not bit-exact ADS1298 register words.
  This recipe does no further filtering, scaling or resampling.
- **Gain is undocumented.** The publisher does not document the ADC-code-to-voltage gain
  of the CSV release, so no physical unit is claimed. The WFDB gain applies to the
  rescaled 1 kHz copy, not to these codes.
- **Resolution claim on the project page.** The page says sensors were "digitalized by
  16-bit A/D converters". The ECG codes clearly exceed 16 bits, which is consistent with
  the 24-bit ADS1298. download, build and verify enforce the signed 24-bit range
  [−8,388,608, 8,388,607] on every lead value.
- **Time axis.** `t` is printed at 0.1 ms resolution (sometimes 0.01 ms), so consecutive
  steps show up as 1.9 to 2.1 ms around the nominal 2.0 ms. The mean step is about
  1.9995 ms. `t` is the host time stamp. It is not emitted and the lead values are never
  re-timed, so it serves only as a quality check:
  - **Gaps.** A step from the latest good stamp of more than `rows_since × 2.0 + 0.5` ms
    counts as a gap. Gaps are recorded per sample in the index (`gap_count`) and in
    `ingest_stats.json`, and are never filled. In the full release, 7 recordings have 16
    gaps in total, each 10 to 34 ms (subjects 19, 20, 28 and 32).
  - **Corrupt stamps.** `CSV/6_11-05-07_ecg.csv` rows 13097 to 13100 carry four garbage
    stamps between 26206.3 and 26216.4: 24569.93, 22933.55, 21297.18 and 19660.8. These
    are evenly spaced and run backwards. The lead values on those rows are continuous
    with their neighbours, and the stamps resume on the 2 ms grid right after. So these
    are corrupt stamps, not dropped or reordered samples. The rows are kept.
  - **Limit.** A stamp that does not advance past the latest good stamp is counted
    (`backward_stamp_count` in the index, `total_backward_time_stamps` and
    `recordings_with_backward_time_stamps` in the stats). More than 16 such stamps in one
    file is fatal.

## Series

| series | role | content |
|---|---|---|
| `senssmarttech_ecg_lead_ii_counts_i32` | primary | `lead_II` column, int32 LE, one `.bin` per recording |

Lead I, V3 and V4 are parsed and range-checked, but they are not emitted. They come from
the same front end, at the same rate, on the same scale. One representative lead avoids
intra-recipe sibling clones.

## Scripts

- `download.sh` runs a selftest, then fetches and pins `SHA256SUMS.txt`, `LICENSE.txt`
  and `README.txt`, checking the license and README text. It then fetches the 338
  `CSV/*_ecg.csv` files in parallel curl passes, with resume by re-pass. Each file is
  checked against `scripts/ecg_files.tsv` (path, size, SHA-256), and that table must match
  `SHA256SUMS.txt`. Finally, every file goes through semantic validation: exact header,
  5 fields per row, integer lead values in the 24-bit range, finite `t` that increases
  apart from at most 16 corrupt non-advancing stamps per file, and at least 1,000 rows. Expected download is about 175.1 MB.
- `build.sh` parses each CSV with the `csv` module and writes
  `samples/<id>/senssmarttech_ecg_lead_ii_counts_i32/<subject>_<HH-MM-SS>.bin`, plus
  `index/<id>/samples.jsonl` and `filtered/<id>/ingest_stats.json`. Recordings are written
  in (subject, time) order.
  - A recording is excluded and listed if its lead II spans fewer than 1,000 codes, has
    fewer than 256 distinct values, or duplicates an earlier payload.
  - If more than 1% of recordings are excluded, the build fails.
- `verify.sh` re-parses every CSV independently, with manual byte splitting and `struct`
  packing. It compares the sample bytes, the per-sample index statistics, the exclusions,
  the aggregate SHA-256, the floors, and the manifest `sample_count`/`total_size_bytes`.
- `scripts/senssmarttech_ecg.py selftest` checks both parsers and the writer on synthetic
  CSVs (CRLF and LF, 24-bit extremes) and rejects malformed inputs.

## Scope

All 338 recordings and every row, with no subsetting, and none excluded: 5,068,011
int32 values, 20,272,044 bytes of primary output. Samples hold 14,260 to 15,018 values
(median 14,996). Aggregate output SHA-256
`0c843c669f0596611bffe97d42c11439401011865770e6eb75fc2a56d3e6f4a3`.
