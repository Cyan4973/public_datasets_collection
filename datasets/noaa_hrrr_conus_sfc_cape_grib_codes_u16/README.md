# NOAA HRRR CONUS Surface-Based CAPE Analyses (21 UTC, Summer 2024), GRIB2 Codes UInt16

Ninety-two complete NOAA High-Resolution Rapid Refresh (HRRR v4) analysis fields of
surface-based convective available potential energy (CAPE). Each field covers the 3 km
Lambert-conformal CONUS grid of 1799 x 1059 = 1,905,141 points. The recipe takes every
day from 2024-06-01 to 2024-08-31, from the 21 UTC cycle at forecast hour 0. Each sample
is one GRIB2 message, decoded from complex packing with order-2 spatial differencing
(data template 5.3) into the integer codes that NOAA stores.

- Source: NOAA NODD bucket `s3://noaa-hrrr-bdp-pds`, anonymous HTTPS. Each message is
  fetched by HTTP range request using the byte offsets from the file's `.idx` sidecar.
- License: NOAA NODD open data. The AWS registry entry says the data "are open to the
  public and can be used as desired". NOAA asks for attribution and forbids implying
  NOAA endorsement. Evidence:
  `https://raw.githubusercontent.com/awslabs/open-data-registry/main/datasets/noaa-hrrr-pds.yaml`.

## Quantity and codes

Physical value = (R + X * 2^E) / 10^D with R = 0, E = 0, D = -1, so CAPE = 10 X J/kg.
Code X = 0 means the field has no surface-based CAPE. Summer afternoon maxima reach
codes of about 600-700 (6,000-7,000 J/kg). The GRIB group-reference width is 10 bits,
and the codes are stored in uint16, the smallest standard container.

Probe fields (decoded at authoring, 2026-12-16):

| day | message bytes | groups | max code | distinct codes | zero fraction |
| --- | --- | --- | --- | --- | --- |
| 2024-06-01 | 772,065 | 93,029 | 616 | 614 | 38.4% |
| 2024-07-15 (Midwest derecho) | 1,221,230 | 120,907 | 700 | 690 | 13.2% |

The 2024-07-15 numbers match the scout's independent probe decoder exactly (max 700,
690 distinct codes, 13.2% zeros). A coarse ASCII rendering of that field shows the
expected pattern: high CAPE over the Midwest and the southern Plains and Gulf, near zero
over the West and the Pacific. The zero share is the largest single-code share. The
recipe keeps to summer afternoons so that it stays well below the 80% fill limit.

## Selection and homogeneity

The recipe uses one field (CAPE at the surface), one model version (HRRR v4, 2024), one
cycle (21 UTC analysis) and one season. The packing scale is also fixed: R/E/D are
0/0/-1 on every message, and download, build and verify all assert this. The
group-reference width `nbits` may legitimately differ between days, because the codes
stay on the same 10 J/kg lattice, so it is recorded per sample and not asserted.
Siblings from the same file, such as CIN, REFC, GUST and mixed-layer or most-unstable
CAPE, are deliberately excluded. A missing day would be fatal and is never replaced with
another hour. All 92 `.idx` files were present at pin time, with CAPE always at message
105 of 170, followed by `CIN:surface:anl`.

## Scripts

- `discover.sh` regenerates `scripts/plan.tsv`, with the date, offset, length and
  sha256 for each day, from the 92 `.idx` files. It documents how the plan was resolved
  and is not part of the download path.
- `download.sh` fetches about 94 MB in total. For each day it fetches the `.idx` and
  checks it against the pinned offset and length. It then range-GETs exactly the
  message and checks its length, the `GRIB`/`7777` framing and its sha256 where one is
  pinned, then fully decodes it with the pinned layout. It records the realized sha256
  values in `downloads/<id>/messages.tsv`. All 92 message sha256 values are pinned in
  `plan.tsv`: two (2024-06-01, 2024-07-15) from authoring probes, which the first full
  download reproduced, and the other 90 from that first download (2026-12-16). A changed
  message is therefore fatal in download and build.
- `build.sh` decodes each message to `samples/<id>/cape_sfc_codes_u16/<yyyymmdd>.bin`,
  a row-major 1059 x 1799 little-endian uint16 array in GRIB scan order (rows south to
  north, columns west to east). It writes `index/<id>/samples.jsonl`, with GRIB
  parameters and per-field statistics, and `filtered/<id>/field_stats.tsv`.
- `verify.sh` runs `scripts/verify_cape.py`. It re-derives every field with an
  independent section walker and a per-value streaming bit reader, uses two-pass
  integration, and requires byte equality with the built sample. It also checks the
  index, the manifest totals, the full 92-day scope and non-degeneracy: at least 100
  distinct codes, a maximum of at least 256, no single code covering 80% or more, and
  no duplicate samples.
- `scripts/hrrr_grib2.py selftest` runs at the start of download and build. It
  round-trips synthetic fields through a test-only template-5.3 encoder, covering
  order 1 and order 2, 1-4 extra-descriptor octets, width-0 groups, length increments
  of 1-3 and negative hmin. The verifier runs its own synthetic round trips. The two
  decoders agree byte for byte on both real probe messages.
