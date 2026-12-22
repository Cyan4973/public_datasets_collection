# SDO/AIA level-1 171 Å despike pixel lists (JSOC `aia.lev1_euv_12s` `spikes`), int32

When the JSOC pipeline turns an AIA EUV level-0 image into level 1, it
removes "spikes": single pixels and short tracks hit by cosmic rays,
solar-energetic particles or radiation-belt particles. It replaces their
values and stores what it removed in the record's `spikes` segment, an
`NSPIKES x 3` int32 image:

| row | content | emitted |
|---|---|---|
| 0 | linear CCD pixel address `y*4096 + x` of each spike | **yes**, primary `spike_pixel_index_i32` |
| 1 | original (spike) value, DN | no (decoded only for validation) |
| 2 | value after replacement, DN | no (decoded only for validation) |

Row semantics: MSSL solar wiki, page `AIARespike`
(<https://vsolar.mssl.ucl.ac.uk/JSPWiki/Wiki.jsp?page=AIARespike>), which
documents SolarSoft `aia_respike`. It says "The first element gives the
location of the spike as an integer" (converted with `get_ij`, using 4096
for full-disk AIA), "The 2nd element of the array (data[*,1]) is the original
value at the spike location" and "the 3rd element (data[*,2]) is the value
after the spike has been replaced". Background on false positives:
Young et al. 2021, Solar Physics, DOI 10.1007/s11207-021-01929-8.

## The material

- Values are addresses on the 4096 x 4096 CCD lattice, 0 .. 16,777,215.
  They use 24 bits of the int32 and are stored in the pipeline's order.
- Every one of the 38 probed records (2010-2026) holds **three ascending
  runs**, one per despike pass. The first run holds about 75-82 % of the
  spikes. The later runs add neighbours of earlier hits (for example
  `84677` in run 1, then `84678` in run 2).
- Inside a run, the most common steps are +1, +4096, +4095 and +4097:
  particle tracks crossing adjacent pixels. The other steps are wide gaps,
  with a median step of about 4095.
- List length (NSPIKES) in the pinned set: 218 .. 63,431, median 4,683.
  334 of 2,941 records hold fewer than 1,000 spikes. Length follows the
  particle background (solar cycle, SEP storms, radiation-belt passes) and
  CCD aging. That is real variation of a single generation process.

## Scope

- Series `aia.lev1_euv_12s`, `WAVELNTH` 171 only. Other AIA channels and the
  HMI `cosmic_rays` lists are sibling regimes and are excluded.
- Grid: the 00:00 UTC record of **every 2nd day**, on one fixed 2-day grid
  anchored at 2010-05-01 and ending 2026-11-30. `jsoc_info` returned a
  record for 3,011 grid slots. The first one is 2010-05-13, the start of
  the lev1 series.
- Selection rule, applied at author time by `discover.sh`: `WAVE_STR`
  171_THIN, `IMG_TYPE` LIGHT, `LVL_NUM` 1, `QUALITY` 0x00000000,
  1.99 s <= `EXPTIME` <= 2.01 s, and segment dims == `NSPIKES` x 3.
  Dropped:
  - 54 exposures that are not 2.0 s. These are the 2.9 s commissioning
    exposures of 2010-05-13 .. 2010-07-20, plus AEC flare-mode exposures of
    0.28-1.74 s. Spike count scales with exposure time, so these belong to a
    different regime.
  - 9 records with QUALITY != 0.
  - 6 dark or zero-exposure frames.
  - 1 record (2013-05-01) whose NSPIKES keyword (3272) disagrees with its
    segment dims (3282x3).
- Pinned: **2,941 records**, 2010-07-22 .. 2026-11-28, in `sources.tsv`
  (T_REC, T_OBS, FSN, EXPTIME, NSPIKES, SUMS dir at discovery). Per year:
  2010 81 (from late July), 2011-2025 174-183, 2026 165 (to 28 Nov).
- Realized output (build 2026-12-22): all 2,941 pinned records fetched
  (single pass, no 503 retries or moved SUMS directories needed) and built
  with 0 skips: 19,063,823 int32 values = 76,255,292 bytes. That is one
  sample per exposure and natural record, never merged or split. Download:
  2,941 RICE FITS files, 98,677,440 bytes (per-file sizes and SHA-256 in
  `downloads/<id>/fetch_status.tsv`).
- Why every 2nd day: the full daily list (~6,000 records) would also fit
  the cap, but at ~1.2 s per file, plus tape staging for some SUMS units,
  it risks the 6 h download limit. About 76 MB of primary output already
  covers the per-family need.

## Pipeline

- `discover.sh` (author time only) runs 101 sequential `jsoc_info op=rs_list`
  queries over 60-day chunks of the 2-day grid. It applies the selection
  rule and writes `sources.tsv`. It sends no segment GETs and no export
  requests.
