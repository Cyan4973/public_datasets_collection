# FoMo Navtech CIR-304H spinning-radar polar power uint8 development

## Outcome

Accepted `fomo_navtech_cir304h_radar_polar_u8` from the official anonymous FoMo AWS Open Data bucket.

This is the first spinning millimetre-wave FMCW robotics radar family in the corpus. The existing Boreas families from the same research group are lidar only: Velodyne intensity u8 and Aeva reflectivity f32. The closest existing material is the polar imaging-sonar frames (`canoe_oculus_m3000d_imaging_sonar_polar_u8`) and weather-radar polar radials (`noaa_nexrad_level3_nids_radials_u8`). The novelty is therefore labelled `new_source`, not `new_modality`. Measured zlsim breadth is OK: the nearest family is at distance 0.0733 and compresses 26% worse.

## Source and rights

- Source: `s3://fomo-dataset` (us-west-2), anonymous HTTPS, layout `data/<deployment>/<trajectory>/navtech/<timestamp_us>.png`.
- Pinned scan objects: 118, 141,038,598 bytes in total (1,161,873 to 1,229,987 bytes each). Each object's size and MD5 (= its single-part ETag) are pinned in `scripts/fomo_pins.py`.
- Licence: CC BY 4.0.
  - The bucket-root `LICENSE.txt` is 2,286 bytes with SHA-256 `d6e2f89847dfbf4b9673ecb697710ba1a3a5e0328c616c13b79d52869b992de1`. It states: "This dataset is licensed under the Creative Commons Attribution 4.0 International License (CC BY 4.0)". Copyright is held by Boxan et al. (Norlab, Université Laval; University of Toronto Robotics Institute).
  - The awslabs `open-data-registry` `fomo-norlab.yaml` states the same licence for `arn:aws:s3:::fomo-dataset`.
  - Caveat: `LICENSE.txt` was added on 2026-11-25, but it agrees with the earlier ODR entry and both come from the data owners.
- Citation: Boxan et al., IJRR 2026, doi:10.1177/02783649261491481.

## Shape and conversion

- **Natural record.** One natural record is one complete 360° revolution: one PNG, 8-bit grayscale, 6859 × 400, non-interlaced, in the Oxford/Navtech polar convention.
- **Decoding.** Each PNG is decoded in pure stdlib: CRC-checked chunks, one contiguous IDAT run, exact inflate, and filters 0-4 undone.
- **Metadata columns.** Per azimuth row, columns 0-7 (int64 LE timestamp), 8-9 (u16 LE encoder) and 10 (zero pad) are validated and then dropped.
- **Emitted power matrix.** Columns 11..6858 are emitted azimuth-major as one raw uint8 sample of 400 × 6848 = 2,739,200 values. There is no rescaling, thresholding or projection.
- **Selection.** Two scans per trajectory, the first keys at or after 1/3 and 2/3 of the trajectory's radar time span. The selection was resolved once by `scripts/discover.py` and pinned.
- **Excluded trajectory.** `2025-04-15/red_2025-04-15-51-56` is left out. Its objects are about 2.43 MB, and its decoded "metadata" columns hold random int64 values, encoder values far above 5600 and nonzero pad bytes. That is a different, non-Oxford encoding, so it is not mixed in.
- **Documentation nit.** The manifest says the zeros sit "mostly in the near-range blind zone". In the bytes, zeros are rare at near range (about 0.5%) and grow with range (10-20% in the outer bands). They are the bottom of the log scale and are kept as data either way.

## Accepted output

- Primary series: `navtech_polar_power_u8` (uint8, native_numeric)
- Samples: 118, from 59 trajectories across 12 deployments (2024-11-21 .. 2025-11-03)
- Primary values and bytes: 323,225,600
- Sample size: 2,739,200 values, all samples
- Download: 141,038,598 bytes of PNGs plus 2,286 bytes of licence
- Per-scan statistics:
  - min 0; max 122-160; distinct codes 112-150; mean code 21.5-25.8
  - dominant value always 0, at 6.7-9.4% of cells
  - far-range noise floor 15-17
- Aggregate SHA-256 over the samples in index order: `e9a583277381e6daf6c9f01549ab1c88131840551fd96b2a2423e0636d3b0918`

## Judge checks

- **Gate.** `python3 tools/autocollect/gate.py staging/fomo_navtech_cir304h_radar_polar_u8` passed with no warnings.
- **Verify.** I ran `bash staging/fomo_navtech_cir304h_radar_polar_u8/verify.sh`. The selftest passed (211 round-trips, 12 malformed rejections), then: `verify ok samples=118 total_bytes=323225600 deployments=12 trajectories=59 median_values=2739200`. verify uses a separate decoder, byte-compares every sample and recomputes every index field.
- **Local-only build.** `build.sh` and `verify.sh` and their Python scripts contain no curl, urllib or http. No credentials appear in any script.
- **Rights.** I fetched the live `LICENSE.txt`: its SHA-256 matches the pin and the text is CC BY 4.0. I read the ODR `fomo-norlab.yaml`: it is CC BY 4.0 and covers the bucket ARN.
- **Bytes (stdlib inspection of scans from five deployments).**
  - Every sample shares the same low-code gap set (codes 1-5, 7, 8, 10, 11, 13 and 16 never occur), which is a native log-amplitude lattice.
  - Range profile: mean about 55 near the sensor down to 12-17 far out.
  - Even and odd azimuths alternate in mean (about 26 vs 18), with a phase that varies per scan. This fits native alternating chirps.
  - No identical consecutive rows.
  - Scans from the same trajectory agree on about 5% of cells, the same as scans from different trajectories, so there are no near-duplicates.
  - `ingest_stats.json`: encoder step 14 in all 118 scans, scan duration 248-251 ms, row-0 timestamp equals the filename in all 118.
- **Excluded trajectory.** I listed `red_2025-04-15-51-56/navtech/` (objects of 2,428,281-2,431,978 bytes). A 120 KB range GET decodes to random timestamps, encoder values 9802-61310 and nonzero pad bytes, which confirms the exclusion.
- **Novelty.** `novelty.py` on the URLs (fomo bucket, ODR page, boreas bucket) and on the terms (fomo, navtech, montmorency, boreas, oxford_radar, radiate, mulran, spinning radar) found no Navtech or spinning-radar family locally, in staging, in the registry, in the ledger or downstream. `--type/--instrument/--archive` returned 0/0/0.
