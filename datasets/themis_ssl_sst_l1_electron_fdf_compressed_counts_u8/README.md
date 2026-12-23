# THEMIS-A SST L1 Electron Full Distributions: Native 8-bit Compressed Counts (64 look directions x 16 energies per spin), One Sample per Day, UInt8

This recipe collects the native `CDF_UINT1` onboard-compressed count codes
of the THEMIS-A Solid State Telescope (SST) electron sensors. THEMIS is a NASA
MIDEX mission run by UC Berkeley SSL. The source is the Level-1 daily file
`tha_l1_sst_YYYYMMDD_v01.cdf` (THEMIS SOC). The variable is `tha_sef_064`,
the "SST electron full distribution" in 64-angle mode. Each record is one
single-spin (~3 s) accumulation: 64 look directions x 16 energy channels of
8-bit compressed counts for energetic electrons (nominally ~25 keV to
~1 MeV). One sample is one UTC day's kept records, in stored order.

## Source

- Server: UC Berkeley SSL THEMIS data tree,
  `https://themis.ssl.berkeley.edu/data/themis/tha/l1/sst/YYYY/tha_l1_sst_YYYYMMDD_v01.cdf`.
  Access is anonymous HTTPS. Range requests return `206` with an exact
  `Content-Range` and an Apache `ETag` (hex size, hex mtime). The NASA SPDF
  mirror timed out through the authoring proxy.
- The directory listings (2026-12-23) hold 353-366 daily files per year
  from 2007 to 2026, 6-66 MB each. Every file in 2014-2025 is `v01`.
- File layout, checked per file:
  - uncompressed single-file CDF v3, **NETWORK (big-endian) encoding**,
    row-major;
  - `tha_sef_064`: `CDF_UINT1`, dims `[64,16]`, stored in plain VVRs (CPR
    offset `-1`, no compression flag, in every probed file 2008-2025),
    FILLVAL 255, VALIDMAX 255, UNITS `Ccounts`, DEPEND_1
    `tha_sst_064_angleno` (1..64), DEPEND_2 `tha_sst_energno` (1..16);
  - per-record scalars with the same MaxRec: `tha_sef_064_nspins` and
    `tha_sef_064_config` (`CDF_UINT2`), `tha_sef_064_atten` (`CDF_UINT1`),
    `tha_sef_064_time` (`CDF_DOUBLE`, Unix seconds).
- The `CATDESC` of `tha_sef_064` reads `[ADC UNITS ONLY] L1 SST  Ion FDF
  compressed counts`. The ion variable `tha_sif_064` carries the same text,
  so this is a master-CDF copy-paste. In the THEMIS naming, `sef` is the
  electron (foil-side) full distribution and `sif` the ion one. The recipe
  relies on the variable name and only checks that the CATDESC contains
  "FDF compressed counts".

## Instrument modes and the era

The authoring probes read `nspins`/`atten` of `tha_sef_064` on the 15th of
January, April, July and October for every year 2008-2025 (72 files):

| period | `tha_sef_064` content |
|---|---|
| 2008 to early 2009 | ~500-700 records per day, all 32- or 64-spin accumulations |
| 2009-04 to 2014-01 | 12k-29k records per day, ~98% single-spin; `atten` switches between 5 and 10 (attenuator operations, often closed for half the day) |
| 2014-04 to 2025-10 | 9k-28k records per day, ~98% single-spin (`config` 21761), ~1-2% 64-spin (`config` 577); `atten` = 5 in **every** record |

Attenuator closures change the effective geometric factor. Mixing them in
would mix two count scales for the same flux. The 64-spin records hold about
64x the counts of a single-spin record. So the recipe takes one regime only:
**2014-04-01 .. 2025-12-31**, and per record `nspins == 1`, `atten == 5`,
`config == 21761`. The 32- and 128-angle variants (`tha_sef_032`,
`tha_sef_128`) are empty in the probed files and are not used.

## Day selection (`discover.sh`, metadata and small probes only)

`scripts/discover.py` targets 36 days evenly over the 4,293 calendar days of
the era: target k is day `floor((2k+1)*4293/72)`. For each target it screens
days at offsets 0, +1, -1, +2, -2, ... up to ±75 days, 6 at a time, and
keeps the first day in that order that meets all of these:

1. it is listed;
2. it passes every identity and layout check;
3. it has at least 10,000 records passing the record policy;
4. its estimated zero fraction is at most 0.75. The estimate uses 24 probe
   blocks of 16 KiB spread evenly over the `tha_sef_064` VVR, each holding
   15 whole records, and counts only policy records.

