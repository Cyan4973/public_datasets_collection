# THEMIS-A L1 Filter Bank (FBK) on the SCM1 Search Coil: Native 8-bit Wave-Amplitude Codes, Five Bands as Separate Series, One Sample per Day per Band, UInt8

This recipe collects the native `CDF_UINT1` filter-bank amplitude codes of
the THEMIS-A Digital Fields Board (DFB). THEMIS is a NASA MIDEX mission run
by UC Berkeley SSL. The DFB filter bank splits a field signal into six
log-spaced frequency bands, averages each band over the 4 s survey cadence
and telemeters it as an 8-bit quasi-logarithmic code. In the Level-1 daily
file `tha_l1_fbk_YYYYMMDD_v01.cdf`, zVariable `tha_fb2` holds those codes for
filter-bank source #2, which is the search-coil magnetometer axis SCM1
(`tha_fb2_src = 9`). The recipe keeps bands 2-6 (band centres 572, 144.2,
36.2, 9.05 and 2.26 Hz). Each band is written as its own homogeneous uint8
series, with one sample per band per selected UTC day.

## Source

- Server: UC Berkeley SSL THEMIS data tree,
  `https://themis.ssl.berkeley.edu/data/themis/tha/l1/fbk/YYYY/tha_l1_fbk_YYYYMMDD_v01.cdf`.
  Access is anonymous HTTPS. Responses carry an Apache `ETag` (hex size, hex
  mtime), and range requests return `206`.
- Directory listings (2026-12-24): 305 files in 2007, 354-366 per year in
  2008-2024 and 5 in 2025, all `v01`. Files are 72-575 KB, typically
  0.52-0.57 MB.
- File layout. The self-test and 68 probe files spanning 2007-2024 show:
  - uncompressed single-file CDF v3, **NETWORK (big-endian) encoding**,
    row-major;
  - `tha_fb2` and `tha_fb1`: `CDF_UINT1 [6]`, plain VVRs, FILLVAL 255, UNITS
    `ADC`. CATDESC is `[ADC UNITS ONLY] Source #2, Raw Spectra` (`#1` for
    `tha_fb1`);
  - one `tha_fbk_hed` (16 header bytes) and one `tha_fb2_src` per
    **256-record header block**, with its time in `tha_fbk_hed_time`. Every
    file is a whole number of data blocks (21,504 records = 84 blocks on a
    typical day). A header can exist without its data block: in the
    full download this happens once, in 2008-07-14 (83 headers, 82 data
    blocks; header 1 has src 0 and no records). The recipe therefore pairs
    each data block with the single header whose `tha_fbk_hed_time` lies
    within 1 s of the block's first `tha_fbk_time` (offset is -0.09 s for
    171,805 blocks and +0.91 s for 23). It does not pair them by index. In the
    other 2103 files the pairing is the identity. Unpaired data blocks are
    dropped (none in the download), and `ingest_stats.json` counts unpaired
    and shifted blocks for each day;
  - `tha_fbk_time` (`CDF_DOUBLE`, Unix seconds) per record, with 4.000 s
    spacing inside blocks;
  - `tha_fbk_srcchar` = `v1..v6, e12dc, e34dc, e56dc, scm1, ...`, so source
    index 9 is `scm1`;
  - `tha_fbk_fcenter` = 2689, 572, 144.2, 36.2, 9.05, 2.26 Hz. The CDF
    label strings say `1390-Hz 316-Hz 80-Hz 20-Hz 5-Hz 1.2-Hz`; the recipe
    names bands by `tha_fbk_freqno` and `tha_fbk_fcenter`.
- Files have no padding records. Screener pitfall (1) was checked: every
  record of every probe file has a finite time, and records fill each file
  exactly. The realized record count per day is in `ingest_stats.json`.
- `Logical_file_id` is the file stem, or `tha_l1_fbk_00000000_v01` in files
  written by an older SOC run (most 2007-2011 files). Both are accepted.

## What the probes showed and the policy that follows

Probe set: 52 days spaced ~150 days apart over 2007-2024, plus 16 targeted
days (2008-2024, 2013-09..2014-01).