- `download.sh`:
  1. Checks `sources.tsv` against its pinned sha256, record count and
     NSPIKES total.
  2. Fetches the CC0 notice and the AIARespike page as evidence
     (warn-only).
  3. Runs a one-byte range liveness GET.
  4. Fetches each file with a paced plain GET from
     `http://jsoc.stanford.edu/SUMxx/...`, which answers 302 to `jsoc1`.
     Each file goes through `scripts/check_payload.py`. JSOC answers HTTP 200
     **with its HTML home page** for a bad path, so the payload check decides,
     not the HTTP code.

  Retries:
  - SUMS units on tape answer 503, or take 8-30 s, until they are staged.
    The probes showed that a later retry answers in about 1 s. Such
    records stay pending and are retried in up to 4 passes, 5 minutes
    apart.
  - A 404 or an invalid payload triggers one single-record `jsoc_info`
    query to re-resolve the moved SUMS directory. FSN, NSPIKES and dims must
    still match the pin. A mock run exercised this path.

  A soft deadline (5.5 h) stops new fetches cleanly. Re-runs resume from
  validated cached files. `downloads/<id>/fetch_status.tsv` records the
  size, SHA-256 and URL path of every file. The run fails when more than
  5 % of the pinned records are missing.
- `build.sh` runs `scripts/selftest.py`, then `scripts/build.py`, which
  decodes with `scripts/aia_spikes.py`.
- `verify.sh` runs `scripts/verify.py`, which re-derives every sample with
  its own header walker, its own checksum and a byte-wise port of CFITSIO
  `fits_rdecomp`. It does not import `aia_spikes.py`.

### Decode

Each file contains:
- an empty primary HDU;
- a `BINTABLE` with `ZIMAGE=T`, `ZBITPIX=32`, `ZNAXIS1=NSPIKES`,
  `ZNAXIS2=3`, `ZTILE1=NSPIKES`, `ZTILE2=1` (one tile per row),
  `ZCMPTYPE='RICE_1'`, `BLOCKSIZE=32`, `BYTEPIX=4`, `BLANK=-2147483648`,
  no BZERO/BSCALE, `1PB(n)` heap descriptors, DATASUM and CHECKSUM.

Rice decoding of each tile:
- the 4-byte big-endian seed comes first;
- each block of 32 values (the last block may be shorter) starts with a
  5-bit `fs+1` code:
  - `fs=-1`: constant block;
  - `fs=25`: verbatim 32-bit zigzag differences;
  - otherwise: unary quotient plus `fs` low bits;
- differences accumulate modulo 2^32.

Row 0 is written as little-endian int32.

Self-test: a port of CFITSIO `fits_rcomp` (int) encodes synthetic rows. The
rows cover every block code from -1 to 25, INT32_MIN/MAX wraparound, negative
values, AIA-like 3-run address lists and short final blocks (nx = 1, 31, 33,
1001, 2017). Both decoders must return them exactly and must reject
truncated or over-long tiles. Synthetic FITS files with valid and corrupted
DATASUM/CHECKSUM, ZBITPIX, BYTEPIX, ZNAXIS2, ZTILE2 or a stray BZERO check the
FITS path. Both decoders also agree byte for byte on the 38 real probe files.

### Missing values / policy (shared by build and verify)

A record is skipped and logged when any of these holds:
- a BLANK value in row 0;
- decoded length != pinned NSPIKES;
- an address outside 0..16,777,215;
- more than 3 ascending runs.

Records that could not be fetched are also skipped. verify.sh further
requires:
- at most 5 % skipped pinned records;
- every year 2010..2026 realized;
- non-constant samples;
- a realized address domain spanning the CCD;
- manifest totals equal to the realized output.

No per-record keyword exposes a despike-algorithm version: the spikes file
header has only the compression keywords, and `CALVER32` is MISSING for the probed
records. The 3-run structure is therefore the configuration check used.

## Novelty and breadth

No AIA spikes material exists in `datasets/`, `attempts/dataset_status.tsv`
or the candidate ledger. The only AIA recipe, `nasa_sdo_aia_synoptic_i32`,
holds synoptic image pixels from a different product.

Shape neighbours are the ascending 32-bit index lists
`empiar_13527_falcon4i_eer_electron_event_index_u32` and
`ibl_bwm_pykilosort_spike_sample_index_u32`. A Strict v2 gate run at author
time on the 38 probe samples gave verdict **OK**:
- nearest family: `zenodo_marine_dom_mz_f32`, fdist 0.242, d_bf 0.044,
  c_top3 0.057;
- then the Hi-C `hic_contact_pos1_i32` families at fdist 0.314-0.315;
- best_bf 2.13 (delta_int), production gap -3.8 %.

These are not clones, but the series is not "STRONG" either.

## License

CC0-1.0. The JSOC data policy (<http://jsoc.stanford.edu/JSOC_Data_Policy.html>)
carries a "JSOC CC0 Notice" covering "data stored and distributed from JSOC
data series names sdo.X, hmi.X, and aia.X". Requested credit: courtesy of
NASA/SDO and the AIA science team (Lemen et al. 2012, Solar Physics 275, 17).

## Caveats

- Sample sizes vary about 300x (218 .. 63,431 values). Some samples are
  below 1,000 values; the median is about 4,700.
- The 2-day cadence is a deterministic subsample of the daily records. The
  missing-day records are the same material.
- Old SUMS units can be on tape. If JSOC is slow, a single run can end with
  a few pending files; re-running resumes them.