Rule 4 exists because large parts of the year are dominated by zeros, with
≥25 keV electrons absent for most of the day. THEMIS-A's apogee local time
precesses once a year. During dayside-apogee seasons the spacecraft sits in
the magnetosheath and solar wind for most of each orbit. There are also long
stretches (all 29 screened days of 2020-12 and all 17 of 2021-01, estimates
0.80-0.94) in which only the lowest and highest energy channels are
regularly nonzero. Including those days would put many samples above the
corpus fill warning (one value ≥ 80%).

The rule biases the selection toward magnetotail and dawn/dusk seasons.
Every selected day still includes radiation-belt passes. The build applies
the real cut on the full day: a day whose kept values are 80% or more zeros
is skipped and recorded.

Final discovery run (2026-12-23):

- 342 candidate days screened:
  - 35 failed rule 3, mostly days with data gaps (fewer than 10,000
    `tha_sef_064` records);
  - 177 of the remaining 307 exceeded the 0.75 estimate.
- Result: 36 days from 2014-05-30 to 2025-11-02, 2-4 per year, all twelve
  years 2014-2025. Shifts from the targets run from -37 days (2020-12-09
  becomes 2020-11-02) to +11 days.
- Estimated zero fraction 0.46-0.75.
- Per day: 10,590-26,760 `tha_sef_064` records, 10,283-26,712 policy
  records.
- Files total 1,526,164,370 bytes. The `tha_sef_064` payload is 661,429,248
  bytes, of which 654,124,032 are policy records (before 255 drops).
- Control day: 2017-01-08, the smallest file at 27,073,118 bytes.
- Expected transfer is about 0.73 GB: payload plus about 1 MB of metadata
  per day plus the control file.
- Discovery itself read about 0.4 GB of probe ranges, mostly sample blocks
  of rejected candidates.
- `sources.tsv` SHA-256 is enforced by `scripts/themis_sst.py`.

## What is emitted

One primary series, `tha_sst_electron_full_dist_64x16_codes_u8`, one sample
per selected day:
`samples/<id>/tha_sst_electron_full_dist_64x16_codes_u8/<year>/tha_l1_sst_<date>_sef064_codes.bin`.

- Shape `kept_records x 64 x 16`, uint8, row-major: record, then look
  direction, then energy channel, with energy fastest. This is the stored
  order. Records are not reordered or resampled.
- **The values are onboard-compressed codes, not counts.** The code is
  monotone in counts: exact at low counts, logarithmic at high counts. The
  recipe does not decompress or widen it.
- **Probe value character**, full days, policy records:

  | day | zero fraction | max code | distinct codes | zlib ratio |
  |---|---|---|---|---|
  | 2015-01-15 | 0.548 | 93 | 94 | 3.2 |
  | 2018-07-15 | 0.527 | 86 | 87 | 3.0 |
  | 2022-04-15 | 0.477 | 181 | 108 | 2.7 |
  | 2025-01-15 | 0.690 | 89 | 90 | 3.9 |

  Within a day, solar wind and sheath stretches are 85-99% zeros, and
  radiation-belt passes are ~2% zeros with codes 70-180.

### Missing values and drops (counted per sample in the index)

- `dropped_nspins_records`: records with `nspins != 1` (64-spin
  accumulations).
- `dropped_atten_records`, `dropped_config_records`: should be 0 in the era
  and are counted if not.
- `dropped_fill255_records`: records holding the FILLVAL code 255. In the
  probes, 255 appears in about one single-spin record per day (and in some
  64-spin records), always next to codes in the 140-250 range. It behaves
  like the saturated top code, not a gap fill. Those records are dropped
  whole, and the output contains no 255. As a result, the most intense
  saturated spins are slightly under-represented.
- Exact 0 is a genuine zero-count bin and is kept. The index has
  `zero_fraction` and `mode_share` per sample.

## Download (`download.sh`)

1. Runs the synthetic self-test, then fetches and checks the license
   evidence (below).
2. Liveness check: a one-byte range GET returns 206.
3. A range plan over 64 KiB blocks. In each round, every unfinished day
   reports the blocks its parser needs next: CDR/GDR, zVDR chain, attribute
   chain, support-variable VXRs and VVRs, the `tha_sef_064` VXR tree (every
   used entry, every `VXRnext`, child VXRs), and finally its VVR payload.
   Contiguous blocks are coalesced into GETs of at most 4 MiB. Each
   response must carry the pinned `ETag` and the exact `Content-Range`, so
   all ranges provably come from the pinned file version. Re-runs resume at
   range granularity.
4. Control: the complete file of the pinned day with the smallest file is
   fetched with resumable `curl -C -` and stall-based limits. Its size and
   ETag are checked.
5. Inventory: decodes every day and checks identity and layout. Each day's
   `tha_sef_064` record count and policy-record count must match
   `sources.tsv`, and so must its SHA-256 (the `sef064_sha256` column, the
   hash of all MaxRec+1 decoded records before the record policy, was
   filled from `download_inventory.json` after the first driver download on
   2026-12-23 and `sources.tsv` was re-pinned). For the control day, the
   cached ranges must equal the whole file, and the range decode must equal
   the whole-file decode.

