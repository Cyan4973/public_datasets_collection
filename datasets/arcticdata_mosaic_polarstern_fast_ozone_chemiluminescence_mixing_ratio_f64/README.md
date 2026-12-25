# MOSAiC RV Polarstern 10 Hz fast-response ozone (o3, float64)

Hour-long 10 Hz records of the dry-air ozone mole fraction `o3` (ppb) from
the NOAA PSL / CIRES custom fast nitric-oxide/ozone chemiluminescence
analyzer (B. Blomquist) on the bow-tower inlet of RV Polarstern during the
MOSAiC drift, Oct 2019 to Sep 2020. One sample = one hourly merged file's o3
series, stored float64 values, little-endian.

- Source: NSF Arctic Data Center, doi:10.18739/A2NC5SD71,
  `https://arcticdata.io/data/10.18739/A2NC5SD71/merged_10Hz_turb_ship/`
  (7,168 hourly netCDF classic files, product_version 2.0, modified 2022-09-13).
- License: CC0-1.0 (EML intellectualRights; EML pinned by size and SHA-256
  and the dedication sentence is re-checked by `download.sh`).

## What is fetched

Only two HTTP range GETs per pinned hour: the 8 KiB netCDF classic header and
the contiguous 288,000-byte big-endian float64 `o3` block (36,000 values).
479 hours x 296,192 bytes = 141,875,968 bytes, plus the 35 KB EML. Whole files
(~4.3 MB each) are never downloaded.

## Selection (`discover.sh`, not part of download)

About 40% of hours are entirely `-99999` (instrument off). The discovery
script listed the directory, probed 2,204 evenly spaced candidates (union of
evenly spaced sets of size 1000 and 1400) with a header GET plus a multi-range
GET of 10 windows x 64 o3 values, kept the 890 with >= 560/640 probed values
valid, and took 480 of them evenly spaced in time; the one hour that failed the
90% valid rule at build (2020_09_30_16) was then dropped, and the 479 remaining
hours are pinned with their o3-block SHA-256 in `hours.tsv`
(Nov-Feb and Aug-Sep are dense; Oct 2019 and Jun 2020 are sparse because
the analyzer was mostly off then). Hour-00 files have an 8-byte shorter header
(publisher datestr quirk `DD-Mon-YYYY.0 UTC`), so the o3 offset is parsed per
file and pinned (3,749,392 vs 3,749,400).

## Conversion

`struct.unpack('>36000d')`, drop exactly `-99999.0` and NaN (the inlet-lag
time shift leaves >= 64 fill values at the start of almost every hour, plus
a few isolated gaps), keep stored order, skip hours with < 90% valid values,
write `<d` little-endian. Exhaust-titration dips are real and kept.

Values sit on an exact affine count lattice `offset + k * step` per hour, with
a per-calibration step (0.0041-0.0066 ppb on the probe hours). None of the
probed values are float32-exact, so float64 is the native width.

## Excluded

co2/ch4 (Picarro, decimal-rounded, float32-representable), dms (mostly fill),
sonic winds and Tson (overlap with the accepted
`arcticdata_mosaic_asfs_metek_sonic_vertical_wind_f64` family), and the
time/calendar helper columns.

## Scripts

- `download.sh`: EML + per-hour header/o3 ranges; each header must match
  the pinned file size, header length and o3 offset and the o3 layout and
  attributes (`scripts/o3_header.py`, `scripts/ncclassic.py`, self-tested on
  a synthetic CDF-1 file). Writes `download_manifest.tsv` with o3 SHA-256s.
- `build.sh`: `scripts/o3_tool.py build`, writes samples, `samples.jsonl` and
  `filtered/<id>/build_stats.json`.
- `verify.sh`: `scripts/verify_o3.py`, an independent array-based re-decode
  with byte comparison, index statistics, degeneracy, plausibility, width and
  manifest-total checks.
