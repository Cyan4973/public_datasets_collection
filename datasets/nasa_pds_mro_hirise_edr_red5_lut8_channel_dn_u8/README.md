# MRO HiRISE RED5 channel-0 EDR frames, 8-bit stored-LUT DN, bin 2 (uint8)

Raw science-channel frames from the HiRISE pushbroom camera on the Mars Reconnaissance Orbiter (MRO),
taken from the Extended Science Phase (ESP) EDR archive of the University of Arizona HiRISE PDS node
(`https://hirise-pds.lpl.arizona.edu/PDS/EDR/ESP/`).

Each sample is the full `IMAGE` object of one EDR file: the `LINES x 512` unsigned 8-bit pixels of
centre CCD RED5, readout channel 0, row-major as stored. These are the pixels as the instrument downlinked
them: TDI-integrated 14-bit CCD counts, 2x2 binned, then mapped on board to 8 bits through the
observation's stored 16384-entry lookup table. DN 255 is the PDS `MISSING_CONSTANT`. It marks downlink gaps;
the LUTs never map to 255, so in practice 255 only appears in gaps. All other DN are kept unchanged.

## Selection (`discover.py` -> `sources.tsv`)

* 50 ESP `ORB_*` directories are taken, evenly spaced over the 779 directories listed on 2026-12-21
  (orbits 11,200 to 94,599, 2009 to 2026). The positions are `floor((2j+1)*779/100)`.
* Each directory's observation listing is walked cyclically, starting at a golden-ratio-rotated offset,
  so the walk does not always begin at the lowest orbit and southernmost latitude code. The first
  observation whose `_RED5_0.IMG` label passes all of the checks below is taken, at most one per directory,
  after at most 12 tries:
  `TARGET_NAME = "MARS"`, `FILTER_NAME = "RED"`, `MRO:CHANNEL_NUMBER = 0`, `MRO:BINNING = 2`,
  `MRO:LOOKUP_TABLE_TYPE = "STORED"`, all stimulation lamps OFF; IMAGE object with `SAMPLE_BITS = 8`,
  `LINE_SAMPLES = 512`, `LINE_PREFIX_BYTES = 18`, `LINE_SUFFIX_BYTES = 16`, `MISSING_CONSTANT = 16#FF#` and
  `2000 <= LINES <= 50000` (so no single strip exceeds 25.6 MB or dominates the family); file size equal to `(^IMAGE - 1) + LINES*546 + GAP_ROWS*8`; GAP_TABLE ranges covering
  less than 20% of the IMAGE pixel bytes.
  This rule rejects bin-1/bin-4 observations, very long strips, 16-bit EDRs with LUT `N/A`, calibration targets
  (`TARGET_NAME = "CAL"`) and other LUT types.
* Realized: 49 files from 49 directories. Directory j = 0 (ORB_012000_012099, early ESP) had only bin-1
  observations in its 12 tries. The files hold 700,928,000 pixel bytes, and the download is 751,784,264
  bytes. They span orbits 13,665-93,841 (2009-06-26 to 2026-08-03) and latitude codes from -87 to +85
  degrees (polar caps, mid-latitude gullies and dunes, equatorial plains). TDI is 32/64/128 and LUT numbers
  are 16-20 and 24-26. LINES runs from 12,500 to 50,000 (median 25,000). GAP_TABLE ROWS = 0 in all 49, and
  in all 49 labels the LUT conversion-table node 255 is unused, so DN 255 cannot occur outside gaps.
* `discover.log` is the transcript of the resolving run, including every rejected candidate and its reason.
* `sources.tsv` pins the URL, exact size, LINES, ^IMAGE offset, GAP rows, TDI, LUT number, start time and the
  SHA-256 of the 32,768-byte attached label of each file. The node publishes no checksum manifest, so the
  label hash pins the product version. `download_plan.tsv` records the SHA-256 of every fetched file.

## Conversion

For each EDR, the scripts parse the attached PDS3 label. In `OBJECT = IMAGE` they read `LINES`,
`LINE_SAMPLES` (512), `LINE_PREFIX_BYTES` (18) and `LINE_SUFFIX_BYTES` (16). They then seek to `^IMAGE - 1`
(a 1-based byte pointer) and, from each 546-byte record, keep bytes `[18, 530)`. The calibration image,
LUT table, engineering tables, line prefixes (sync/line ID and buffer pixels), line suffixes (dark reference
pixels) and the GAP_TABLE are never written. FELICS is onboard compression only; the EDR pixels are already
decompressed. Output: `samples/<id>/hirise_red5_ch0_bin2_lut8_dn_u8/<PRODUCT_ID>.u8`, with shape
`[LINES, 512]` and one file per EDR.

Exclusion rule (build and verify): a file is dropped if DN 255 makes up at least 20% of its pixels, or if it
has fewer than 8 distinct DN. Every byte inside a GAP_TABLE range must be 0xFF; otherwise the build fails.

## Scripts

* `download.sh`: liveness check, AAREADME evidence (size and MD5 pinned, rejected if it gains
  copyright/license text), then a resumable curl of each pinned EDR (`-C -`, stall-based abort, no max-time).
  Each file is checked for size, label SHA-256 and the full label/layout/gap semantics (`scripts/check_payload.py`).
* `build.sh` -> `scripts/build.py` (shared parser `scripts/hirise.py`): local files only; writes
  samples, `index/<id>/samples.jsonl` and `filtered/<id>/ingest_stats.json`.
* `verify.sh` -> `scripts/verify.py`: independent PDS3 statement parser and record walk; byte-compares
  every sample, re-applies the exclusion rule and checks index rows, duplicates, constant samples, the
  aggregate histogram and the manifest totals.

## Rights

NASA PDS archive products, served anonymously by the HiRISE PDS node. The NASA SMD Scientific Information
Policy applies. The volume AAREADME carries no copyright or use restriction. The HiRISE FAQ says
"Anyone can download and process HiRISE data." Credit: NASA/JPL/University of Arizona.
