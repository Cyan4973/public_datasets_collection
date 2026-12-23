# ESO VISTA/VIRCAM UltraVISTA raw Ks exposures, detector 1 (int32)

40 raw science exposures from UltraVISTA, the ultra-deep near-infrared survey of the COSMOS
field. They were taken with VIRCAM on the 4.1 m VISTA telescope at Paranal, under ESO
programmes 179.A-2005 (2009-2017) and 198.A-2003, "Completing the legacy of UltraVISTA"
(2017-2021). All use the Ks filter with DIT = 10 s and NDIT = 6. Each sample is the complete
2048 x 2048 image of detector 1 (extension `DET1.CHIP1`, the same physical chip `ESO-Virgo35`
in every frame). The values are native BITPIX-32 counts, losslessly Rice-decoded and written
as little-endian int32.

- Source: ESO Science Archive Facility, `https://dataportal.eso.org/dataportal_new/file/<dp_id>`
  (served as `<dp_id>.fits.fz`, CFITSIO tile-compressed). Frames are selected with the ESO TAP
  service (`https://archive.eso.org/tap_obs/sync`, table `dbo.raw`).
- License: CC BY 4.0. The ESO data access policy
  (https://archive.eso.org/cms/eso-data-access-policy.html) says: "All data in the ESO archive
  retain ESO's copyright, and are distributed according to the terms of the Creative Commons
  Attribution 4.0 International license (CC BY 4.0)". It adds that raw and processed files
  "may be distributed by third parties ... Credit to the ESO provenance of the data must be
  acknowledged, and the file headers preserved." `download.sh` re-checks these sentences.
  Science frames have a proprietary period. Every pinned frame's TAP `release_date` is in the
  past (the latest is 2021-11-30), and both `discover.sh` and `download.sh` fail on a future
  release date.
- **Credit line (CC BY 4.0 attribution):** *Based on observations collected at the European
  Organisation for Astronomical Research in the Southern Hemisphere under ESO programmes
  179.A-2005 and 198.A-2003 (UltraVISTA). Data obtained from the ESO Science Archive Facility.*
  UltraVISTA: McCracken et al. (2012), A&A 544, A156. The samples are decoded pixel arrays.
  The original files and their headers stay at ESO under the dp_ids, which the index records
  for every sample, together with the byte range and source SHA-256.
- Scope: 40 frames spread over 2009-12 to 2021-11 (13 calendar years, 81 months with data).
  That is 167,772,160 values and 671,088,640 primary bytes. The download is
  281,450,880 bytes, 6.4% of the 4.38 GB full files, plus a 30 KB policy page.

## What the values are

VIRCAM has 16 Raytheon VIRGO 2048 x 2048 HgCdTe detectors, read by an ESO IRACE
controller. In this setup each exposure is NDIT = 6 sub-integrations of DIT = 10 s. Each
sub-integration is double-correlated (`DET NCORRS NAME = Double`: reset, read, read,
difference). The controller sums the six on board into one 32-bit frame per detector, and the
archive stores that sum unchanged: no bias, dark, linearity, reset-anomaly, flat or sky
correction. In Ks (2.15 um) the frame is dominated by thermal and airglow sky. Measured on 4
probe frames (2009-12, 2013-06, 2018-01, 2021-11), decoded with both decoders and checked
against the archived ZDATASUM:

| frame | median | p1 | p99 | min | max | < 0 | > 65535 | distinct |
|---|---|---|---|---|---|---|---|---|
| 2009-12-15 | 81,351 | -719 | 86,470 | -23,810 | 196,022 | 1.17% | 98.2% | 57,904 |
| 2013-06-06 | 99,435 | -1,368 | 105,191 | -13,686 | 194,155 | 1.25% | 98.3% | 58,252 |
| 2018-01-22 | 117,482 | -707 | 123,715 | -24,744 | 196,815 | 1.20% | 98.3% | 62,996 |
| 2021-11-30 | 105,739 | -1,135 | 111,761 | -25,065 | 200,906 | 1.25% | 98.3% | 58,671 |

The most common value in every frame is exactly 0, at about 0.25-0.27% of pixels (dead
pixels and reset-anomaly regions). The next most common values are near the sky level, each
under 0.03%. Besides the sky, a frame holds read noise, Poisson noise, the detector's
pedestal and reset-anomaly structure, sparse stars and galaxies (saturated cores near 2e5),
hot pixels, and negative codes. The sky level varies from frame to frame with the night,
airmass, moon and epoch. That spread is a property of the material, not a selection lever.
`build.sh` records each frame's median, p1, p99, extremes, negative/zero/above-65535 counts
and distinct values in the index and in `filtered/<id>/ingest_stats.json`.

The 32-bit width is native and used. The sum of six Ks sky reads is above 65535 in about 98%
of pixels in every probe frame, including the darkest (2009), and the negative codes need a
signed type. Values are neither clipped nor offset.

Realized over all 40 built frames (from `index/<id>/samples.jsonl`, re-derived by verify):
median 68,083-127,158 (median of medians 95,287); p1 -1,368 to 0; p99 72,595-133,938; min
-30,792 to -11,808; max 190,892-200,906; negative pixels 40,978-52,631 per frame (0.98-1.25%);
exact zeros 10,202-11,427 (mode share 0.24-0.27%); above 65535 in 89.98-98.32% of pixels;
51,211-69,262 distinct values. The darkest frame (2018-12-22, median 68,083) is the only one
with fewer than 98% of pixels above 65535 (90.0%). It was kept, because the selection was fixed
before any pixel was looked at. The negative count drops to about 41k-51k in frames from 2016-01 to
2019-04, compared with about 52k in 2009-2015 and from 2019-12 on. This reflects a change in the detector's
cosmetic and reset-anomaly state over time, not selection.

## Why one detector per file

A raw VIRCAM file holds 16 independent detector images, each its own FITS extension with its
own chip ID, gain, bias pedestal, reset-anomaly pattern and cosmetics. The natural record is
one detector image: the archive stores each detector as a separate extension, and the
pipeline calibrates each one separately. Taking all 16 would be 16 sibling detectors of one
regime and would put 16 near-clones of one exposure in the corpus. Instead the recipe takes
one fixed detector (extension 1, `DET1.CHIP1`, chip `ESO-Virgo35`) from 40 exposures spread
over 12 years. Each sample is a whole detector image, not a tile. The fixed chip keeps
the gain chain constant, so frames differ only by sky, field and epoch.

## Regime and selection

`discover.sh` runs this query on `dbo.raw`:

```
instrument='VIRCAM' AND dp_cat='SCIENCE' AND filter_path='Ks' AND det_dit=10.0 AND det_ndit=6
AND (prog_id LIKE '179.A-2005%' OR prog_id LIKE '198.A-2003%')
```

On 2026-12-23 it returned 33,379 rows (CSV SHA-256 `9c8696ec...e16c1`) over 81 calendar months
from 2009-12 to 2021-11. All UltraVISTA Ks frames use DIT 10 s and NDIT 6, apart from 25
DIT 1.0011 s frames that are excluded. The selection rule in `scripts/discover_select.py` uses
TAP metadata only and was fixed before any pixel was looked at:

1. Sort the months that have qualifying frames. With M = 81, take month indices
   `round(i * 80 / 39)` for i = 0..39, which spreads 40 months evenly and includes the first
   and last.
2. In each selected month, sort the frames by dp_id and take the middle one (`len // 2`).
   Fallbacks (middle+1, middle-1, ...) would be used only if the header check rejected the
   pick. None was needed: all 40 picks passed.

No content filter is applied, such as "median above 65535". The build's sanity checks (at
least 10,000 distinct values, mode share at most 5%, median at least 1000, range at least
1000) are fatal if violated, never a skip. They hold by a wide margin on all 40 frames.

