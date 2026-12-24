# NOAA RTMA 2.5 km CONUS surface visibility analysis GRIB-code uint16 development

## Outcome

Accepted `noaa_rtma2p5_conus_surface_visibility_anl_codes_u16`.

The recipe collects 72 complete NOAA/NCEP Real-Time Mesoscale Analysis (RTMA,
GSI 2DVar) surface horizontal visibility analysis fields on the 2.5 km NDFD
Lambert-conformal CONUS grid (2345 x 1597 points). The fields are for 12 UTC on
the 1st and 15th of every month from 2024-01-01 to 2026-12-15. Each field is
one GRIB2 message. Its stored simple-packing integer codes are emitted unchanged
as little-endian uint16.

This is the first gridded visibility analysis in the corpus. Visibility
already exists as station time series: `cloudnet_lindenberg_fd12p_visibility_mor_u16`
(forward-scatter MOR) and `knmi_uurgeg_hourly_visibility_vv_code_u8` (WMO VV
code). NOAA GRIB-code grids already exist for other quantities:
`noaa_hrrr_conus_sfc_cape_grib_codes_u16` and
`noaa_nam_conusnest_refc_composite_reflectivity_codes_u16`. Neither of those is
among the 10 nearest Strict v2 neighbours of this family.

The recipe went through one repair cycle, which pinned the sha256 of all 72
messages, corrected the distinct-code claim, and documented the 200 m ocean
lattice.

## Source and rights

- Source: NOAA NODD bucket `s3://noaa-rtma-pds`, objects
  `rtma2p5.<yyyymmdd>/rtma2p5.t12z.2dvaranl_ndfd.grb2_wexp`, with their
  wgrib2-style `.idx` sidecars. Anonymous HTTPS, not requester-pays.
- Fetch: for each date, the `.idx` is re-fetched and VIS is located by name.
  The message's byte range must reproduce the pinned offset, length and message
  number. The download then range-GETs exactly that message (6,553,877 bytes).
- Pins: `scripts/plan.tsv` holds the date, offset, length, message number and
  the sha256 of all 72 messages. download.sh, build and verify all reject an
  unpinned (`-`) or mismatched sha256.
- License: the AWS Open Data Registry `noaa-rtma.yaml` License field says
  "NOAA data disseminated through NODD are open to the public and can be used as
  desired ... NOAA requests attribution". The entry's Resources list
  `arn:aws:s3:::noaa-rtma-pds`, the exact bucket used. The recipe cites
  `LicenseRef-NOAA-NODD-Open-Data` with attribution.
- No personal data. Operational objective-analysis output only.

## Shape and conversion

- Natural record: one GRIB2 message, holding one VIS:surface:anl field of one
  hourly analysis file.
- Asserted layout (download, build and verify):
  - edition 2, discipline 0, centre 7, reference time `<date>12:00:00`
  - grid template 3.30, 2345 x 1597, scan mode 0x40
  - product template 4.0, parameter 0/19/0 on surface type 1, forecast time 0
  - data template 5.0 with R = 1.0, E = 0, D = 0, 14 bits per value
  - bitmap indicator 255
  - section 7 of exactly 5 + 6,553,689 bytes, with zero pad bits
  - every code <= 15999
- Conversion: the MSB-first 14-bit stream is unpacked exactly into 3,744,965
  codes. They are written in GRIB scan order (rows south to north, columns west
  to east) as little-endian uint16. Nothing is rescaled.
- Physical value: visibility = 1 + X metres. X = 15999 is the 16 km reporting
  cap, kept as a physical value.
- Excluded: other RTMA fields, other hours, the first-guess (`2dvarges`) and
  error (`2dvarerr`) files, and URMA.
- Native sub-regime: over ocean and the Mexico parts of the grid, non-cap codes
  sit on a 200 m lattice (X = 200k - 1). These codes are 3.9-15.4% of points
  per field. The manifest and README document this.

## Accepted output

- Primary series: `vis_surface_anl_codes_u16` (uint16, little-endian,
  native_numeric)
- Samples: 72, all requested dates, 0 substitutions
- Values: 269,637,480 (3,744,965 per sample)
- Bytes: 539,274,960 (7,489,930 per sample)
- Download: 72 x 6,553,877 = 471,879,144 bytes of GRIB, plus the `.idx`
  sidecars (471,973,454 bytes on disk)
- Code range: min 0 and max 15999 in every field
- Distinct codes: 15,994-16,000 per field (67 of 72 use all 16,000)
- Cap share (X = 15999, always the top code), min / median / max:
  0.2506 / 0.3616 / 0.4524
- Share below 1 km, min / median / max: 0.50% / 3.13% / 7.12%
- Strict v2: verdict **OK**
  - best_bf 3.5005 (`zl.delta_int`)
  - production gap -0.61%
  - nearest family `mpc_modis_mod17a2hgf_gpp_8day_i16`: fdist 0.3786,
    d_bf 0.048, c_top3 0.35, not a clone
  - no redundant, sibling-clone, fill or interleave flags

## Judge checks

- **Gate:** `gate.py` PASS with no warnings (widths [16], median 3,744,965
  values).
- **verify.sh:** I re-ran it myself. Exit 0 in 88 s, all 72 samples byte-equal
  to the independent decoder (its own section walker plus a streaming
  bit-accumulator unpacker). It also checks that every plan sha256 is pinned
  and matches the cached message, and that the index and manifest totals match.
- **Local-only build:** build.sh and verify.sh contain no network calls, and
  the Python scripts import no network modules. The latest download log shows
  72 cache hits, each matching its pinned sha256. A grep finds no credentials.
- **Bytes:** I read 5 samples (20240101, 20240715, 20250115, 20251201, 20261215)
  with `array('H')`.
  - Values fall in 0..15999, with the cap plus a soft shoulder
    (15998, 15997, ...).
  - The median |difference| between neighbouring points is 0-2 codes, against
    395-2023 for random pairs, which confirms real 2-D fields in the declared
    orientation.
  - zlib ratio is 2.15-2.61.
  - 200 m-lattice share is 3.9% and 15.4% on the extreme dates, matching the
    documentation.
- **Duplicates:** all 72 sample sha256 values are unique. 20240115 and 20261215
  both show cap share 0.3402, but only at 4 decimals (0.340179 vs 0.340228).
  Only 0.57% of their points carry the same non-cap value, and consecutive
  dates share at most 3.3%.
- **Rights:** I fetched `noaa-rtma.yaml` myself. The NODD open-use License
  covers `arn:aws:s3:::noaa-rtma-pds`, with no RequesterPays.
- **Novelty:** the `--type`, `--instrument` and `--archive` runs give 0
  matches. The `--terms` run finds no RTMA or URMA recipe, registry row or
  downstream family. `novelty.py --url` crashes on a tool-side IPv6 URL-parsing
  bug, so I checked the bucket with a grep of `datasets/*/manifest.toml`
  instead: no recipe uses it.
- **Strict v2:** I reviewed the driver's `zlsim_gate` JSON. OK, with empty
  redundant, sibling, fill and interleave lists. HRRR CAPE and NAM REFC are not
  among the 10 nearest families.
