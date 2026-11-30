# Sentinel-3 SRAL SAR-mode 20 Hz Ku-band echo waveforms (uint16)

This recipe collects the native `waveform_20_ku` array of 24 complete
Sentinel-3A/3B SRAL half-orbit passes. SRAL is the Ku/C-band radar altimeter
on Sentinel-3. Each 20 Hz record is one Ku-band SAR (delay-Doppler)
multilooked echo, power I²+Q² in **256 range bins**. The EUMETSAT ground
processor scales each echo to fit two bytes, with its maximum at 65534:

    true_power = waveform_20_ku * scale_waveform_20_ku    (per record)
    65535      = _FillValue

The values are emitted exactly as stored. The per-record scale is not applied
and is not emitted. Its per-pass min/max goes into the index as documentation.

## Scope

- Product: SR_2_WAT (Level-2 marine), NT timeliness, processing baseline
  **G62** (`processing_baseline = SM__WAT.006.02.00`), enhanced-measurement
  NetCDF4 file.
- One natural record is one SR_2_WAT product: a half-orbit pass of about
  45-48 minutes. Realized passes have 33,061-55,201 20 Hz records, not the
  ~56k a gap-free pass would give. `time_20_ku` is strictly increasing but
  has 1-14 gaps per pass, the longest about 3-13 minutes. A sampled check of
  6 passes found 181-1,107 s missing per pass. The product omits these
  stretches; most likely they are non-marine segments. The recipe does not
  fill or mark them: the records the product holds are emitted in order. One
  pass is one sample, a `[records][256]` uint16 array of 16.9-28.3 MB.
  Passes are not split by surface type or otherwise.
- 24 passes: the 15th of 2026-01, 2026-03 … 2026-09 (2026-02-15 has no items
  in the catalogue). There are three passes per date, 12 from S3A and 12 from
  S3B. Ascending and descending passes are mixed and spread over the day.
  Realized output: 24 samples, 1,017,298 records, 260,428,288 values,
  **520,856,576 bytes**. There are zero fill values, and in every record the
  maximum is exactly 65534.
- Selection is at the STAC level (`discover.sh`, `scripts/select_passes.py`):
  `s3:sar_mode == 100`, `s3:open_ocean >= 90`, NT, baseline G62. Within a
  date and platform the choice is evenly spaced in start time. Open-ocean
  echoes dominate. Coastal, sea-ice and land crossings inside a pass stay in,
  with the same encoding. The index records per-pass `surf_class_20_ku` and
  `instr_op_mode_20_ku` counts.
- Not included: `waveform_20_c` (C band, 128 bins), `waveform_20_plrm_ku`
  (pseudo-LRM, 128 bins), other baselines, and LRM-mode data. These would be
  different regimes.

### Note on bin count

The candidate card expected 128 bins. Metadata probes of baseline-G62 files
(both S3A and S3B) show `waveform_20_ku` as `[time_20_ku][256]`. All 256 bins
carry signal: in a probe chunk the mean echo has its noise floor in bins
0-60, the leading edge around bins 80-95, and the trailing edge out to bin
255. The C and PLRM waveforms in the same file have 128 bins. The recipe
asserts 256 bins and uint16 for every file. Older baselines (005 in 2024,
G61 in 2025) were not mixed in.

## Source and decode

- STAC: `https://planetarycomputer.microsoft.com/api/stac/v1/collections/sentinel-3-sral-wat-l2-netcdf`,
  asset `enhanced-measurement`.
- Blob: `https://sentinel3euwest.blob.core.windows.net/sentinel-3/SRAL/SR_2_WAT___/<yyyy>/<mm>/<dd>/<product>.SEN3/S3x_SR_2_WAT_ENH__NT_<cycle>_<pass>_<start>_<stop>_G62.nc`.
  A fresh anonymous SAS comes from
  `https://planetarycomputer.microsoft.com/api/sas/v1/token/sentinel3euwest/sentinel-3`.
- Pins: exact size and MD5 per file. The STAC `file:checksum` is the same as
  the Azure `Content-MD5`, and discover.sh checks this with HEAD requests.
  Total download is 1,013,161,372 bytes.
- `download.sh` validates every file with `scripts/s3wf.py validate`:
  - `product_name` equals the `.SEN3` directory
  - `processing_baseline` starts with `SM__WAT.006.`
  - `waveform_20_ku` is little-endian unsigned 16-bit `[N][256]`, with
    filters shuffle+deflate, `_FillValue` 65535, the exact `long_name`,
    identity scale/offset, and no `_Unsigned`
  - `time_20_ku`, `scale_waveform_20_ku`, `instr_op_mode_20_ku` and
    `surf_class_20_ku` all have length N
- Decode is pure standard-library Python:
  - `scripts/h5lite.py` is copied unchanged from an accepted recipe and walks
    the HDF5 metadata.
  - `scripts/s3wf.py` inflates each of the 9 chunks, reverses the HDF5
    shuffle, and places the rows into a C-order array, cropping the padded
    edge chunks (`[~N/3][86]` chunks over 256 bins).
  - `build.sh` runs a synthetic self-test first. It covers shuffle, deflate,
    filter mask, edge chunks on both axes, and missing-chunk detection.

## Missing values and checks

- Fill value 65535 is kept in place and counted per sample (`fill_count`,
  `all_fill_records`).
- build and verify both fail a pass in any of these cases:
  - the fill fraction is above 0.5
  - it has fewer than 1,000 distinct values
  - fewer than 90% of fill-free records peak at exactly 65534 (the
    documented per-waveform scaling)
- verify also requires every record to be SAR mode.
- `verify.sh` (`scripts/verify_wf.py`) re-decodes every file on a second
  path:
  - the creation-order link index instead of the name index
  - streaming inflate
  - element-indexed placement into an `array('H')`

  It then byte-compares each sample. It also recomputes fill, min/max,
  distinct counts and per-record statistics against the index, and checks
  the platform balance (12/12) and the manifest totals.

## Novelty

No Sentinel-3 product is in the local corpus, the registry or the ledger. The
nearest family is `ncei_jason3_sgdr_ku_power_waveform_i32`: a different
mission, Poseidon-3B LRM Brown echoes, 104 gates, int32. This recipe has SAR
delay-Doppler echoes, which are peakier, with 256 bins and per-waveform
normalisation to 0-65534 in uint16. Breadth on the bytes still needs
measuring with zlsim after the build.

## License

Copernicus Sentinel data are free, full and open under Regulation (EU)
No 377/2014 and Delegated Regulation (EU) No 1159/2013. The legal notice
grants reproduction, distribution, communication to the public, and
adaptation. Attribution: "Contains modified Copernicus Sentinel data 2026".

## Scripts

- `discover.sh`: metadata-only STAC selection and HEAD checks that produced
  the pins (no payload).
- `download.sh`: resumable curl (`-C -`, speed-limit stall detection, no
  `--max-time`), SAS refresh on retry, size/MD5/structure validation.
- `build.sh`: self-test, then decode to `samples/<id>/s3_sral_sar_ku_waveform_20hz_u16/<item_id>.bin`
  and `index/<id>/samples.jsonl`.
- `verify.sh`: independent re-decode and checks.
