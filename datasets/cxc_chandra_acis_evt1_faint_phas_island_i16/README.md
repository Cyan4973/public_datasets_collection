# Chandra ACIS Level-1 event files, Timed Exposure FAINT: per-event 3x3 pixel pulse-height islands (`phas`), int16

One sample = the complete `phas` column of one Chandra ObsID's unfiltered
ACIS Level-1 event file (`secondary/acisf<obsid>_<obi>N<ver>_evt1.fits.gz`,
EVENTS extension): for every event in table order, the 9 signed pulse heights
(ADU, as stored by the CXC pipeline) of the 3x3 CCD pixel island centred on
the detected event, written as little-endian int16 in stored order.

## What the numbers are

ACIS reads each CCD frame (3.2 s in full-frame Timed Exposure). The on-board
event finder flags a pixel as an event when it exceeds the event threshold
and is the local maximum of its 3x3 neighbourhood. In FAINT mode the
telemetry carries the 3x3 block of pixel values around that centre. These
values have the bias map subtracted and are given in ADU on the 12-bit ADC
scale (TLMIN/TLMAX -4096..4095). The `phas` column is that island,
`TFORM = '9I'`, `TDIM = '(3,3)'`, `TUNIT = 'adu'`.

The island is **one quantity, pixel pulse height**: a 3x3 micro-patch of one
CCD image around each event. It is not a bundle of different physical axes or
components. The stored order is kept: the column-major FITS TDIM order, with
the centre pixel at index 4. A typical island has one large centre value
(X-ray events: about 20 to 4000 ADU), smaller split-charge neighbours, and
near-zero read-noise neighbours. Cosmic-ray and background events in evt1 add
saturated or extended islands. Level 1 is unfiltered: all grades and all
status bits are present, as the instrument pipeline produced them.

## Selection (pinned in `sources.tsv`, documented by `discover.sh` / `discover.log`)

1. HEASARC `chanmaster` (Xamin TAP): `status='archived'`, `grating='NONE'`,
   `detector` ACIS-S or ACIS-I, `type <> 'CAL'`, exposure 8-12 ks, ordered by
   ObsID (3,391 rows when queried 2026-12-16).
2. Visit the rows in a deterministic strided order: stride N // 140 = 24,
   with rows at index residue 0 visited first, then residue 1, and so on.
   This spreads the probes over the whole ObsID range, 1999-2025.
3. Allow at most one ObsID per chanmaster `proposal`, so that no observing
   program or target series contributes two files. Per ObsID, list
   `secondary/` and require exactly one evt1 file (multi-OBI ObsIDs are
   skipped), with a stored gzip size of 1-40 MB. Range-read its header and
   keep it only if `READMODE='TIMED'`, `DATAMODE='FAINT'`, the `phas` column
   is `9I (3,3) adu` with TLMIN/TLMAX -4096/4095, `GRATING='NONE'`,
   `SUM_2X2=0`, `CYCLE='P'` (no interleaved alternating exposures) and
   `CONTENT='EVT1'`.
4. Stop at 50 files or 0.9 GB of gzip.

Realized: 329 ObsIDs visited. Rejected: 226 VFAINT (`25I`, 5x5) and 1
continuous-clocking file by header, 14 by the size window, and 39 because
their proposal was already used. Kept: **48 files from 48 proposals**,
DATE-OBS 1999-10-19 to 2025-03-21, 886,241,440 gzip bytes and 18,113,676
events. That gives 163,023,084 int16 values (326,046,168 bytes), from 22,338
to 692,680 events per file. Imaging FAINT mode became rare after the early
cycles (VFAINT is recommended for faint sources), so later years contribute
fewer files.

Every pinned file records its size, Last-Modified, ETag, NAXIS2 and the EVENTS
`DATASUM` keyword. The archive does not publish file digests, so the SHA-256
column was filled in from the first realized download (2026-12-16, all files
having passed the size, gzip, NAXIS2 and recomputed-DATASUM checks first).
`download.sh`, `build.sh` and `verify.sh` enforce these digests. If CXC
reprocesses an ObsID, the file name version (N00x) and digest change and the
scripts fail loudly rather than silently using different bytes.

## Scripts

- `download.sh` fetches only the pinned URLs (resumable `curl -C -`, stored
  gzip bytes kept, no `--compressed`). It validates every file: pinned size,
  full gzip decode, EVENTS layout and regime keywords, pinned NAXIS2 and
  DATASUM, a recomputed FITS ones'-complement DATASUM over the EVENTS data
  unit, and structurally complete trailing HDUs (GTIs).
- `build.sh` runs `scripts/selftest.py` (a synthetic FITS file with the real
  FAINT layout, plus VFAINT, CC, grating, range and corruption negatives),
  then `scripts/build.py`. The build computes the `phas` byte offset from the
  TFORM codes (40 in an 82-byte row) and emits one `.bin` per file plus
  `index/<id>/samples.jsonl` and `filtered/<id>/file_stats.json` (events per
  CCD, value range, distinct values, centre-is-maximum fraction).
- `verify.sh` re-decodes every file with an independent struct reader and
  compares the stored bytes exactly. It also checks the index min/max from
  the stored int16, the floors, the manifest counts and duplicate samples,
  and rejects degenerate output.

## Missing-value policy

`phas` has no null convention: no TNULL, TSCAL or TZERO. Values outside
-4096..4095, constant samples, fewer than 50 distinct values, and files where
the centre pixel is the island maximum for fewer than 95% of events are fatal
in both build and verify. Nothing is dropped, imputed or re-ordered.

## Not emitted

The scalar columns `pha`, `pha_ro`, `energy`, `pi`, `grade`, `fltgrade`,
`ccd_id`, `time`, the coordinates and `status` are not emitted. They are
derived from the island or are bookkeeping. Level-2 (`evt2`) files are never
used: they are filtered and re-processed, so the generation process would
differ between samples.

## License

NASA Science Mission Directorate data policy
(<https://science.data.nasa.gov/about/license>): data from NASA-led missions
are CC0 unless marked otherwise. The evt1 headers carry no restrictive notice.
This is the same basis as the accepted `cxc_chandra_acis_aspect_solution_pointing_f64`.
Acknowledgment requested: "This research has made use of data obtained from
the Chandra Data Archive provided by the Chandra X-ray Center (CXC)." Each
ObsID has a DOI (`DS_IDENT`, 10.25574/<obsid>).

## Caveats

- Front- and back-illuminated chips (for example S1/S3 in ACIS-S) coexist in
  one file, as in the native product. Their gain and noise differ slightly.
  The unit and generation process are the same.
- 10 of the 48 files use a CCD subarray readout (`NROWS` 128, 256 or 512
  instead of 1024; column `nrows_readout` in `sources.tsv`). A subarray
  shortens the frame time, which lowers pileup and background per frame. The
  telemetry format, the 3x3 FAINT island and the ADU scale are unchanged, so
  these files are kept as the same material.
- File sizes depend on source brightness and background. Sample sizes vary
  by about an order of magnitude.
- Headers carry the proposal title and PI name. They are not emitted.
