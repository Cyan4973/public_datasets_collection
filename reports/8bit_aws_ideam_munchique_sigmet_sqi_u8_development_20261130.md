# IDEAM Munchique IRIS DB_SQI uint8 development

## Outcome

Accepted `aws_ideam_munchique_sigmet_sqi_u8`. Each sample is one complete Vaisala/Sigmet IRIS RAW task-PRECA volume scan from IDEAM's Munchique C-band dual-polarization Doppler radar (Cauca, Colombian Andes). It is decoded to the native one-byte `DB_SQI` field (IRIS data type 18), the signal processor's per-bin normalized lag-1 autocorrelation magnitude |R1|/R0, stored as code N with SQI = sqrt((N−1)/253) and 0 = no data.

This is the first signal-processor coherence quantity in the corpus, and the first IRIS/IDEAM source. The existing weather-radar families are thresholded reflectivity (`noaa_nexrad_level3_nids_radials_u8`, `sevir_vil_storm_events_u8`, `dwd_radolan_rw_precip_i16`), radial velocity (`fmi_radar_ppi_vrad_u8`), differential reflectivity (`unidata_nexrad_level2_khgx_beryl_zdr_u16`) and vol2bird profiles. Unlike those moments, SQI is not thresholded by IRIS and is defined at every bin. Novelty kind: new quantity (and new source) within the weather-radar modality.

## Source and rights

- Source: IDEAM Colombian radar network Level II data, AWS Open Data bucket `s3-radaresideam` (us-east-1), `l2_data/YYYY/MM/DD/Munchique/CEM*.RAW*`
- Access: anonymous HTTPS GET by S3 `versionId`; not requester-pays
- Pinned objects: 103 (sizes 2,469,888–5,615,616 bytes; total 311,095,296), each pinned by key, size, ETag MD5 and version id in `sources.tsv`
- License: CC BY 4.0. The AWS Open Data Registry entry `datasets/ideam-radares.yaml` ("IDEAM - Colombian Radar Network") states `License: Creative Commons Attribution 4.0 International (CC BY 4.0)` for the resource "Level II data", `arn:aws:s3:::s3-radaresideam`. Attribution: IDEAM.

## Shape and conversion

The natural record is one IRIS RAW file per volume. The recipe:
1. walks the 6144-byte records (product_hdr, ingest_header, then `raw_prod_bhdr`-framed sweep records);
2. concatenates each sweep's 6132-byte bodies;
3. reads the 76-byte `ingest_data_header` list (12 types, all 8-bit);
4. undoes IRIS's lossless 16-bit run-length coding;
5. assigns rays cyclically to the data types in header order;
6. keeps the rays of type 18, dropping each ray's 6-word header and the pad byte after the 747 bins.

Codes are written unchanged as raw uint8 in shape [4, 360, 747] (sweep, ray, range bin), with rays in stored order.

Homogeneity is enforced per file at download, build and verify. The pinned configuration is:
- task PRECA, site/hardware `munchique`, IRIS 9.0;
- PPI-full, 1° rays, 4 sweeps at 1.5/2.4/3.1/5.1°;
- 747 bins of 300 m from 1 km;
- PRF 665 Hz single-PRF, 1.00 µs pulse, 36 samples;
- fixed 12-type data mask, 4 sweeps completed, product size = file size, file name = volume start.

The earlier multi-PRF PRECA era (2021-06..2022-03), the other tasks (SURVP, PRECB, PRECC) and the other IDEAM radars are excluded.

Exclusion rule (build and verify): missing or short SQI ray, >1% code 0, <64 distinct codes, duplicate bytes, or <0.1% of bins at code ≥64 (no-echo). 15 of the 103 downloaded volumes are no-echo: echo fraction 0.006–0.012% against ≥0.38% for every kept volume, 80–100 distinct codes, mean code ~8.1 (pure receiver noise). Their total-power (DBT) field sits at the code-0 floor, with no ground clutter, so the transmitter was not radiating. No other rule fired.

