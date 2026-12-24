# FoMo DPS310 MEMS barometer raw pressure codes (int32)

Raw pressure conversion codes from the Infineon DPS310 capacitive MEMS
barometer on the FoMo Clearpath Warthog UGV (Norlab, Université Laval). The
robot drove repeated trajectories in the Forêt Montmorency boreal research
forest (Québec) between Nov 2024 and Oct 2025, through snow, thaw, summer and
autumn conditions.

- Source: anonymous AWS Open Data bucket `s3://fomo-dataset`
  (https://registry.opendata.aws/fomo-norlab/).
- Licence: CC BY 4.0, from the bucket's own `LICENSE.txt`. The SHA-256 is
  pinned and re-checked by download, build and verify. The AWS registry yaml
  says the same. Cite Boxan et al., IJRR 2026, doi:10.1177/02783649261491481.
- One sample is one complete trajectory recording: the `raw_pressure` column
  of `data/<deployment>/<trajectory>/metadata/dps310.csv`, in published row
  order, as little-endian int32.
- Scope (realized build, 2026-12-23): all 48 trajectories that have the file,
  from 10 deployments; 0 excluded by the screen. 4,293,152 values =
  17,172,608 bytes from 565.6 MB of CSV (~11.9 h of driving). Samples hold
  16,919 to 263,860 values (median 65,488.5); values span -389,140 to
  -310,939; 484 to 4,952 distinct codes per sample; the most common code fills
  at most 1.2% of a sample; sample-hold repeat fraction 95.36-95.71%;
  largest single step 288 codes. The 12 trajectories of 2025-06-26 and
  2025-11-03 have no `dps310.csv` and are logged by `download.sh`.

## Source columns

`timestamp,c0,c1,c00,c01,c10,c11,c20,c21,c30,raw_pressure,raw_temperature,scale_pressure,scale_temperature,pressure,temperature`

| column | content | emitted |
|---|---|---|
| timestamp | µs, ~10 ms steps | no |
| c0..c30 | DPS310 factory calibration coefficients, the same in every file: (220,-293,78668,-2565,-47847,1250,-7393,67,-852) | no (checked on every row) |
| raw_pressure | 24-bit two's-complement PRS register code | **yes** |
| raw_temperature | 24-bit TMP register code | no |
| scale_pressure / scale_temperature | kP = kT = 1040384 (64x oversampling) | no (checked on every row) |
| pressure / temperature | compensated Pa / °C (floats) | no (pressure is cross-checked) |

Identical coefficients in all 48 files show this is one sensor unit with one
configuration, so the material is one regime. A file with a different
config would be excluded and logged, not mixed in.

## Semantic cross-check

The published `pressure` equals the DPS310 datasheet polynomial of the same
row's raw codes, bit for bit (|dev| ≤ 1e-6 Pa), on ~99% of rows:

```
Praw_sc = raw_pressure / kP ; Traw_sc = raw_temperature / kT
P = c00 + Praw_sc*(c10 + Praw_sc*(c20 + Praw_sc*c30)) + Traw_sc*c01 + Traw_sc*Praw_sc*(c11 + Praw_sc*c21)
```

The remaining ~1% match when the raw pressure or temperature code is taken
from an adjacent row. This is a logging race: the logger updated the float
before or after the raw column. In the full build the exact-match share is
99.21-99.55% per file and the worst deviation is 11.7 Pa. The
screen requires ≥ 95% exact rows and no row more than 25 Pa off. This proves
the emitted column really is the chip's raw pressure code, and that it is
not swapped with or offset from another column.

## Sample-hold repeats

The DPS310 produces a 64x-oversampled conversion at only ~4-5 Hz, while the
logger writes a row every ~10 ms. About 95% of consecutive rows therefore
repeat the previous code. Probe of 2024-11-21/magenta: 63,999 rows in 640.7 s,
2,954 hold runs, mean run 21.7 rows, 1,433 distinct codes, median non-zero
step 9 codes. These repeats are part of the published record and are kept as
published. De-duplicating them would be a local invention. The accepted
`physionet_ptt_ppg_hx711_finger_loadcell_counts_i32` (80 Hz ADC logged at
500 Hz) is the precedent.

## Not emitted

- `raw_temperature`: a different quantity (chip temperature code), even more
  run-dominated, and left out to keep one material.
- The compensated floats, the coefficients, the scale factors and the
  timestamps.
- `vn100_pressure.csv` in the same folder: a different instrument (the
  VectorNav VN-100 barometer, float hPa).

## Files

- `download.sh`: self-test, liveness check (1-byte range GET), then
  `LICENSE.txt` (SHA-256 and CC BY 4.0 sentence). After that it fetches the 48
  pinned CSVs with `curl -fL -C - --retry 10 --speed-limit 1024
  --speed-time 120` into `.part` files. Before rename, each file must match
  its pinned size and S3 ETag (MD5, or MD5 of 8 MiB part MD5s for the 26
  multipart objects). Its header and the first 2,000 rows' config and raw
  code must also check out.
- `build.sh`: self-test, then `scripts/dps310.py build`. This writes the
  samples, `index/<id>/samples.jsonl` and `filtered/<id>/ingest_stats.json`
  (per-file screen stats, exclusions, missing trajectories).
- `verify.sh`: self-test, then `scripts/dps310.py verify`. This step uses an
  independent byte-splitting parser with struct packing and re-derives
  exclusions. It byte-compares every sample, recomputes the index fields,
  and checks floors, the cap and the manifest totals.
- `scripts/dps310_pins.py`: the 48 pinned (key, size, ETag, LastModified)
  tuples, the 12 missing trajectories and the licence pin.
- `scripts/discover.sh`: the ListObjectsV2 walk (with continuation tokens)
  that produced the pins. It is documentation only and is not run by the
  recipe.
