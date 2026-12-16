# OOI RS01SBPS shallow-profiler SBE 16plus V2 CTD raw counts uint32 development

## Outcome

Accepted `ooi_rs01sbps_sf01a_ctdpf_sbe16plus_raw_counts_u32` from the OOI raw-data archive.

The recipe collects native SBE 16plus V2 output-format-0 sensor words from the CTD `CTDPFA102` on the OOI Cabled Array Oregon Slope Base shallow profiler (RS01SBPS-SF01A). The profiler climbs from about 200 m to about 5 m nine times a day. Each 24-bit field (temperature A/D counts, conductivity frequency ×256, strain-gauge pressure A/D counts) becomes its own homogeneous uint32 series, one sample per complete UTC day at 1 Hz.

This is the first CTD stream from the OOI archive and the first raw CTD sensor-count family. The corpus already holds ocean CTD material at 32 bits (`argo_gdac_ctd_profiles_f32`), but as calibrated engineering floats. The novelty is therefore new content in a known modality, not a new modality.

## Source and rights

- Source: <https://rawdata.oceanobservatories.org/files/RS01SBPS/SF01A/CTDPFA102/>, one port-agent `.dat` file per UTC day, anonymous HTTPS.
- Selection (`discover.sh`, 2026-12-15):
  - Complete T0000 day files from 2015-07-01 onward, grouped into 24-day slots.
  - In each slot, days are tried by distance to the slot middle, at most 6 per slot.
  - A remote 12-window range pre-screen picks the first profiling day.
  - Result: 143 slots with candidates, 134 filled, 207 candidates tried (134 pass, 72 parked, 1 ASCII-framed).
- Pinned download: 134 files, 509,225,613 bytes. Each file is pinned by size and nginx ETag. OOI publishes no checksums, so `download.sh` computes SHA-256 locally into `download_plan.tsv`, and build and verify re-check those hashes.
- License: OOI Data Use Policy 1102-00010 v2-00, with attribution under User Terms 1102-00020 (`LicenseRef-OOI-Data-Use-Policy`).
  - Policy PDF sha256 `52dc5db1709f3a264eec678fa8e71a107d3209b83f5ee7999ea1bf11d8b990d2`, 155,027 bytes.
  - §4.1: "all OOI data will be made publicly available, free of charge ... The User is granted the right to use OOI data ... for any legal and non-prohibited purpose whatsoever ... to access, link to and use, create derivative works, publish, distribute, disseminate, transfer, or copy."
  - §3 defines all data produced by OOI infrastructure as OOI data.
  - These are the same terms as the five accepted `ooi_*` recipes.

## Shape and conversion

- Port-agent frames: sync `a3 9d 7a`, type, big-endian length, XOR checksum, NTP time.
- A record is a frame that is XOR-valid, type 1, and whose payload stripped of CR/LF matches `^[0-9A-F]{26}$`.
- Each record yields:
  - T = `int(h[0:6],16)`
  - C = `int(h[6:12],16)`
  - P = `int(h[12:18],16)`
- Values are written unchanged as little-endian uint32, in record order, one file per day per series. Nothing is interleaved.
- Not emitted: the 16-bit pressure-temperature word, the 16-bit voltage word and the NTP timestamps.
- Any type-1 frame with another hex layout (for example the 36-hex CTDPFA103 records) rejects the whole day; none occurred.
- Files from 2014-10 to 2015-07, which use ASCII `<OOI-TS>` framing, are out of scope.
- Day screen, applied by download, build and verify:
  - at least 82,000 records;
  - full-day coverage within 600 s of each edge;
  - non-conforming frames at most 0.2% of records;
  - every value below 2^24 and inside plausible ranges;
  - per series at least 1,000 distinct values, mode share at most 5%, longest identical run at most 1,800;
  - pressure span at least 60,000 counts.
- Width: these are native 24-bit words in a 32-bit word, so lane 3 is always 0x00 and lane 2 takes 4-5 values. Every value exceeds the u16 range. Precedent: `nasa_pds_mer_mb_edr_moessbauer_spectra_i32` and `hydrosheds_v1_flow_accumulation_30s_u32`.

## Accepted output

- Days accepted: 134 of 134 pinned (2015: 6, 2016: 15, 2017: 9, 2018: 12, 2019: 12, 2020: 7, 2021: 15, 2022: 12, 2023: 9, 2024: 12, 2025: 15, 2026: 10)
- Series: 3, each with 134 samples, 11,573,309 values and 46,293,236 bytes
- Primary samples: 402
- Primary values: 34,719,927
- Primary bytes: 138,879,708
- Records per day: 83,584-86,400 (median 86,398)
- Non-conforming frames over all days: 1
- Value ranges over all days:
  - T: 284,767-460,001
  - C: 1,323,224-1,597,871
  - P: 537,504-723,353
- Strict v2: OK

| series | best_bf | top op | gap | nearest family (fdist) |
|---|---|---|---|---|
| T | 4.44 | `zl.delta_int` | −0.27% | insight_apss_pressure_10hz_f32 (0.299) |
| C | 4.61 | `zl.delta_int` | −5.4% | mb_backscatter_counts_i32 (0.283) |
| P | 5.53 | `zl.delta_int` | −3.89% | insight_apss_pressure_10hz_f32 (0.350) |

No redundant series, no sibling clones, no fill warnings and no interleave warnings.

## Caveats

- The physical CTD unit is swapped yearly, so raw-count levels shift between deployments (C park level about 1.38 M in some years, about 1.47-1.49 M in others). Semantics and scale are the same, and each day comes from a single unit.
- Pressure counts are not compensated for pressure temperature.
- T and C are strongly anti-correlated (r about −0.86 to −0.99) because both follow the thermocline. They come from distinct sensors and fail Strict v2 gap compatibility (T at parity, C at −5.4%), so both are kept.

## Judge checks

- `gate.py`: PASS, no warnings.
- `verify.sh` run by the judge: `verify_ok days=134 rows=402`. It is an independent regex-scan re-derivation, compared byte for byte.
- `build.sh` reads only local files under `.data/`.
- Bytes, read with `struct` from 6 days spread over 2015-2026:
  - byte lanes as described above;
  - pressure ramps with 9 profiles per day;
  - the largest jumps sit at record gaps or a physical surface thermocline;
  - worst-case mode share 0.24%, longest run 25, at least 7,717 distinct values per day;
  - `ingest_stats.json` counters agree with the screen.
- Rights: re-downloaded the policy PDF, matched its sha256, and extracted the §4.1 and §3 text from the PDF streams. No credentials in any script; no personal data.
- Novelty: `novelty.py --url/--terms/--type/--instrument/--archive/--vocabulary` finds no CTD recipe in the OOI archive and no `ctd_raw_sensor_counts` family. The nearest corpus CTD material, Argo f32, is calibrated floats and is not among the Strict v2 nearest neighbours.
- Sibling check: read `strict_v2.py` and the gate JSON. T and C have close best_bf, but the gap-compatibility test blocks the clone classification.