| finding | evidence | policy |
|---|---|---|
| 2007 commissioning: DFB config byte 12 of `tha_fbk_hed` is 0x00 / 0x14 / 0x24 until early Aug 2007, then 0x32 for the rest of the mission | 2007-02-24..2007-07-26 vs 2007-08-24 onward | keep only blocks with config 0x32; selection starts 2007-08-01 |
| perigee blocks with config **0x08** (1-11 per day from 2013 on), with different band levels (band 6 ~185, band 5 ~130) | most post-2013 days | dropped: a separate DFB state |
| `tha_fb2_src` = 6 (e12dc) instead of 9 on a few days in late Sep 2013 | 2013-09-25 and 2013-09-29 all-src-6; 2013-09-15 and 2013-10-05 src 9 | keep only src 9 blocks; days with none are skipped and reported |
| **corrupted telemetry stretches**: inside one 256-record block, 8-118 rows of noise with codes up to 255 (FILLVAL), mirrored in `tha_fb1`, usually preceded by all-zero rows. About one block every two days. This is the cause of the "all 256 codes" on 2024-05-31 (block 78) | 16 such blocks in 52 days; legitimate codes never exceed 216 | drop a whole block if any `tha_fb2` or `tha_fb1` code is > 220 |
| all-zero six-band records, adjacent to corrupted blocks | 41 records in 62 days | dropped (a genuine record always has nonzero bands) |
| speed-select byte 14 = 0x20 in every probed block | all probes | required (0x20) |

Per day, all bands are skipped together if fewer than 1,024 records remain,
or if any kept band has fewer than 8 distinct codes or one code at ≥ 95%.
Every drop and skip is counted in `filtered/<id>/ingest_stats.json` and
re-derived by `verify.sh`.

Some days show bands 2-3 sitting on an elevated floor (~66-70 instead of
~33-40) for the whole day, e.g. 2010-01-18 and 2024-02-09. The header
config and speed are unchanged and the compression law is the same, so these
days are kept as natural background variability. They are not split out.

## Why five separate band series, and why band 1 is excluded

Screener note (4) asked for the stored record x band order. The interleave
advisory was run on the probe days, and so was a de-interleaved
alternative:

- **Record x band (stored order):** Strict v2 verdict OK, best_bf 1.79, top
  op `zl.field_lz`, **interleave warning at lag 6** (median lag-6 diff is
  7.4% of the lag-1 diff). The six bands have very different levels; band 1
  sits near 53-74, the others near 20-50.
- **One series per band:** all six verdict OK, **no sibling clones**, no
  redundant series. Best_bf is 10.8 / 3.53 / 2.81 / 2.41 / 1.92 / 1.73 for
  bands 1..6, about 2.67x combined against 1.79x interleaved. Top ops are
  `range_pack` and `delta_int`, and the production gap is -2.9..+0.9%.

So the bands are distinct regimes (different floors, dynamic ranges and
burst statistics), and the stored rows interleave six heterogeneous
components. Following the repository's single-component rule, the recipe
de-interleaves them. Splitting does not create clones.

**Band 1 (2689 Hz) is excluded.** Its day stream is dominated by the
instrument floor code: 45-91% of a day's values, median ~70%. The floor
code drifts slowly from 53 (2007) to 74 (2024). Band 1 triggered the corpus
fill warning (mode share 0.83) in the pre-check. The other five bands carry
the wave dynamics, with per-day mode shares of 0.03-0.71.

## Day selection (`discover.sh`, listings and HEAD requests only)

Every third calendar day counted from 2007-08-01 (day offset % 3 == 0)
through 2024-12-31, among the listed files. Unlisted days are not
substituted. This gives **2104 days, 1,116,827,645 bytes**, pinned in
`sources.tsv` with size, ETag and Last-Modified. The SHA-256 of
`sources.tsv` is enforced by `scripts/themis_fbk.py`. `discover.sh` writes
the per-file SHA-256 column as `-`. It was filled on 2026-12-24 from
`downloads/<id>/download_inventory.json` after the first full download
(spot-checked against the files on disk), and the `sources.tsv` pin was
updated to `8a3e5cf4…b63768`. Download, build and verify all check every
file's SHA-256. `discover.sh` re-run on 2026-12-24 reproduced the authoring
list exactly (the date, size, ETag and Last-Modified columns).

Sizing: the whole population (~6,300 days since 2007-08) would yield about
0.65 GB of primary output for five bands. Every third day gives about
215 MB (about 43 MB per band series). That is enough for downstream
sub-sampling without approaching the 1 GB cap.

## What is emitted

Five primary series, one file per selected day per band:
`samples/<id>/<series>/<year>/tha_l1_fbk_<date>_scm1_band<k>.bin`.