Header regime, checked in download, build and verify: primary `INSTRUME VIRCAM`,
`ESO DPR CATG SCIENCE`, `ESO INS FILT1 NAME Ks`, `ESO DET DIT 10.0`, `ESO DET NDIT 6`,
`ESO DET NCORRS NAME Double`, `ESO OBS PROG ID` 179.A-2005* or 198.A-2003*, `ARCFILE` = dp_id;
extension 1 `EXTNAME DET1.CHIP1`, `ESO DET CHIP NO 1`, `ZCMPTYPE RICE_1`, `ZBITPIX 32`,
`BLOCKSIZE 32`, `BYTEPIX 4`, `ZTILE1 2048`, `ZTILE2 1`, `ZNAXIS1/2 2048`, DIT/NDIT repeated.
None of `BZERO`, `BSCALE`, `BLANK`, `ZQUANTIZ`, `ZSCALE`, `ZZERO`, `ZBLANK`, `ZDITHER0`
or `THEAP` may be present. Programmes in sample: 179.A-2005 runs A-O (27 frames) and
198.A-2003 runs A-F (13 frames). Objects are the six UltraVISTA pawprints (paw1-paw6) of
COSMOS.

## Download (bounded byte prefix)

Each raw `.fits.fz` is about 110 MB (16 detectors). `download.sh` fetches only bytes
`[0, extent)`, where `extent = ext1 header end + padded(NAXIS1*NAXIS2 + PCOUNT)` to 2880,
computed from the parsed headers at discovery and pinned in `sources.tsv`. Every observed
`extent` is between 6.84 and 7.24 MB. Transfers are sequential (ESO allows at most 5
concurrent). A missing tail is re-requested with `Range: bytes=<have>-<extent-1>` and appended
to a `.part` file. HTTP 206 is required, `--max-filesize` guards against a full-file 200
answer, and stalls are detected with `--speed-limit 1024 --speed-time 120` (no `--max-time`).
Each prefix must match the pinned header SHA-256, exact length, zero padding, DATASUM
(compressed table), ext1 CHECKSUM and pinned ZDATASUM. The plan
(`downloads/<id>/download_plan.tsv`) records each prefix SHA-256.