Selection: one volume per 10-day window from 2022-05-01, with the target hour cycling 00/06/12/18 UTC. Of 165 windows, 62 have no matching PRECA volume (mostly radar outages around 2023-02..2024-01 and 2025-07..2025-11) and 15 picks are no-echo.

## Accepted output

- Volumes downloaded: 103 (311,095,296 bytes)
- Excluded as no-echo: 15
- Primary samples: 88
- Values per sample: 1,075,680 (4 × 360 × 747)
- Primary values: 94,659,840
- Primary bytes: 94,659,840
- Volume starts: 2022-05-01T00:01:09 to 2026-09-27T06:01:06 UTC; 33 distinct months; every calendar month (4–12 volumes); 24/18/19/19 at 00/06/12/18 UTC plus 8 at other hours
- Codes used: 1..254 (0 and 255 absent)
- Mode code 2: 9.86% globally; per-sample top share 7.2–11.1%
- Codes ≤63: 95.1%; code 254: 0.33%
- Per-sample echo fraction (code ≥64): 0.38%–30.6% (median 3.0%)
- Aggregate decoded SHA-256 (index order): `bead53d14d647e528a81ee89256c8ace4cd91fc309fc9bd413e4a00574528a54`
- Breadth (zlsim, driver-measured): OK. Nearest `rosat_pspcb_stdevt_pha_u8` at distance 0.0654 (loss 0.0079); next Boreas lidar intensity 0.085, ionosonde foEs 0.087.

## Judge checks

- `python3 tools/autocollect/gate.py staging/aws_ideam_munchique_sigmet_sqi_u8`: PASS, no warnings.
- `bash staging/aws_ideam_munchique_sigmet_sqi_u8/verify.sh` run myself: self-test OK. `verify_sqi.py` (an independent byte-level decoder) re-derived all 88 samples byte-identically and the 15 exclusions by the same rule, and index and manifest totals match. `build.sh` has no network calls.
- Bytes: I computed the global histogram and per-sample statistics. The noise mean code (8.1) matches the theoretical 1+253/36 ≈ 8.03 for 36-pulse |R1|/R0 noise. All 88 sha256 are distinct, and consecutive volumes share 5% identical bytes.
- Decode semantics, checked with my own script on types 1, 2 and 18:
  - Rays start at az 359.6, 0.6, 1.6… with elevation 1.47–1.52° on sweep 1 and 747 bins.
  - In the rain volume 2022-05-01, 93% of SQI≥200 bins have nonzero DBZ and 0% of SQI≤5 bins do.
  - Kept clear-air 2024-10-17 shows near-range DBT clutter up to 23 dBZ.
  - Excluded 2022-06-20 shows DBT at −32 dBZ (code 0) everywhere, and excluded 2025-05-05 has near-range DBT max −11.5 dBZ. This supports the no-echo exclusion.
- Convention: xradar `io/backends/iris.py` maps data type 18 to `DB_SQI`, uint8, `decode_sqi` = sqrt((N−1)/253) with 0 masked.
- Rights: I fetched `awslabs/open-data-registry/main/datasets/ideam-radares.yaml` myself; CC BY 4.0 covers the `s3-radaresideam` Level II data resource. All 103 URLs are on that bucket. There are no credentials (the only "token" is the S3 listing continuation token in the metadata-only `discover.py`).
- Novelty: `novelty.py --url` (bucket, registry), `--terms` (IDEAM, radaresideam, Munchique, sigmet, signal quality index, DB_SQI, SQI): self-matches only. `--type/--instrument/--archive`: 0/0/0. The vocabulary shows no radar coherence quantity. The registry's rejected `unidata_nexrad_level2_ktbw_milton_rhohv_u8` (SEVIR 0.049) is not this candidate's neighbour.
- Scope claims (month, hour and date range counts) match `samples.jsonl` exactly.