| series | `tha_fbk_freqno` | centre (Hz) | probe character |
|---|---|---|---|
| `tha_fbk_scm1_band2_572hz_codes_u8` | 2 | 572 | floor ~32-35 (some days ~66), chorus/hiss bursts to ~170 |
| `tha_fbk_scm1_band3_144hz_codes_u8` | 3 | 144.2 | floor ~36-40, ELF enhancements |
| `tha_fbk_scm1_band4_36hz_codes_u8` | 4 | 36.2 | floor ~44-50, plasma-sheet/sheath turbulence |
| `tha_fbk_scm1_band5_9hz_codes_u8` | 5 | 9.05 | broad (floor ~20-40), perigee rise to ~130 |
| `tha_fbk_scm1_band6_2hz_codes_u8` | 6 | 2.26 | broadest (180+ codes/day), spin-tone leakage to ~190 near perigee |

- Each sample is a 1-D uint8 time series: one code per kept 4 s record, in
  stored time order. Typically ~20,000-21,700 values, which is one day.
- All five series of a day share the same kept records, so they are aligned
  record for record.
- **The values are the onboard compressed codes**, monotone in amplitude.
  They are not decompressed or calibrated.

## Realized output (full build, 2026-12-24)

- 2104 source days, 43,988,480 source records in 171,830 data blocks
  (171,831 headers; 81 data blocks shifted by one header, all on 2008-07-14;
  0 unpaired).
- Block drops: 868 non-SCM1 (src 6), 3,402 for a configuration other than
  0x32, 711 corrupted (code > 220 in `tha_fb2`/`tha_fb1`), 0 for speed.
  The DFB configurations found in the pinned days are 0x32 (168,428 blocks), 0x08
  (2,964 perigee blocks, 966 days, 2013-08..2024-10), 0x0c (249 blocks,
  2011-03-28..04-06), 0x24 (170 blocks, 2007-08-01/04) and 0x05 (19
  isolated blocks, 2014-2023). Record drops: 10,904 all-zero rows, 0 bad
  times.
- **20 days skipped** (all bands): 2007-08-01/04 (config 0x24 only),
  2007-11-29..12-17 (7 days; src 6, or one SCM1 block only), 2011-03-31/04-03/04-06
  (config 0x0c only), 2013-09-19..10-01 (5 days, src 6 only), and 2013-08-23,
  2021-08-17, 2022-07-10 (band 2 has only 5-6 distinct codes on a short
  remaining day). 11 of these have no SCM1 blocks at all.
- **2084 days × 5 bands = 10,420 samples, 213,436,680 bytes** (42,687,336
  per series). 42,702,440 kept records; values per sample range from 1,024 to 21,760,
  with a median of 20,992. Every year 2007-2024 is present in every series.
- `gate.py`: PASS, no warnings. `zlsim.py gate` (Strict v2) on the full
  output: verdict **OK**. No redundant series, no sibling clones, no fill or
  interleave warnings.

  | band | best_bf | top op | gap % | mode share | nearest (fdist, d_bf) |
  |---|---|---|---|---|---|
  | 2 (572 Hz) | 3.96 | range_pack | -0.2 | 0.54 | Cassini ISS NA DN (0.274, 0.007) |
  | 3 (144 Hz) | 3.24 | sparse_num | -1.9 | 0.40 | Fitbit heart rate (0.242, 0.122) |
  | 4 (36 Hz) | 2.81 | sparse_num | -1.4 | 0.39 | SPED diffraction (0.233, 0.498) |
  | 5 (9 Hz) | 2.27 | sparse_num | -2.1 | 0.21 | SPED diffraction (0.288, 0.711) |
  | 6 (2.3 Hz) | 1.73 | sparse_num | -2.3 | 0.10 | Polar VIS counts (0.238, 0.080) |

  Neither Voyager-1 PWS SA DN nor THEMIS SST u8 is among the 10 nearest
  neighbours of any band.

## Download (`download.sh`)

1. Synthetic self-test, then license evidence (below).
2. Liveness: a one-byte range GET must return 206.
3. One resumable `curl -C -` per day, 6 in parallel, with retries and a
   stall-based speed limit (no `--max-time`). A file is renamed from `.part`
   only after its size, its Apache `ETag` (from the response headers) and its
   CDF v3 magic match the pin. Re-runs skip finished files and resume
   partial ones.
4. Inventory: every file is decoded and checked: identity attributes,
   variable types and dims, uncompressed storage, block alignment,
   `srcchar[9] == 'scm1'`, band centres, first record time inside the UTC
   day. The pinned SHA-256 is checked once filled.
   `download_inventory.json` records per-file SHA-256, record and block
   counts.