Transfer is roughly the `tha_sef_064` payload (kept and dropped records)
plus about 1 MB of metadata per day, plus the control file. That is about
40% of each file.

## Build and verify

- `build.sh`: self-test, then decode, apply the record policy, write the
  samples, `index/<id>/samples.jsonl` and
  `filtered/<id>/ingest_stats.json` (totals and skipped days).
- `verify.sh`: self-test, then `scripts/verify_samples.py`, which
  re-derives each sample with an independent CDF walk (its own
  zVDR-by-name search, recursive VXR walk and support-variable decode),
  byte-compares and recomputes every index field. It rejects samples with
  255, partial records, fewer than 8 distinct codes, zero fraction ≥ 0.80,
  or duplicates. It also re-derives the skip list, requires all twelve years
  2014-2025, checks the manifest totals, and checks that the whole control
  file decodes identically to its ranges.
- `scripts/selftest.py` builds NETWORK-encoded synthetic CDFs with
  `tha_sef_064` split into four VVR leaves, written in reverse order with
  junk between them, behind a `VXRnext` chain whose last VXR points to a
  child VXR with two used entries and one unused slot. It checks the
  whole-file decode, a 512-byte-block sparse plan loop, the record policy's
  exact drop counts and the independent verifier. It also checks that GZIP
  compression, wrong dims, wrong type and a wrong `Logical_file_id` are
  rejected.

## License

CC0 1.0. THEMIS is a NASA-led mission. The NASA Science Data license page
says that, unless a data file carries a restrictive notice or license, data
from NASA-led missions are licensed as Creative Commons Zero, with no
restrictions on use. Supporting records:

- The DataCite record of the THEMIS-A SST DOI `10.48322/99yq-8g75` (an
  SST-derived product of the same instrument) has rightsIdentifier
  `cc0-1.0`.
- Its SPASE record declares CC0-1.0 and states that CC0 "is the Creative
  Commons license applicable to all publicly available NASA Heliophysics
  data products".
- The L1 raw files have no DOI of their own.

In-file and team notices:

- The global attribute `Rules_of_use` is `Open Data for Scientific Use`.
- The THEMIS "Data Policy and Credits" page says "Data are free for
  scientific publications" and asks for the acknowledgement: "We
  acknowledge NASA contract NAS5-02099 and V. Angelopoulos for use of data
  from the THEMIS Mission ... D. Larson and the late R. P. Lin for use of
  SST data".

These read as an open-data notice and a credit request, not as a
restrictive license. The same `Rules_of_use` text appears in the accepted
FAST ESA recipe. `download.sh` re-checks the three CC0 statements on every
run.

## Novelty

`novelty.py` finds no THEMIS SST family, and no other family from the
`themis.ssl.berkeley.edu` archive. The nearest regimes in the corpus are:

- the FAST ESA raw count codes (an electrostatic analyzer, 32x96 per sweep,
  in the auroral zone);
- the POES SEM-2 MEPED compressed count codes (a few integral channels per
  readout).

This recipe is a different instrument: a solid-state telescope. It has a
different layout (64 look directions x 16 energies per spin) and a
different orbit regime (equatorial, 1.5-13 RE). Strict v2 pre-check on four
probe days (2015-01-15, 2018-07-15, 2022-04-15, 2025-01-15) gave verdict
**OK**:

- best_bf 4.29, top op `zl.sparse_num`, production gap -1.3%;
- nearest family DWD hourly sunshine minutes u8 (fdist 0.286, d_bf 0.35);
- FAST and POES are not among the nearest neighbors;
- mode_share 0.749, below the 0.80 fill warning.

Build phase (2026-12-23), full realized output (36 samples, 654,105,600
bytes, no day skipped): `zlsim.py gate` verdict **OK**, best_bf 6.10, top
op `zl.sparse_num`, production gap -0.64%, mode_share 0.725, no fill,
sibling or interleave warnings. Nearest family is again DWD hourly
sunshine minutes u8 (fdist 0.344, d_bf 0.69). The nearest by d_bf, NBM
ceiling probability u8 (d_bf 0.03), is far in features (fdist 0.47). FAST
ESA and POES MEPED are not among the ten nearest. `gate.py` passes with no
warnings.

Realized drops over all 36 days: 645,927 source records, 638,775 kept;
7,134 dropped for `nspins != 1`, 0 for attenuator, 0 for configuration,
and 18 for code 255 (528 values of 255 in those records). Per-sample zero
fraction ranges from 0.451 to 0.749; sample sizes range from 10.5 MB to
27.4 MB.