## Conversion

The decoder follows CFITSIO `fits_rdecomp` for 32-bit integers, in pure standard-library
Python. It reads the 2048 `(nelem, offset)` descriptors of the `1PB` column, checks that the
heap tiles are contiguous in row order and fully consumed, and Rice-decodes each tile into
one image row of 2048 int32 values. The decoded image must reproduce the archived ZDATASUM
exactly. Output is `samples/<id>/vircam_chip1_ks_ndit6_sum_counts_i32/<dp_id>.i32` (':' in
the dp_id becomes '-'), 2048 x 2048 little-endian int32 in FITS order (column fastest),
16,777,216 bytes each.

`verify.sh` does not import the build code. It has its own header walker, checksum routine
and a byte-wise integer port of `fits_rdecomp`. It re-decodes every tile, requires byte
identity with the samples, recomputes ZDATASUM from the emitted little-endian samples, and
re-checks statistics, index, plan, pins and manifest totals.

`scripts/selftest.py`, run by `build.sh`, checks both decoders against a port of CFITSIO
`fits_rcomp`, covering every block code from -1 to 25, 32-bit wraparound, short final blocks
and truncated or over-long tiles. It also runs both FITS paths on a synthetic 2048 x 2048
RICE_1 prefix with 13 off-regime mutations, all of which must be rejected.

## Novelty and breadth

There is no VIRCAM, VISTA or UltraVISTA recipe, registry entry or downstream family.
`novelty.py --terms vircam vista ultravista` finds only unrelated PulmoVista and Vista Medical
datasets. The accepted ESO recipes are HARPS flats (u16), ESPRESSO (f64), GRAVITY (f64),
PIONIER (i16) and CIAO (f32). The existing integer co-add families are space cameras (Kepler
FFI, TESS TPF, PSP/WISPR). This one is a ground-based wide-field NIR survey with a thermal
and airglow sky. An early Strict v2 gate (`zlsim.py gate`) on the 4 probe frames returned
verdict OK, not redundant. The nearest family is at fdist 0.34
(`ourairports_elevation_ft`, d_bf 0.12). Kepler, TESS and WISPR are not among the 10 nearest
families, so all of them are at fdist ≥ 0.34. Best depth-3 ratio 2.44 (top op `delta_int`),
production gap -0.33%. Re-run on the full 40-frame build (2026-12-23): verdict OK, not redundant,
no sibling clones or fill or interleave warnings. Best ratio 2.47 (`zl.delta_int`), production
geomean 2.47 (gap -0.31%), mode share 0.24%. Nearest neighbours: `ourairports_elevation_ft`
(fdist 0.31, d_bf 0.11), `geonames_dem_i32` (0.37), `mosaic_tls_z_i32` (0.42) and SDO/AIA
synoptic i32 (0.46). Kepler, TESS and WISPR are again absent from the nearest neighbours.

## Note on the programme ID

The candidate card named "UltraVISTA (179.A-2006)". TAP shows that 179.A-2006 is VIDEO
(VISTA Deep Extragalactic Observations), and that VIDEO's Ks frames stop in 2017. UltraVISTA
is 179.A-2005, continued as 198.A-2003. The recipe follows the dataset ID: UltraVISTA, one
field, 2009-2021. It does not reach 2023, because UltraVISTA has no Ks frames after 2021-11.

## Files

- `discover.sh`, `scripts/discover_select.py`: author-time TAP query, selection, header probes
  (produce `sources.tsv`).
- `download.sh`: range fetch plus validation; `build.sh` / `scripts/build.py`: decode and emit;
  `verify.sh` / `scripts/verify.py`: independent re-derivation.
- `scripts/vircam_fits.py`: FITS/Rice helpers used by download and build.
