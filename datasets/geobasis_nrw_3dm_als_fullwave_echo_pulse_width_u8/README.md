# Geobasis NRW 3D-Messdaten: full-waveform echo pulse width (UInt8)

Per-return **echo pulse width** ("Echoweite") from the North Rhine-Westphalia
state airborne laser scanning programme (Geobasis NRW, Bezirksregierung Köln).
NRW stores it in the LAS 1.2 PDRF-1 **User Data** byte. The recipe emits
one uint8 array per complete official 1 km × 1 km LAZ tile: the User Data
byte of every non-synthetic record, in stored file order. It uses 24 tiles,
acquired 2022-01-11 to 2024-03-17, with 8 per calendar year.

- Source: <https://www.opengeodata.nrw.de/produkte/geobasis/hm/3dm_l_las/3dm_l_las/>
  (anonymous HTTPS; the folder URL returns an XML listing of 35,860 tiles,
  about 3.49 TB).
- Field meaning: *Nutzerinformationen für die 3D-Messdaten aus dem
  Laserscanning für NRW* (Stand 02/2020), page 4, section "zusätzlicher
  Dateninhalt der ALS-Daten ab 2017": "User Data (belegt mit der Pulse width
  [Echoweite])". Figure 2 there shows pulse width as the width of each echo
  in the received waveform.
- License: Datenlizenz Deutschland – Zero 2.0. The license PDF (Stand 3/2020)
  says: "Es gelten die … einheitlichen Lizenzbedingungen „Datenlizenz
  Deutschland – Zero" (https://www.govdata.de/dl-de/zero-2-0). Jede Nutzung
  ist ohne Einschränkungen oder Bedingungen zulässig." Both PDFs are pinned
  by sha256 and downloaded by `download.sh`.

## Scope and selection

The selection is done by `scripts/nrw_tiles.py` and documented by
`discover.sh`. It never looks at User Data values.

1. It keeps tiles whose `Aktualitaet` (acquisition date, from `3dm_nw.csv`
   inside `3dm_meta.zip`) falls in **2022-01-01 .. 2024-03-31**.
2. The listed LAZ size must be in [50 MB, 100 MB). This bounds pure-Python
   decode time and drops clipped border tiles.
3. Tiles are stratified by calendar year (2022 / 2023 / 2024). Within each
   year they are sorted by tile name, and the 8 tiles at ranks
   `floor((2i+1)·m/16)` are kept.

Qualifying tiles at authoring time: 2022: 5,639; 2023: 3,213; 2024: 4,450.
Pinned: 24 tiles, 1,656,925,588 bytes, and 264,821,073 header records
(8.8 M to 14.5 M per tile). `sources.tsv` pins each tile's name, year,
Aktualitaet, size, listing timestamp, header point count, points-by-return,
creation day, LASzip version and sha256 (recorded by the first download on
2026-12-22 and pinned since). Realized output: 263,299,237 uint8 values
(264,821,073 header records minus 1,521,836 synthetic fill records),
8.70 M to 14.42 M per tile.

### Why this date window (regime probes, 2026-12-22)

For every acquisition date in `3dm_nw.csv`, probes took 1 to 4 tiles,
fetched a 1 to 1.5 MB prefix of each, and decoded the first 30,000 to
50,000 records. That is about 190 probe tiles. The useful fingerprint is the
User Data of **single-return ground echoes** (class 2, 1 return), whose
width is mostly instrumental.

| Acquisition dates | Single-return ground User Data | Decision |
|---|---|---|
| 2020-11..2021-02, some blocks | coarse alphabet 0–18, mode 5, or constant | excluded (before window) |
| 2022-01-11 .. 2022-03-18 | p10 0–2, p50 2–9, p90 5–33; 255 present in many tiles | **kept** |
| 2022-12-14 .. 2022-12-16 | p50 3–15 | **kept** |
| 2023-02-07 .. 2023-03-16 | p50 2–16. The March 2023 blocks have mode 0 (18–26 % zeros, against 7–17 % elsewhere) and rarely 255 | **kept** (same scale, see risks) |
| 2023-11-22, 2024-01-20 .. 2024-03-17 | p50 3–21 | **kept** |
| 2024-11-30, 2024-12-01 | mixed: one tile p50 27, some tiles with no single-return ground points | excluded (whole 2024/25 campaign) |
| 2025-01-13 .. 2025-02-18 | p50 2–7 | excluded (whole 2024/25 campaign) |
| 2025-02-19, -21, -22 | **offset scale**: p10 ≈ 48–51, p50 ≈ 51–53 | excluded |

The 2025-02-19/21/22 blocks clearly use a different scale or encoding: the
same physical targets read about 50 codes higher. Because the 2024/25
campaign mixes this regime with normal blocks, the recipe drops the whole
2024/25 campaign rather than filtering by date inside it. The screener had
proposed 2022–2025 with 5 tiles per year. The window was narrowed to
2022-01..2024-03 because of these probes.

First-chunk fingerprints of the 24 pinned tiles all match the kept regime:
mode 0–2, single-return ground p50 1–10. Tile `3dm_32_347_5668` starts
with about 311 k synthetic class-9 water-fill records, whose User Data is
0–8. Those records are removed by the synthetic drop. Its real records
after them are typical, with 72–106 distinct values per chunk.

The build writes the realized per-year spread (mean, p10/p50/p90/p99, max,
distinct values, share of 0, ≤10 and 255) to
`filtered/<id>/build_stats.json` and prints it in the build log. Realized
(first build, 2026-12-22):

