# NOAA/NGA SCuBA ICESat-2 ATL03 photon delta_time float64 development

## Outcome

Accepted `noaa_scuba_icesat2_atl03_photon_delta_time_f64` after one repair cycle.

The family holds the per-photon time tags of NASA ICESat-2 ATLAS, the spaceborne 532 nm photon-counting laser altimeter firing at 10 kHz with 6 beams. The tags are ATL03 `delta_time` in seconds since the ATLAS SDP epoch, 2018-01-01. They come from the GPS-time field of the per-beam LAS 1.4 files of the NOAA/NGA Satellite Computed Bathymetry Assessment (SCuBA) coastal product.

The local corpus already holds three LAS GPS-time float64 families, all airborne:
- `dc_lidar_2015_gps_time_f64`;
- `noaa_shoals1000t_bluehillbay_topobathy_gps_time_f64`;
- `noaa_hawaii2018_spl100_lidar_gps_time_f64`.

This is the first spaceborne one, with its own epoch and a 10 kHz pulse lattice. Strict v2 rates it OK.

In repair cycle 1 the documentation's "isolated backward steps" premise was replaced by the real record layout: a time-sorted class-41 (water surface) block, optionally followed by a time-sorted class-40 (bathymetric point) block. The loose negative-step tolerance became strict structural enforcement. The output bytes did not change.

## Source and rights

- Source: NOAA NODD bucket `s3://noaa-nos-scuba-icesat2-pds` (AWS Open Data), with anonymous HTTPS range GETs.
- Zips: 18 regional yearly zips of 1-11 GB, mostly ZIP64:
  - 2019: 10U_AK, 14R_TX, 17S_SC_GA
  - 2020: 17S_SC_GA, 1R_QW, 3R_HI
  - 2021: 11S_CA, 14R_TX, 8V_AK
  - 2022: 10T_WA_OR, 10U_AK, 14R_TX
  - 2023: 17S_SC_GA, 18T_MI_OH_PA_NY, 3R_HI
  - 2024q1: 10U_AK, 14R_TX, 17S_SC_GA
- Pins: each zip by Content-Length and S3 ETag. Each member by local-header offset, data offset, compressed and uncompressed size, and CRC32 from the central directory (`sources.tsv`).
- Download: 109 range GETs, 258,605,015 bytes.
- License: the NOAA NODD open-data grant, quoted verbatim from `awslabs/open-data-registry` `datasets/noaa-nos-scuba-icesat2-pds.yaml`: "NOAA data disseminated through NODD are open to the public and can be used as desired ... NOAA requests attribution". The YAML's Resources name this exact bucket ARN. The upstream NASA ICESat-2 product is CC BY 4.0 per `nasa-icesat-2.yaml`. The accepted SHOALS and SPL100 NODD recipes rest on the same grant.

## Shape and conversion

- **Natural record:** one SCuBA per-beam LAS file, `SCUBA_<gtXy>_ATL03_<granule>_006_<vv>.las`. It holds all coastal-window photons of one ground track in one ATL03 granule.
- **Selection:** release-006 members of at least 60,000 bytes (2,169 of 2,303), sorted by (zip key, member name). Every 20th from index 0 is kept, and duplicate granule-beams are rejected. No granule contributes two beams.
- **Conversion:**
  1. Raw-inflate the member and check its CRC32.
  2. Check the LAS 1.4 layout: 375-byte header, PDRF 6, 50-byte records, no EVLRs, size consistency.
  3. Copy record bytes 22..29 of every point, unchanged, into a little-endian float64 array in stored file order.
- **Exclusions:** no sorting, no filtering, no remapping. The lon/lat/Z columns and the five float32 extra-byte columns are deliberately not emitted.
- **Record structure, enforced by validate, build and verify:**
  - only ASPRS classes 41 and 40;
  - one class-41 run, optionally followed by one class-40 run;
  - each run non-decreasing in time;
  - at most one negative step, exactly at the 41-to-40 boundary.

## Accepted output

- Primary samples: 109 (one series, `atl03_photon_delta_time_f64`)
- Primary values: 14,526,944
- Primary bytes: 116,215,552
- Minimum / median / maximum sample: 1,300 / 59,355 / 781,343 values
- Years: 2019: 20, 2020: 23, 2021: 17, 2022: 20, 2023: 16, 2024: 13
- Beams: gt1l 18, gt1r 22, gt2l 19, gt2r 16, gt3l 15, gt3r 19
- Class layout: 74 files with both blocks, 35 surface-only. There are 74 negative steps in total, and every file has 0 or 1.
- Photons: 14,186,911 class 41 and 340,033 class 40.
- Value range: 31,607,754.18 to 196,735,364.45 s
- Same-pulse repeat fraction per sample: 0.040 to 0.872, median 0.355
- Short-step lattice fraction: 1.0 in every sample. The minimum positive step is 9.990e-5 to 9.997e-5 s.
- Strict v2: OK. The nearest family is `orfeo_hpc_net_interface_cumulative_bytes_recv_u64` at fdist 0.370. Best brute-force ratio is 15.90 (`zl.delta_int`), and the production gap is -0.82%.

## Judge checks

- **Gate:** `gate.py` passes with no warnings.
- **Verify:** I ran `verify.sh` myself and it printed "verify ok samples=109 values=14526944 bytes=116215552 median=59355.0".
- **Local-only build:** `build.sh` calls only `scuba.py build`, which has no network imports. `download.sh` is curl-only and pins zip ETags.
- **Bytes**, checked with stdlib `struct` on 9 samples spread across 2019-2024:
  - 0 of 2000 values per sample are exactly representable in float32, so these are true float64 values, not widened f32.
  - The low mantissa bytes take up to 256 distinct values.
  - Positive steps sit on integer multiples of 1e-4 s (the most common is 1 pulse).
  - Gaps of 1-37 s mark the coastal-window cuts.
- **Duplicates:** I inflated 5 spans and compared records. The class-40 records share 0 xyz+time pairs with class-41 records, so the second block holds distinct photons, not re-stored ones. At most 10 of 781k records are exact duplicates within a block, which is a negligible source quirk. All 109 payload sha256 values are unique.
- **Rights:** I fetched both open-data-registry YAMLs myself and confirmed the NODD grant and the CC BY 4.0 upstream license. There are no credentials in any script; the "token" in `discover.py` is the S3 listing continuation token.
- **Novelty:**
  - `novelty.py --terms icesat scuba atl03 atlas` finds no ICESat-2 material in local, registry, ledger or downstream layers. The "atlas" hits are the CERN ATLAS detector, which is unrelated.
  - The `--url` mode crashed on a malformed URL belonging to another recipe (a tool bug, not this candidate), so I grepped manifests and the registry for the bucket host by hand: no matches.
  - `--type laser_range` lists 28 families, none sharing this instrument line or archive.
- **Breadth:** reviewed the Strict v2 neighbour list. Against `tr_ood:shoals_gps_time_f64`, d_bf is 0.042 and c_top3 0.042, both under threshold, and the gap is compatible. But fdist is 0.553, almost four times the 0.15 threshold, so it is not a clone. The recipe has no redundant series, sibling clones, fill warnings or interleave warnings.
- **Repair compliance:** the max(10, n/1000) tolerance is gone. `class_blocks()` in validate and build and a separate state machine in verify enforce the class layout, and `ingest_stats.json` carries per-sample `n_class41`/`n_class40`. The manifest and README now describe the class blocks and the realized repeat fraction and value range.
