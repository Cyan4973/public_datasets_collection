# NOAA HRRR v4 CONUS Analysis Cloud-Top Height (00 UTC, 1st/15th 2021-2026), GRIB2 Codes UInt32

This recipe collects 144 NOAA High-Resolution Rapid Refresh (HRRR v4) analysis fields
of cloud-top geopotential height (`HGT:cloud top:anl`, message 121 of 170 in the probed `wrfsfcf00`
files). All fields are on the 3 km Lambert-conformal CONUS grid of 1799 x 1059 points,
taken from the 00 UTC cycle at forecast hour 0 on the 1st and 15th of every month from
2021-01-01 to 2026-12-15. Each sample is one GRIB2 message, decoded from complex
packing with order-2 spatial differencing (data template 5.3) into the integer codes
NOAA stores. A sample holds only the cloudy points marked in the message's bitmap,
in stored order.

- Source: NOAA NODD bucket `s3://noaa-hrrr-bdp-pds`, anonymous HTTPS. Each message is
  fetched by HTTP range request, using the byte range parsed from the file's `.idx`
  sidecar (next line's offset minus the offset; offsets drift, so they are never
  hard-coded).
- License: NOAA NODD open data. The AWS registry entry says the data "are open to the
  public and can be used as desired". NOAA asks for attribution and forbids implying
  NOAA endorsement. Evidence:
  `https://raw.githubusercontent.com/awslabs/open-data-registry/main/datasets/noaa-hrrr-pds.yaml`
  (checked 2026-12-24).

## Quantity and codes

Physical value = (R + X * 2^E) / 10^D, with E = -3 and D = 0 in every message, so
height = R + X/8 m. R is the per-message float32 reference (the field minimum,
about 85 m) and is recorded per sample, as are npts, nbits and the extra-descriptor
octet count. Clear-sky points have no value: the section-6 bitmap (indicator 0) marks
the cloudy points, and section 7 packs only those. The recipe asserts that the bitmap
popcount equals the section-5 npts and the decoded count. The bitmap itself is not
emitted, because it is a mask, not a numeric quantity.

Probe fields (decoded at authoring, 2026-12-24):

| date (00 UTC) | message bytes | npts (cloudy) | R (m) | nbits | max code (H) | distinct | share > 65535 |
| --- | --- | --- | --- | --- | --- | --- | --- |
| 2021-01-01 | 1,488,113 | 724,477 (38.0%) | 84.92 | 19 | 107,899 (13.57 km) | 83,555 | 20.5% |
| 2026-12-15 | 1,548,198 | 725,740 (38.1%) | 86.14 | 19 | 119,087 (14.97 km) | 105,852 | 43.7% |

The scout's probes (2023-07-01 and 2022-01-15) decoded to maxima of 127,628 and 104,028
codes, with 24.6% and 46.5% above 65535. The distribution is bimodal: low stratus and
stratocumulus tops sit at codes of a few thousand, and cirrus and convective anvils at
about 70k-130k. The codes therefore use the upper 16 bits of uint32 heavily. No single
code covers more than 1.6% of a field (realized maximum 1.51%).

## Realized output (build of 2026-12-24)

- 144 samples, 60,289,719 values, 241,158,876 bytes (uint32 LE). Download was
  136,367,987 bytes (messages + idx).
- Per field: 175,477-824,772 cloudy points (9.2%-43.3% of the 1,905,141-point grid),
  34,916-105,852 distinct codes, max code 82,711-144,938 (R + max/8 = 10.4-18.2 km).
- Share of codes > 65535: 23.95% overall, 1.6%-56.0% per field (every field has max
  code > 65535).
- Every message: template 5.3, order 2, E = -3, D = 0, 3 extra-descriptor octets,
  group reference bits 18 (19 fields) or 19 (125 fields); R 38.5-179.4 m.
