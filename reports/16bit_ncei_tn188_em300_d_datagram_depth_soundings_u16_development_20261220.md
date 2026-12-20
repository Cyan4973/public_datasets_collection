# TN188 Simrad EM300 'D' datagram per-beam soundings, 16-bit development

## Outcome

Accepted `ncei_tn188_em300_d_datagram_depth_soundings_u16`: native 16-bit per-beam soundings from the old-format Kongsberg/Simrad EM300 depth datagram `'D'` (0x44) in the raw vendor files of R/V Thomas G. Thompson cruise TN188 (East Pacific, 2005-11-28 to 2006-01-09). Each file yields three primary series, each holding one scalar field:

- `em300_d_depth_z_u16`: depth below the transmit transducer, uint16, 4 cm codes
- `em300_d_acrosstrack_y_i16`: across-track distance, int16, 16 cm codes
- `em300_d_range_u16`: beam travel-time code, uint16, 0.5/1128 s of two-way travel time per code

This is the first 16-bit family of multibeam bottom soundings stored as native scaled integers. The nearest local family is `noaa_dcdb_rainier_em304_kmall_mrz_soundings_f32`, the same quantity class but float32 `#MRZ` from a 2023 EM304 on another ship. This recipe is a new source, not a width variant of the same file.

The recipe took one repair cycle. The first judge found that the range series was documented as one-way travel time at 1/1128 s per code, 4x too long. The repair corrected only the text (manifest, README, script docstring). The bytes and the index are identical before and after.

## Source and rights

- Raw files: `https://data.ngdc.noaa.gov/platforms/ocean/ships/thomas_g._thompson/TN188/multibeam/data/version1/MB/`, an anonymous Apache listing of 1,068 numbered `*_raw.mb56.gz` files (3,883,499,796 bytes). Format is MB-System 56 (MBF_EM300RAW), i.e. unmodified Simrad datagram streams.
- Selection: the 1,025 files whose MB-System `.inf` reports Maximum Depth >= 1000 m (3,566,778,144 bytes). The 39 shallow files, logged in the zres 1/2 cm modes, and 4 empty files are excluded.
- Pins: each `.gz` is pinned by exact byte count; no upstream checksums exist. Each `.inf` is pinned by size and MD5 (the S3 ETag) and is fetched from the anonymous NODD bucket `noaa-dcdb-bathymetry-pds`. `download.sh` gzip-CRC-checks and fully datagram-scans every file before renaming it into place.
- Rights: the NCEI ISO collection record `gov.noaa.ngdc.mgg.multibeam:TN188_Multibeam` carries only liability disclaimers, "Not to be used for navigation", a raw/preliminary caution, and a "Cite as" request; it states no reuse restriction. MGDS lists this raw multibeam as hosted at NOAA:NCEI. Its terms of use say externally maintained data follow the provider's terms, so the MGDS site-footer license does not apply. This is the same basis as the accepted `ncei_healy_hly1901_em122_xyz88_beam_quality_factor_u8`.
- Citation quirk: the record's citation says "28-Nov-05 to 29-Nov-05". The README notes the actual file span, and the next cruise, TN189, starts on 2006-01-21.

## Shape and conversion

- Natural record: one sample per raw survey-line file (about 30 minutes of logging).
- Decode: gzip-stream decode, then a datagram walk with length, STX/ETX and checksum checks. Each `'D'` header is unpacked as `>HIIHHHHHBBBBH`, followed by Nv 16-byte beams `>HhhhHHBBbB` starting at datagram byte 32.
- Emitted fields: z, y and range, byte-swapped to little-endian with no rescaling.
- Ping filter: keep only pings whose own header reads (model 300, serial 99, zres 4, xyres 16, srate 1128). The resolution bytes change ping by ping inside files, so filtering per ping keeps every series on one lattice. Off-mode pings are dropped and counted per mode in `filtered/<id>/ingest_stats.json`.
- Sample rule: a file becomes a sample only with at least 10 kept pings.
- Not emitted: along-track x, angles, quality, window and reflectivity.

## Accepted output

| | value |
| --- | --- |
| Selected files | 1,025 |
| Files emitting a sample (per series) | 909 |
| Files skipped (< 10 target-mode pings) | 116, mostly the Nov 28-29 zres-8 transit |
| Kept pings | 224,783 |
| Dropped off-mode pings | 63,702 |
| Values per series | 29,400,035 |
| Bytes per series | 58,800,070 |
| Total primary samples | 2,727 |
| Total primary values | 88,200,105 |
| Total primary bytes | 176,400,210 |
| Sample size, min / median / max | 1,562 / 35,967 / 39,374 values |

Realized ranges per series:

| series | min | max | distinct values | physical meaning |
| --- | --- | --- | --- | --- |
| depth | 15,142 | 65,499 | 48,222 | about 0.6-2.62 km |
| across-track | -22,599 | 24,463 | 41,360 | |
| range | 2,584 | 13,095 | 10,006 | about 1.15-5.8 s two-way |

- Every emitted file matches its `.inf` record and good-beam counts exactly.
- 0 framing resync events.
- Kept-ping fraction per file: median 0.996, minimum 0.037.

Strict v2 (driver): STRONG.

| series | best_bf | gap | nearest family | fdist |
| --- | --- | --- | --- | --- |
| depth | 1.572 | -1.25 % | `tr_train:sdd_feat` | 0.320 |
| across-track | 2.082 | -10.39 % | | 0.929 |
| range | 2.041 | +2.39 % | `canoe_ouster_os1_128_ambient_nir_u16` (d_bf 0.27) | 0.203 |

No redundant series, sibling clones, fill warnings or interleave warnings.

## Judge checks

- **Gate:** `gate.py` PASS with no warnings.
- **verify.sh:** my own run exits 0 in 84 s with VERIFY OK (909 files, 224,783 pings, 58,800,070 bytes per series). `build.sh` reads only local downloads and the pins table.
- **Independent decode:** my /tmp decoder (gzip + struct) re-parsed 0230_20051211_130947, 0503_20051226_192611 and 0634_20060109_025425 and matched all 9 stored samples byte for byte.
- **Range unit:** sqrt((0.04z)^2+(0.16y)^2)·4512/range gives a median of 1489.4 / 1491.0 / 1490.4 m/s per file, with a within-ping spread of 0.05-0.07 %. That is the water sound speed, so 0.5/1128 s two-way per code is correct and the repaired documentation is right.
- **Byte statistics:** sampled six files across the cruise. Depth zlib ratio is 1.13-1.22 with median |Δ| of 38-126 codes; across-track is a per-ping ramp with zlib about 1.01; range is U-shaped with zlib 1.16-1.22. The maximum top-value fraction in any sample is 0.0058.
- **Rights:** fetched the NCEI ISO XML myself and confirmed the constraints quoted above. Checked the MGDS TN188 entry and terms of use, which defer to NCEI for NCEI-hosted data. No credentials in any script.
- **Novelty:** ran `novelty.py` (a /tmp copy patched only to skip an unparseable repo URL that crashes the repo version), plus `--vocabulary` and `--type/--instrument/--archive`. No other recipe uses TN188. `multibeam_bathymetry_sounding` has one member, the 32-bit EM304 recipe; there is no downstream match.