Expected transfer: 1,116,827,645 bytes of CDFs, plus ~0.3 MB of license
pages and ~1.6 MB of saved response headers.

## Build and verify

- `build.sh`: self-test, decode, policy, samples,
  `index/<id>/samples.jsonl`, and `filtered/<id>/ingest_stats.json`
  (per-day counts, block source and config histograms, skipped days with
  reasons).
- `verify.sh`: self-test, then `scripts/verify_samples.py`. It uses an
  independent CDF walk (its own zVDR-by-name search, recursive VXR walk and
  support decode) and an independent copy of the block/record policy. It
  then:
  - byte-compares every sample and recomputes every index field;
  - re-derives the skip list;
  - rejects codes > 220, < 1000 values, < 8 distinct codes, a mode share
    ≥ 0.95, duplicates within a series, and stray files;
  - requires every year 2007-2024 in every series;
  - checks the manifest totals.
- `scripts/selftest.py` builds NETWORK-encoded synthetic CDFs with 8 data
  blocks and 8 headers. They cover a good block with one NaN time and one all-zero
  record, a src-6 block, a config-0x08 block, a corrupt block in `tha_fb2`,
  one corrupt only in `tha_fb1`, a speed-0x30 block and a second good block.
  As in 2008-07-14, header 1 has no data, so data blocks 1-6 must pair with
  headers 2-7 by `tha_fbk_hed_time`. Data block 7 matches no header and must
  be dropped.
  `tha_fb2` is split over four VVR leaves behind a VXR chain with a child
  VXR. The test checks exact kept bytes and drop counts in both
  implementations. It also checks that a GZIP-compressed `tha_fb2`, wrong
  dims, wrong type, a wrong `Logical_file_id` and `srcchar[9] != 'scm1'` are
  rejected.
- `scripts/cdfrange.py` is copied unchanged from the accepted THEMIS SST
  recipe (screener instruction: reuse, do not reinvent).
- Dry run on the 62 probe days that fall in the era: build 300 samples,
  verify OK, a deliberately flipped byte is caught. The skips matched the
  2013-09 src-6 days.

## License

CC0 1.0. THEMIS is a NASA-led mission. The NASA Science Data license page
says that, unless a data file carries a restrictive notice or license, data
from NASA-led missions are licensed as Creative Commons Zero, with no
restrictions on use. Supporting records:

- The DataCite record of the THEMIS-A FBK DOI `10.48322/ed7r-tt72`
  ("THEMIS-A: Probe Electric Field Instrument and Search Coil Magnetometer
  Instrument, Digital Fields Board - digitally computed Filter Bank spectra
  ... (FBK)", publisher Space Physics Data Facility) has rightsIdentifier
  `cc0-1.0`.
- Its SPASE record `NASA/NumericalData/THEMIS/A/FBK/PT4S` declares CC0-1.0
  and states that CC0 "is the Creative Commons license applicable to all
  publicly available NASA Heliophysics data products".
- The DOI's access URLs point at the L2 FBK tree. The L1 files used here
  have no DOI of their own and fall under the NASA default.

In-file notices: `Rules_of_use` = `Open Data for Scientific Use`,
`Acknowledgement` = `NASA Contract NAS5-02099`. This is the same wording as
the accepted THEMIS SST recipe, read as an open-data notice and a credit
request, not a restriction. `download.sh` re-checks the three CC0
statements on every run.

## Novelty

`novelty.py` (scout) finds no filter-bank or search-coil family. The THEMIS
L1 tree is used locally only for SST electron compressed counts (u8, a
particle instrument) and MOM ESA pressure words (i32). The nearest corpus
modality is log-compressed wave-receiver DN: Voyager-1 PWS 16-channel
spectrum analyzer u8, with SELENE LRS and EMFISIS at other widths.

Strict v2 pre-check on 45 probe days:

- Stored-order stream: verdict **OK**. Nearest is Boreas lidar intensity
  (fdist 0.276). Voyager-1 PWS SA DN is at fdist 0.34 / d_bf 0.30 (not a
  clone). THEMIS SST is not among the 10 nearest.
- Per-band streams: all **OK**. Nearest fdist 0.22-0.30 (Fitbit heart rate,
  Polar VIS counts, Cassini ISS DN, MEPED codes, SPED diffraction), with no
  clone conditions met.

This is honestly a **new source in a known modality**: a magnetospheric
search-coil filter bank, its first instance in the corpus.
