# IDEAM Santa Elena 2.0-degree PPI sweeps: RHOHV and CCORH (int16)

Stored int16 codes of two per-gate signal-processor moments from IDEAM's
Santa Elena (9100SAN) EEC C-band dual-polarization Doppler weather radar
(6.19 N, 75.53 W, 2,813 m, on the ridge east of Medellin, Colombia), taken from
the EEC EDGE CfRadial netCDF files in the AWS Open Data bucket
`s3-radaresideam` (CC BY 4.0):

| series | source variable | meaning | scale | fill |
|---|---|---|---|---|
| `santa_elena_ppi2deg_rhohv_i16` | `RHOHV` | co-polar cross-correlation coefficient abs(rho_hv) | 1e-4 | -32768 (not seen) |
| `santa_elena_ppi2deg_ccorh_i16` | `CCORH` | horizontal clutter-filter correction (power removed by the Doppler clutter filter) | 0.01 dB | -32768 (3-9% of gates) |

One sample per sweep and series: the full `[time, range]` = 1351 rays x 960
gates (125 m, 62.5 m .. 119.9 km) array of one 2.0-degree PPI, 2,593,920 bytes,
values exactly as stored (big-endian to little-endian only, fill kept).

## Scope and selection

- File class: the 49,358,028-byte long-range sweep files (2.0 and 4.0 degrees
  alternate) of the scan strategy that ran from 2023-12 to 2025-09 with
  prt 1/900 s, 0.8 us pulses, 40 samples per ray, simultaneous H/V. Earlier
  2023 files use other classes or 0.4 us pulses; from 2025-10 the file sizes
  and geometry change. All of these are excluded by header pins, not by name.
- One 2.0-degree sweep per week, 2023-12-01 .. 2025-09-30, target hour cycling
  00/06/12/18 UTC, falling back to later hours and up to 3 later days
  (`scripts/discover.py`, run via `discover.sh`; results in `sources.tsv`,
  `discover_log.tsv`, `discover_misses.txt`).
- Only RHOHV and CCORH are kept. CCORV, DBZV, UV and the other V-channel twins
  are deliberately not emitted (symmetric siblings), nor are the other moments.

## Download

`download.sh` range-GETs three byte ranges per pinned object (by S3 version id,
with `If-Match` on the pinned ETag): the 73,548-byte prefix holding the netCDF
header and metadata variables, then the RHOHV and CCORH blocks at the offsets
read from that file's own header (recorded in `sources.tsv` and re-checked).
Each response must be HTTP 206 with the exact `Content-Range` and length;
`scripts/sweep_tool.py check-sweep` then validates the header/configuration
pins and every code range. About 5.26 MB is fetched per 49.4 MB file.

## Build and verify

- `build.sh` -> `scripts/build_samples.py`: re-checks each prefix, converts the
  blocks to little-endian int16 and writes the samples, `samples.jsonl` and
  `filtered/<id>/build_stats.json` (per-sweep stats, CCORH fill shares,
  excluded sweeps).
- Exclusion (both series together, same rule in build and verify): CCORH fill
  >= 80%, RHOHV fill > 1%, RHOHV < 32 distinct codes, < 0.2% of gates with
  CCORH >= 10 dB (no clutter echo at all: no-echo / transmitter-off sweep), or
  duplicate bytes.
- `verify.sh` -> `scripts/verify_samples.py`: independent header walker and
  struct decoding, re-derives every sample byte for byte, re-applies the
  exclusion rule and checks the index and manifest counts and sizes.
- `scripts/selftest_cdf.py` checks the parser and the pins against synthetic
  CDF-1 files built by an independent writer, including rejection cases. It
  runs before every download, build and verify.

## Notes

- RHOHV codes sit on a nonlinear lattice of roughly 65-210 levels per sweep.
  This is the processor's native correlation code re-expressed on the 1e-4
  grid. Noise-only gates dominate: codes 3169/3353/3532 (about 0.32-0.35) are
  the most frequent.
- CCORH codes are multiples of about 35.28 (0.3528 dB steps).
- A probe Strict v2 gate on 8 sweeps (2023-12 .. 2025-09) rated both series
  novel (STRONG). Nearest families were at fdist 0.38 for both series. CCORH
  showed a production gap of -24%. No sibling clone was flagged.
- License: CC BY 4.0 per the AWS Open Data Registry entry
  `datasets/ideam-radares.yaml`. Attribute IDEAM.
