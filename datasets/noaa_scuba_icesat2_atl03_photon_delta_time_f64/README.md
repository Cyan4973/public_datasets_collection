# NOAA/NGA SCuBA ICESat-2 ATL03 photon delta_time (float64)

Per-photon ICESat-2 ATL03 `delta_time` (seconds since 2018-01-01, float64),
from the GPS-time field of the per-beam LAS files in the NOAA/NGA
**Satellite Computed Bathymetry Assessment (SCuBA)** product. The product sits
on NOAA NODD at `s3://noaa-nos-scuba-icesat2-pds`.

- **Material:** time tags from a spaceborne photon-counting laser altimeter
  (NASA ICESat-2 ATLAS, 532 nm, 10 kHz, 6 beams). ATL03 release 006 went
  through the NGA/UT Austin SCuBA coastal bathymetry pipeline, which writes
  LAS 1.4 PDRF 6 with laspy 2.4.1.
- **Natural record:** one LAS file `SCUBA_<gtXy>_ATL03_<granule>_006_<vv>.las`
  is all the coastal-window photons of one ground track in one ATL03 granule.
  Each file becomes one sample, in stored file order.
- **Scope:** 109 members from 18 regional yearly zips (2019, 2020, 2021,
  2022, 2023, 2024q1). The regions are Alaska (10U, 8V), Texas (14R),
  SC/GA (17S), Wake (1R QW), Hawaii (3R), California (11S), WA/OR (10T), and
  the Great Lakes (18T). Expected output: about 14.5 M photons and
  116,215,552 bytes. Samples hold 1,300 to 781,343 values, median 59,355.
- **Download:** about 258.6 MB in 109 HTTP range requests. The zips
  (1-11 GB, mostly ZIP64) are never fetched whole.

## Value structure

- **Value range:** realized 3.161e7 s (2019-01) to 1.967e8 s (2024).
  `global_encoding` is 16, so this is the ATLAS SDP epoch, not
  adjusted-standard GPS time.
- **Repeats:** all photons of one laser pulse carry a bit-identical value.
  The realized per-sample repeat fraction (zero steps / steps) is 0.040 to
  0.872.
- **Pulse lattice:** successive pulses step by near-integer multiples of
  1e-4 s. In the probes, short steps deviate from exact multiples by under
  0.004 pulse, which is float64 rounding at about 1e8 plus a tiny departure
  from exactly 10 kHz.
- **Gaps:** the SCuBA coastal window drops segments, so there are larger gaps
  of seconds.
- **Class blocks:** the SCuBA writer stores only ASPRS class 41 (water
  surface) and class 40 (bathymetric point) photons, as a time-sorted
  class-41 block followed by a time-sorted class-40 block. In 74 of 109
  members both blocks are present, so time restarts exactly once, at the
  class boundary. The other 35 members are surface-only and monotone. The
  stored order is kept. Validate, build and verify read the classification
  byte (record offset 16) and enforce this layout: only classes 41/40, one
  41-run optionally followed by one 40-run, each block non-decreasing in
  time, and at most one negative step, exactly at the 41-to-40 boundary.
  `ingest_stats.json` records `n_class41`/`n_class40` per sample.

## Files

- `sources.tsv`: the pinned member list. Columns: `sample_id`, zip key, zip
  size, zip S3 ETag, member name, local-header offset, data offset,
  compressed and uncompressed size, and CRC32 (taken from the central
  directory, with ZIP64 extras applied).
- `scripts/discover.py`: shows how `sources.tsv` was resolved, using curl
  for all network access:
  1. bucket listing;
  2. EOCD, ZIP64 locator and central directory of each zip, read by tail and
     range GETs;
  3. name filter `_006_`, uncompressed size >= 60,000 bytes;
  4. sort by (zip key, member name), take every 20th member starting at 0;
  5. reject duplicate granule-beams;
  6. read each local header to get the exact data offset.

  build and verify do not use it.
- `scripts/scuba.py`: the `validate`, `build` and `verify` subcommands (pure
  standard library).
- `download.sh`: curl only, in four steps:
  1. liveness check;
  2. HEAD pin check of each zip (Content-Length and ETag);
  3. range fetch of each span, with resume by requesting only the missing
     tail, a stall-based speed limit, and a `--max-filesize` guard against a
     server that ignores Range;
  4. `scuba.py validate`, which inflates every span, checks size and CRC32,
     the LAS 1.4 / PDRF 6 / 50-byte layout, and the time signature, and
     writes `download_inventory.tsv` with each span's SHA-256.
- `build.sh`: inflates each span, slice-copies record bytes 22..29, applies
  the signature checks, and writes the samples, `samples.jsonl` and
  `filtered/<id>/ingest_stats.json`.
- `verify.sh`: re-extracts the values by a different code path
  (`struct.iter_unpack` + repack) and byte-compares them with the samples.
  It also checks the index, the sha256, the stored-dtype min/max, the
  signature, non-degeneracy, the floors and cap, and the manifest totals.

## Deliberate exclusions

- **Other columns:** lon/lat/Z and the five float32 extra-byte fields
  (`sea_surf_confidence`, `bathymetry_confidence`, `z_ellipsoid`, `x_UTM`,
  `y_UTM`) are sibling slices of the same records, and several are
  float32-origin.
- **Sidecar files:** `.xyz`/`Z_All` repeat the same Time column, and
  KML/PNG/TXT are not numeric payload.
- **The `2024/SCuBA_3R_HI_2024-04-24/` per-granule zips:** these could
  duplicate granule-beams held in the regional zips. Duplicates are also
  rejected by key (granule id + beam) inside `sources.tsv`.

## License

The source is distributed under the NOAA NODD terms, quoted from the
open-data-registry `noaa-nos-scuba-icesat2-pds.yaml`: "NOAA data disseminated
through NODD are open to the public and can be used as desired ... NOAA
requests attribution for the use or dissemination of unaltered NOAA data."
The upstream NASA ICESat-2 ATL03 data are CC BY 4.0. The accepted NOAA lidar
GPS-time recipes rest on the same basis.

## Reproduce

```bash
bash staging/noaa_scuba_icesat2_atl03_photon_delta_time_f64/download.sh
bash staging/noaa_scuba_icesat2_atl03_photon_delta_time_f64/build.sh
bash staging/noaa_scuba_icesat2_atl03_photon_delta_time_f64/verify.sh
```

`DATA_DIR` (default `.data`) relocates everything. Logs go to
`$DATA_DIR/logs/noaa_scuba_icesat2_atl03_photon_delta_time_f64/`.