- `verify.sh` re-derives all 144 fields byte for byte; `gate.py` passes.
- Strict v2 (`zlsim.py gate`, 2026-12-24): verdict OK, no redundant series, no
  sibling clones. Nearest of 1,573 32-bit families: `cb_v_f32` (SNS HVCM pulse
  waveforms) at fdist 0.200 (threshold 0.15), with d_bf 0.45. Requested comparisons:
  Mapzen Terrarium 3DEP elevation i32 ranks 43rd (fdist 0.447), ArcticDEM f32 ~1.13-1.20,
  GeoNames DEM i32 1.08, the MRMS FLASH CREST u32 codes 1.76 (rank 1504), HMI Br i32 1.63.
  The family's own best ratio is 2.95 (top op `zl.delta_int`).

Decode sanity: no reference GRIB tool (wgrib2, eccodes) is available here. In its
place, the decoded 2021-01-01 field was scattered back onto the grid through the
bitmap. Of 692,840 east-west adjacent cloudy pairs, 89.7% differ by less than 300 m.
A coarse ASCII map shows the deep storm system over the southern Plains that night,
with tops of 13-15 km, and low cloud elsewhere. The build decoder and the independent
verify decoder agree byte for byte on both probes.

## Selection and homogeneity

- One field (`HGT:cloud top`), one model version (HRRR v4, operational since
  2020-12-02), one cycle (00 UTC analysis) and one code lattice (E = -3, D = 0,
  asserted in download, build and verify).
- All seasons are included, at a fixed calendar cadence (1st and 15th). The value
  count per sample varies with cloud fraction; message lengths range from 0.51 to
  1.72 MB.
- Siblings from the same file are deliberately excluded: cloud base, cloud ceiling,
  `PRES:cloud top`, `RETOP` and other HGT levels.
- A missing date is fatal and is never replaced with another hour. All 144 `.idx`
  files were present at pin time.
- The accepted HRRR families `noaa_hrrr_conus_sfc_cape_grib_codes_u16` (t21z) and
  `noaa_hrrr_conus_tcdc_entire_atmosphere_pct_u8` (t18z) fetch different fields from
  other cycles, so no source file is shared.

## Scripts

- `discover.sh` regenerates `scripts/plan.tsv` (date, offset, length, sha256) from the
  144 `.idx` files (about 1.3 MB). It documents how the plan was resolved and is not
  part of the download path. The sha256 is pinned for all 144 messages: 2 at
  authoring, and 142 from the first full download (2026-12-24), copied from
  `downloads/<id>/messages.tsv`, which every download rewrites.
- `download.sh` fetches about 136 MB. For each date it fetches the `.idx` and checks
  that it reproduces the pinned range. It then runs `curl -fL` to range-GET exactly the
  message, and checks its length, the `GRIB`/`7777` framing, the section-0 total
  length and the pinned sha256. Last, it fully decodes the message with
  the pinned layout (`hrrr_grib2.py check`).
- `build.sh` decodes each message to `samples/<id>/cloud_top_hgt_codes_u32/<yyyymmdd>.bin`,
  a little-endian uint32 array of the npts bitmap-set codes. It also writes
  `index/<id>/samples.jsonl` (with R, E, D, npts, popcount, nbits, extra octets,
  min/max, distinct codes and the share above 65535) and `filtered/<id>/field_stats.tsv`.
- `verify.sh` runs `scripts/verify_cloud_top.py`. It re-derives every field with an
  independent section walker, a byte-table bitmap popcount and a per-value streaming
  bit reader with two-pass integration, and requires byte equality with the built
  sample. It then checks the index, the manifest totals, the full 144-date scope and
  the domain (0 <= X < 2^nbits; plausible R and heights). It also rejects degenerate
  fields: fewer than 1000 values or distinct codes, a maximum of 65535 or less, a
  single code covering 80% or more, an aggregate share above 65535 under 5%, or
  duplicate samples.
- `scripts/hrrr_grib2.py` is adapted from the accepted HRRR CAPE recipe's decoder. It
  outputs uint32 with no uint16 guard, requires the bitmap, and pins the cloud-top
  layout. Its `selftest`, run at the start of download and build, round-trips
  synthetic fields with codes up to 2^20 through a test-only template-5.3 encoder. The
  test fields cover orders 1 and 2, 2-4 extra-descriptor octets, width-0 groups and
  length increments of 1-3. The selftest also checks the bitmap popcount and that
  indicators 255, 254 and 1 are rejected.