| Year | Tiles | Values | Distinct | p10 | p50 | p90 | p99 | Mean | Share 0 | Share ≤10 | Share 255 |
|---|---|---|---|---|---|---|---|---|---|---|---|
| 2022 | 8 | 90,838,194 | 229 | 1 | 4 | 16 | 46 | 7.19 | 9.9 % | 80.1 % | 0.033 % |
| 2023 | 8 | 87,578,314 | 256 | 0 | 4 | 22 | 87 | 10.42 | 10.1 % | 77.1 % | 0.776 % |
| 2024 | 8 | 84,882,729 | 256 | 1 | 4 | 16 | 60 | 7.74 | 9.6 % | 81.2 % | 0.181 % |
| all | 24 | 263,299,237 | 256 | 1 | 4 | 18 | 64 | 8.44 | 9.9 % | 79.5 % | 0.328 % |

Per tile, the low end is the same lattice and shape in every tile: share
of 0 is 7.8–13.5 %, the mode is 1 or 2 at 9–15.5 %, p50 is 3–5 (8 for one
2023-11-22 tile over forest), and odd codes are 47–50 % (no parity or
step-size difference between years). The years differ only in the upper tail:
the 2023-02-08/09 and 2023-03-01 tiles saturate more often (255 up to 2.7 %
of one tile, p99 = 255 in three tiles), while the 2022-01-11 tile never
reaches 255 (max 125, 115 distinct values). No year shows a different
maximum code, an offset or a different lattice, so no year was dropped.

## Decode and conversion

- Format: LAS 1.2, PDRF 1, 28-byte records, LASzip 3.4 compressor 2
  (point-wise chunked, POINT10 v2 + GPSTIME11 v2, 50,000-point chunks),
  system id "Geobasis NRW", LAStools. Decoding uses the repository decoder
  `tools/laz/laszip.py`, imported from the repo rather than copied.
  `iter_chunks` is used in the build and `decode_points` (the whole-file
  path) in verify.
- Record bytes used:
  - 14: return number, bits 0–2
  - 15: classification; bits 0–4 are the class, 0x20 synthetic, 0x40
    key-point, 0x80 withheld
  - 17: User Data
- **Synthetic drop:** records with `byte15 & 0x20` are removed. These are
  NRW's interpolated fill points (class 26 ground, 9 water, 21 buildings),
  and the Nutzerinformationen say they carry the LAS synthetic flag.
  Withheld and key-point flags are only counted. All other classes are kept,
  including noise class 18.
- No clipping, offset or rescaling. 255 is native saturation and is kept.
  Index min/max come from the stored uint8.
- Consistency checks, fatal in both build and verify:
  - decoded records == header point count
  - decoded return-number histogram for returns 1..5 == the header's
    legacy points-by-return. The header does not count the synthetic
    records, which have return number 0, or returns 6–7.
  - kept + synthetic == header count
- Screens (fatal; a failing tile stops the build and is never silently
  replaced):
  - at least 40 distinct values
  - no value covers ≥ 80 % of the tile
  - at least 25 % of values are ≤ 10; this guards against the offset
    regime
- Output: `samples/<id>/nrw_3dm_echo_pulse_width_u8/<tile>.pulse_width_u8.bin`
  and `index/<id>/samples.jsonl`. Index rows carry the required fields plus
  tile, Aktualitaet, year, header count, synthetic count, sha256, min/max,
  distinct values, top value and share, saturation count, and the 256-bin
  histogram.

## Novelty

No local recipe, registry row or downstream family holds a lidar
echo-width field at any width. The nearest families:

- `nyu_dublin2015_riegl_fwf_lidar_waveform_u8` contains the raw waveform
  digitizer samples themselves. This recipe has one derived width code per
  echo, a different quantity.
- The 8-bit LAZ point fields already collected (return number, scan angle,
  classification, Hesai and Velodyne intensities) are different quantities.
- `hprc_revio_fiberseq_hifi_pulse_width_u8` (PacBio polymerase kinetics) is
  an unrelated process with a similar low-mode skewed u8 shape. It is the
  most likely Strict v2 neighbour.
- The only other Geobasis NRW recipe is LoD2 CityGML vertex easting (f64),
  a different product.

## Risks / open points

- The pulse-width unit is undocumented, and the contractor or sensor per
  campaign is not stated in the headers or the CSV. Homogeneity rests on the
  probe fingerprints above and on the realized per-tile histograms, which
  have the same low-end shape and lattice in all 24 tiles. The prefix probes
  suggested that the March 2023 blocks are zero-heavy and rarely saturate.
  The two full 2023-03-01 tiles built here do not confirm this: zeros are
  10.0 % and 11.4 %, and 255 is 1.0 % and 0.9 %. Saturation frequency does
  vary by block, from 0 to 2.7 % of a tile, which may reflect the sensor or
  the land cover.
- Strict v2 may place this skewed small-integer stream near
  `hprc_revio_fiberseq_hifi_pulse_width_u8` or photon-event PHA families.
  No other fields are bundled to change that.
- The listing and `3dm_meta.zip` are republished weekly. Re-runs fail if
  NRW re-delivers a pinned tile (different size, timestamp or sha256).

## Scripts

- `download.sh`: listing, meta zip, PDFs, then the 24 tiles (resumable curl
  with `.part` files and an outer retry loop), each validated before rename.
- `build.sh`: local only. Self-tests, re-validation, then a parallel decode
  (`JOBS` env var; default min(24, cpu/2)).
- `verify.sh`: independent whole-file re-decode and comparison.
- `discover.sh`: how `sources.tsv` was produced (small metadata requests
  only).
