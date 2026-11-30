# Safecast bGeigie Nano drive-log CPM (uint8)

One uint8 series per approved Safecast bGeigie Nano mobile radiation-survey
log: the device-reported Geiger counts per minute (CPM), logged every 5 s
along a car or walking track.

## Material

- Instrument: bGeigie Nano kit, LND7317 pancake Geiger-Mueller tube
  (about 334 CPM per uSv/h for Cs-137). Firmware `bGeigieNano.ino`
  (github.com/Safecast/bGeigieNano) puts the count of each 5 s interval into
  a 12-bin shift register and logs `cpm = sum(bins)`, which is a 60 s sliding
  sum. Status is 'V' for the first 12 intervals after power-on and whenever
  CPM is 0; otherwise it is 'A'.
- Sentence: `$BNRDD,<dev>,<UTC>,<CPM>,<count 5s>,<total>,<A|V>,<lat>,N,<lon>,E,<alt>,<gps A|V>,<hdop/sats>,<x>*<XOR>`.
  The recipe keeps field index 3 (CPM) only.
- CPM is the instrument's own primary logged integer. The recipe neither
  recomputes nor rescales it (`native_numeric`). The 5 s raw count (field 4)
  is not emitted: the scout found it statistically redundant with an
  existing u8 photon-count family, and it is the source of the CPM field
  anyway.

## License

CC0 1.0. Quote from https://safecast.org/data/ (fetched 2026-11-30):
"Safecast data is published under a CC0 designation This is a public domain
designation and means the data is free and open for anyone to use under any
circumstance."

## Selection (scripts/discover.py, run 2026-11-30)

1. API listing `https://api.safecast.org/bgeigie_imports.json?order=id+asc&by_status=done&status=approved&page=N`.
   The server fixes pages at 25 rows. The card's `status=done` is not a
   recognized scope value, so `by_status=done` plus `status=approved` is used,
   with an explicit stable sort (the default order is unstable). The last
   non-empty page was 2031, about 50,800 imports. Every 4th page was fetched.
2. Metadata filter: done, approved, not rejected, subtype Drive or None
   (Cosmic airborne and Surface are excluded), `lines_count >= 1000`, a `.log`
   object on the import bucket, and a unique md5.
3. 2000 candidates were taken at evenly spaced id ranks. For each,
   a 4 KiB range GET read the head. A candidate was pinned only if every
   complete data sentence in the head is a checksum-valid `$BNRDD` (bGeigie
   Nano), with at least 5 such sentences.
4. `sources.tsv` pins import id, MD5 (= S3 ETag), line count, size, upload
   date, firmware format and URL: 1,644 logs, 589,891,579 bytes. The
   firmware column is `-` when the head has no `# format=` line.

Discovery numbers (`discovery_summary.json`): 509 pages listed (page 557
answered HTTP 500 and was replaced by 558), 12,700 imports, 7,565 eligible,
2,000 probed. Head sentence kinds: `$BNRDD` 1,652, `$BMRDD` (Mini) 237,
`$CZRDD` 101, `$BGRDD` 7, `$BNXRDD` 2, unreachable object 1. Eight Nano heads
failed the checksum or 5-sentence test, leaving 1,644 pinned logs (2012-2026;
firmware 1.1.1 to 1.4.x nano). Their lines_count total is 6,621,284 (median
3,026, max 85,413) and their sizes range from 86,937 to 8,954,728 bytes.

## Build rule (build and verify agree; independent parsers)

- Lines are split on LF and trailing whitespace is stripped. Blank lines and
  `#` header lines are ignored.
- A valid sentence has `$...*HH`, where HH is the XOR of the bytes between
  `$` and the last `*`.
- A valid non-`$BNRDD` sentence (e.g. `$BMRDD` bGeigie Mini) rejects the whole
  log.
- `$BNRDD` needs at least 13 fields, a digits-only CPM, and status A or V.
  Status V is dropped; status A is kept.
- A log is rejected if bad lines (checksum or format) exceed 1% of its data
  lines, if fewer than 1000 values are kept, if any kept CPM is above 255 (no
  clamping), or if it is constant.
- GPS validity is ignored, because CPM does not depend on the GPS fix and no
  coordinates are emitted.
- Output: `samples/safecast_bgeigie_nano_cpm_u8/safecast_bnrdd_cpm_u8/<import_id>.bin`,
  raw uint8 in file order. The index carries min/max/sha256 and import id.

## Known biases and caveats

- Logs with any CPM above 255 (about 0.77 uSv/h) are excluded whole. The
  family is therefore biased toward background and moderately elevated
  surveys; high-dose Fukushima-zone drives are mostly absent.
- Dropped sentences (status V, bad checksum) leave unmarked gaps in the 5 s
  cadence. Power cycles inside one log reset the window.
- Personal data: raw logs hold GPS tracks and device serials. Only CPM is
  emitted, and `sources.tsv` holds no coordinates, names or descriptions.

## Realized output

First build (2026-11-30), from 1,644 pinned logs:

| decision | logs |
|---|---|
| kept | 1,587 |
| any CPM > 255 | 51 |
| fewer than 1000 kept values | 3 |
| bad lines > 1% (corrupt) | 3 |
| foreign sentence / constant | 0 |

- 1,587 samples, 6,345,083 uint8 values (= bytes). Per log: min 1,000,
  median 2,982, max 100,709 values.
- Value distribution: the mode is 29-36 CPM (about 4% each), and 0.11% of
  values are at or above 100. The median log has 47 distinct values, and the
  fewest seen is 26.
- Aggregate SHA-256 `8e7886adc935b949b10ec6615e03fd3db2036896e2d2c257745625a66f6b0c8e`.
- Per-log decisions and line counts: `filtered/safecast_bgeigie_nano_cpm_u8/ingest_stats.json`.

## Run

```bash
bash staging/safecast_bgeigie_nano_cpm_u8/download.sh
bash staging/safecast_bgeigie_nano_cpm_u8/build.sh
bash staging/safecast_bgeigie_nano_cpm_u8/verify.sh
```
