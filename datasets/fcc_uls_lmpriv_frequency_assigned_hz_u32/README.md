# FCC ULS private land mobile assigned frequencies (Hz, uint32)

This recipe collects the licensed transmit frequency of every frequency
assignment in the FCC Universal Licensing System (ULS) weekly complete
database for the Private Land Mobile Radio services, `l_LMpriv.zip`
(<https://data.fcc.gov/download/pub/uls/complete/l_LMpriv.zip>). That covers
Part 90 public safety pool, industrial/business pool, 800/900 MHz
conventional and trunked, and 220 MHz licenses. Values are exact integer Hz
stored as little-endian `uint32`. There is one sample per license-grant year,
and each sample keeps the published FR.dat row order.

## Source and rights

- FCC ULS public access files, weekly complete database `l_LMpriv.zip`. The
  2026-12-21 probe saw Last-Modified `Sun, 20 Dec 2026 14:55:47 GMT`, ETag
  `"19538bfc-66311efb60bd8"`, 424,905,724 bytes and 36 members.
- License: US Government work (FCC). Per 17 U.S.C. 105, "Copyright protection
  under this title is not available for any work of the United States
  Government." The files are published for anonymous download with no terms
  attached. The accepted `fcc_prs_spectrum_auction_bid_price_usd_u32` rests on
  the same basis. The www.fcc.gov HTML pages return Akamai access-denied to
  the build proxy, so the download page itself could not be quoted.
- Privacy: licensee names, addresses and contacts live in `EN.dat`, which is
  never fetched. Call signs and system ids are read only for the FR-HD join.

## What is downloaded (about 75 MB of the 425 MB zip)

`download.sh` uses HTTP byte ranges and fetches nothing else:

1. A one-byte GET to record the snapshot ETag, Last-Modified and size.
2. The last 256 KiB of the zip (EOCD and central directory). The central
   directory is re-read on every run, with zip64 records and extra fields
   handled, so no member offset is hardcoded.
3. The byte span of each needed member, from its local header up to the next
   local header:
   - `counts` (439 B): the FCC's own `wc -l` line counts.
   - `HD.dat` (26.8 MB span): license headers.
   - `FR.dat` (48.0 MB span): frequency records.

   Every range request carries `If-Range: <ETag>` and `--max-filesize`. If
   the weekly file is replaced mid-run, the request gets a 200 instead of a
   206 and the run aborts. A partial span from an older snapshot is discarded.
4. Validation of each member:
   - `PK\x03\x04` local header, member name and deflate method.
   - The data offset comes from the local header's own name and extra-field
     lengths, which differ from the central directory's here (28 vs 24 bytes).
   - After inflating: CRC32, uncompressed size, and a line count equal to
     `counts` (FR.dat 5,733,379 and HD.dat 862,958 lines in the probed
     snapshot).
   - 30 (FR) or 59 (HD) pipe-delimited fields per line.
   - The ETag is checked again at the end.

The file is regenerated every Sunday and the server keeps no old snapshots,
so no checksum can be pinned. `download_meta.json` records the snapshot that
was used.

## Selection (by service and class code, never by value)

| Field | Source |
|---|---|
| value | FR.dat field 11 `frequency_assigned` (MHz, 8 decimals) |
| station class | FR.dat field 9 `class_station_code` |
| radio service, grant date, status | HD.dat fields 7, 8, 6 (joined on `unique_system_identifier`) |

Excluded by code (counts from the pinned 2026-12-20 snapshot; every pair is
in `ingest_stats.json`):

| Code | What | FR rows |
|---|---|---:|
| service **RS** | Radiolocation Service: 10.525/24.15 GHz speed radar, wind profilers | 7,485 |
| service **PA** | 4.9 GHz public safety (4940-4990 MHz) | 18,712 |
| service **PB** | 4.9 GHz public safety, second code (all rows 4940-4990 MHz) | 3,297 |
| service **IQ** | Intelligent Transportation Service (5.85-5.925 GHz DSRC) | 35,628 |
| service **QQ** | Intelligent Transportation Service, non-public-safety (5.9 GHz) | 1,092 |
| class **MR\***, **LR\***, **WDX\*** elsewhere | radiolocation classes (PW/MR 7, IG/MR 1) | 8 |

Every row of PA, PB, IQ and QQ is at or above 2^32 Hz. The author-phase
prefix probe did not reach PB, IQ or QQ. In the full file they overflowed
uint32, so they were excluded as whole services by code, not row by row.

**Out-of-domain residue.** After the code exclusions, 71 rows (0.0013%) in
land-mobile services still hold values that cannot be stored exactly as
uint32 Hz:
- 67 rows at or above 2^32 Hz: legacy microwave entries filed under ordinary
  mobile/base classes, e.g. IG/MO 10600 MHz, PW/MO 10580 MHz (police radar
  filed as MO), GO/FXO and IG/MO 5-22.9 GHz links, YU/FB4 9936.1625 MHz
  (likely mistyped 4936.1625).
- 4 rows that are not a whole number of Hz, e.g. 486.73750007 and
  469.78754690 MHz (mistyped).

These rows are dropped and listed one by one in `ingest_stats.json`
(`fr_out_of_domain_dropped_rows`: line, reason, service, class, status,
year, raw string). Build and verify both fail if there are more than 200, so
a future snapshot that brings in a whole new microwave service cannot be
filtered silently by value. Values from 2.5 to 4.29 GHz in the same legacy
records (e.g. 3375 or 4112.5 MHz) fit uint32 and are kept as published. An
unparseable frequency string is fatal.

All license statuses (active, expired, cancelled, terminated) are kept, as
the FCC publishes them in the complete file.

## Missing values (dropped and counted, never silent)

These FR rows are dropped, each reason counted in `ingest_stats.json`:
- no HD record for the `unique_system_identifier`;
- an empty or unparseable HD `grant_date`;
- a blank `frequency_assigned` or exactly 0;
- a ragged line with the wrong field count. `download.sh` already fails if
  these exceed max(100, 0.01%) of the lines.

## Conversion and samples

- Hz = `Decimal(frequency_assigned) * 10**6`, kept only if it is an integer
  below 2^32 (see the out-of-domain residue above).
- Grant year = `YYYY` of HD `grant_date` (`MM/DD/YYYY`).
- Pooling rule for sparse years: walk the grant years in ascending order and
  pool them until a pool holds at least 1,000 kept values, then close it as
  one sample. A short trailing pool joins the last sample. A sample is named
  `grant_<YYYY>.bin`, or `grant_<Y0>_<Y1>.bin` for a pooled range. Pooled
  rows are all from the same register, in published FR order.
- Inside a sample, rows keep the published FR.dat order (by system id, then
  location and antenna).
- Each sample is packed with `array('I')`, byte-swapped on big-endian hosts.

## Realized output (snapshot Last-Modified Sun, 20 Dec 2026 14:55:47 GMT)

- FR.dat 5,733,379 lines; HD.dat 862,957 records (plus 1 ragged line).
- 5,666,947 values kept in 33 samples, 22,667,788 bytes in total:
  `grant_1986_1993` (1,105 values, the pooled sparse early years),
  `grant_1994_1995` (43,481 values; 1994 has only 598), then one sample per
  year from 1996 to 2026 (31,754 to 432,931 values). `grant_2026` is a partial
  year, up to the snapshot date.
- Dropped and counted: no HD match 16, empty grant_date 43 (all expired
  licenses), blank frequency 72, zero frequency 8, out-of-domain 71, code
  exclusions 66,222 (table above).
- Kept by license status: A 2,716,106, E 2,363,462, C 460,283, T 127,096.
- 18,702 distinct values overall, 542 to 10,046 per sample. The top values
  are 464.500 MHz (0.45%), 464.550, 154.540, 154.515 and 464.650 MHz. The
  per-sample top-value share is 0.3-3.8%, far below the 80% fill warning.
- About 42% of values are not whole kHz (6.25/12.5 kHz narrowband channels).
- Bands: under 30 MHz 0.3%, 30-100 MHz 4.8%, 100-200 MHz 22.6%,
  200-300 MHz 0.8%, 400-520 MHz 57.3%, 700-1000 MHz 14.2%, 1 GHz and up 0.09%.

## Reproducibility caveat

Output is deterministic for one weekly snapshot. A later snapshot adds and
removes licenses, so the totals drift. `verify.sh` compares manifest totals
strictly when the local snapshot's Last-Modified equals
`snapshot_last_modified` in the manifest. Otherwise it re-derives and checks
everything else and prints a drift warning.

## Files

- `download.sh`: snapshot identity, tail and member spans, validation.
- `scripts/ulszip.py`: EOCD/central-directory plan (zip64-aware), span
  validation, streaming inflate.
- `scripts/build_uls.py`: the HD join, selection, conversion, year pooling,
  samples, index and statistics.
- `scripts/verify_uls.py`: independent re-derivation with its own inflater,
  integer-string MHz to Hz conversion and pooling. It checks bytes, the
  index, distinct values (at least 50), fill, floors and the manifest.
