# FCC ULS Part 101 fixed-microwave assigned frequencies (Hz, uint64)

This recipe collects the licensed transmit frequency of every distinct
single-frequency assignment of the Part 101 fixed point-to-point microwave services (CF common
carrier fixed, MG industrial/business microwave, MW public safety microwave)
in the FCC Universal Licensing System (ULS) weekly complete microwave
database, `l_micro.zip`
(<https://data.fcc.gov/download/pub/uls/complete/l_micro.zip>). One value is one
distinct licensed frequency assignment: a frequency at one antenna of one
location of one license. Additional FR records that repeat the same assignment
for other transmitter modes (adaptive-modulation equipment) are collapsed to
the first and counted. Values are exact integer Hz stored as little-endian
`uint64`. There is one sample per license-grant year, and each sample keeps
the published FR.dat order of first occurrence.

## Source and rights

- FCC ULS public access files, weekly complete database `l_micro.zip`. The
  2026-12-23 probe saw Last-Modified `Sun, 20 Dec 2026 17:01:38 GMT`, ETag
  `"c8ee9cd-66313b1c28660"`, 210,692,557 bytes, 40 members, and the counts
  member's `File Creation Date: Sun Dec 20 12:00:29 EST 2026`.
- License: US Government work (FCC). Per 17 U.S.C. 105, "Copyright protection
  under this title is not available for any work of the United States
  Government." The files are published for anonymous download with no terms
  attached. The accepted `fcc_uls_lmpriv_frequency_assigned_hz_u32` (same ULS
  public access files) and `fcc_prs_spectrum_auction_bid_price_usd_u32` rest
  on the same basis. The www.fcc.gov HTML pages return Akamai access-denied to
  the build proxy, so the download page itself could not be quoted.
- FCC Open Data catalog entry
  <https://opendata.fcc.gov/api/views/x28i-i4z4.json> ("FCC Universal
  Licensing System (ULS)", attribution "FCC Wireless", fetched 2026-12-23):
  license "Public Domain U.S. Government" (licenseId `USGOV_WORKS`, terms
  <https://www.usa.gov/government-works>). Its access points are the ULS
  pipe-delimited daily and weekly public access download files.
- Privacy: licensee names, addresses and contacts live in `EN.dat`, which is
  never fetched. Call signs and system ids are read only for the FR-HD join.

## Relation to the u32 land-mobile sibling

`fcc_uls_lmpriv_frequency_assigned_hz_u32` uses the same FR.dat schema from a
different service file (`l_LMpriv.zip`, Part 90 VHF/UHF/800/900 MHz land
mobile, 2.5-12.5 kHz channel lattices), and it drops its few values at or
above 2^32 Hz. This recipe is a separate register (Part 101 fixed microwave)
whose values are GHz-scale on MHz-step channel plans, and most of them need
the upper 32 bits. The download and zip handling are reused from the sibling.
The Strict v2 similarity (`zlsim.py gate`) must be re-measured on the
deduplicated output. Figures from the earlier, non-deduplicated build no
longer apply, because collapsing the transmitter-mode repeats changes the
repetition structure. The re-measurement on the deduplicated 2026-12-20 build
(2026-12-23) gives verdict `STRONG`, with no redundant series, no sibling
clone and no fill or interleave warning. Own best ratio is 8.26, with top op
`zl.tokenize_numeric_sorted`; production gap is -5.47%. The nearest neighbour
is `sec_fsd_shares_preferred_stock_shares_authorized_i64` at fdist 0.479
(clone threshold 0.15), then `gharchive_actor_id` at 0.521 and
`geonet_dart_bpr_raw_water_pressure_kpa_f64` at 0.539. Re-run it after any
re-pin.

## What is downloaded (about 34.7 MB of the 211 MB zip)

`download.sh` uses HTTP byte ranges and fetches nothing else:

1. A one-byte GET to record the snapshot ETag, Last-Modified and size.
2. The last 256 KiB of the zip (EOCD and central directory). The central
   directory is re-read on every run, with zip64 records and extra fields
   handled, so no member offset is hardcoded.
3. The byte span of each needed member, from its local header up to the next
   local header: `counts` (468 B, the FCC's own `wc -l` line counts),
   `HD.dat` (8.7 MB span, license headers) and `FR.dat` (25.7 MB span,
   frequency records). Every range request carries `If-Range: <ETag>` and
   `--max-filesize`; if the weekly file is replaced mid-run the request gets
   a 200 instead of a 206 and the run aborts. A partial span from an older
   snapshot is discarded.
4. Validation of each member: `PK\x03\x04` local header, member name and
   deflate method; data offset from the local header's own lengths; CRC32 and
   uncompressed size after inflating; line count equal to `counts` (FR.dat
   3,054,289 and HD.dat 368,497 lines in the probed snapshot); 30 (FR) or 59
   (HD) pipe-delimited fields per line. The ETag is checked again at the end.

The file is regenerated every Sunday and the server keeps no old snapshots,
so no checksum can be pinned. The reproducibility anchor is the ETag,
Last-Modified and the counts member's File Creation Date, all recorded in
`download_meta.json` and in `ingest_stats.json`.

## Selection (by service code and record shape, never by value)

| Field | Source |
|---|---|
| value | FR.dat field 11 `frequency_assigned` (MHz, 8 decimals) |
| range test | FR.dat field 12 `frequency_upper_band` |
| radio service, grant date, status | HD.dat fields 7, 8, 6 (joined on `unique_system_identifier`) |

- **Kept services:** CF, MG, MW (Part 101 fixed point-to-point microwave).
- **Excluded services** (counted per code in `ingest_stats.json`): Part 74
  broadcast auxiliary TP, TI, TS, TT, AS, AI, AB, TB; Part 78 CARS CT, CE;
  WA, PE and any other code. These often store whole band edges (e.g.
  6875-7125 MHz) rather than path channels.
- **Range assignments excluded:** an FR row whose `frequency_upper_band` is
  set, non-zero and different from `frequency_assigned` authorises a band
  (in the probe: widths 12-2000 MHz, e.g. CF/FX5 2110-2130, 5925-6425 MHz,
  39 GHz 50 MHz blocks, 18142-18580 MHz). Its `frequency_assigned` is a band
  edge, not a channel centre, so it would be a second regime. Realized:
  8,192 rows (0.28% of CF/MG/MW FR rows; CF/FXO 3,181, CF/FX5 2,389,
  MG/FXO 2,285, others 337). The ~12% probe prefix had overstated this
  share (2.3%). Counted per service/class.
- `frequency_upper_band` itself is never emitted.
- All license statuses (active, expired, cancelled, terminated) are kept, as
  the FCC publishes them.

## Transmitter-mode duplicates (collapsed, counted)

In this register, adaptive-modulation (ACM) radios file one FR record per
modulation mode. Those records are identical except FR field 27
`frequency_number` (0-based 26), the transmitter model (0-based 22) and EIRP
(0-based 20), so the same frequency at the same antenna repeats 4-8 times.
Keeping them would mix two row-multiplicity regimes across samples: about
1.0x for grants up to 2002 against 2.3-7.2x from 2012 on. The adjacent-repeat
share would be 1-3% in early samples and 72-85% in recent ones.

Rule: after the service, grant-date, blank/zero and range-assignment filters,
and after the exact Hz conversion, compute the key `(unique_system_identifier,
location_number, antenna_number, integer Hz)`. If the key has already been
kept, the row is dropped. The first occurrence in published FR.dat order is
kept, and values stay in that order. Values are never deduplicated on
frequency alone: the same channel on another antenna, location or license is
kept. Dropped rows are counted in `ingest_stats.json`
(`fr_duplicate_assignment_mode_rows_dropped_total`, plus per grant year and
per service). Realized: 2,119,490 of 2,881,043 eligible rows (73.6%): CF
1,224,139, MG 668,322, MW 227,029. 59 or fewer per year before 2003, against
128k-254k per year from 2017 on.

## Missing values and out-of-band values (never silent)

Dropped and counted per reason in `ingest_stats.json`:
- no HD record for the `unique_system_identifier`;
- an empty, unparseable or placeholder HD `grant_date` (year before 1934,
  the FCC's founding; the file uses `01/01/1900`);
- a blank `frequency_assigned`, or exactly 0;
- a value that is not a whole number of Hz (listed row by row; none in the
  full snapshot; build and verify fail above 200);
- a ragged line (`download.sh` already fails above max(100, 0.01%)).

**Out-of-band values are kept, not clipped.** Part 101 spans about
0.928-95 GHz. Kept values below 0.9 GHz or above 95 GHz are kept as published
and listed row by row in `ingest_stats.json` (`fr_out_of_band_kept_rows`). The
full snapshot has exactly 2 such rows out of 761,553 kept values: FR lines 43,461 and
43,462, MW/MO, active, granted 2021, 464.8 and 469.8 MHz (a public safety
licence carrying UHF land-mobile frequencies). They sit in `grant_2021.bin`.
No value is above 95 GHz; the maximum is 39.925 GHz. Build and verify fail
above 2,000, so a new non-Part-101 regime entering the kept services cannot
pass silently. An unparseable frequency string is fatal.

## Conversion and samples

- Build: Hz = `Decimal(frequency_assigned) * 10**6`, kept only if integral.
  Verify: integer string arithmetic (whole * 10^6 + first 6 fraction digits;
  the remaining digits must be zeros).
- Grant year = `YYYY` of HD `grant_date` (`MM/DD/YYYY`).
- Pooling rule for sparse years (same as the sibling): walk the grant years in
  ascending order and pool them until a pool holds at least 1,000 kept values,
  then close it as one sample. A short trailing pool joins the last sample.
  Samples are named `grant_<YYYY>.bin`, or `grant_<Y0>_<Y1>.bin` for a pooled
  range.
- Transmitter-mode duplicates are collapsed on the assignment key (see above),
  first occurrence kept.
- Inside a sample, values keep the published FR.dat order of first occurrence.
- Each sample is packed with `array('Q')`, byte-swapped on big-endian hosts.

## Realized output (snapshot of Sun, 20 Dec 2026 17:01:38 GMT)

| Item | Value |
|---|---|
| FR.dat lines / HD.dat records | 3,054,289 / 368,497 |
| FR rows with no HD match | 0 |
| Excluded by service | 164,731 (NN 91,597, AS 16,028, TP 12,935, PF 12,915, CT 11,357, TI 11,265, TS 5,513, AI 1,637, TT 991, CE 416, WA 25, AB 20, TB 12, MM 12, PE 8) |
| Excluded range assignments | 8,192 |
| Dropped: grant date empty / placeholder | 277 / 4 |
| Dropped: blank frequency / zero / fractional Hz | 42 / 0 / 0 |
| Eligible rows before collapsing | 2,881,043 |
| Collapsed transmitter-mode duplicates | 2,119,490 (CF 1,224,139, MG 668,322, MW 227,029) |
| Out-of-band kept | 2 (see above) |
| Kept values (distinct assignments) | 761,553 (CF 407,364, MG 251,333, MW 102,856) |
| Kept by status | A 400,359, C 275,294, E 81,362, T 4,538 |
| Samples | 40 (grant_1980_1985, 1986, 1987_1988, 1989_1990, then one per year 1991-2026) |
| Values per sample | 1,197 (grant_1986) to 65,592 (grant_2021), median 10,629.5 |
| Distinct values per sample | 207 to 1,853; 3,743 overall |
| Adjacent-repeat share per sample | 0.55% to 6.40% |
| Total bytes | 6,092,424 |
| Range | 464.8 MHz to 39.925 GHz |
| Share >= 2^32 Hz | 89.6% overall, at least 44.4% in every sample |
| Most frequent value | 10.755 GHz (12,328, 1.6%); largest per-sample top-value share 4.7% (grant_1980_1985) |

By GHz band (floor): 0.9-1 GHz MAS 47,475 (plus the 2 UHF rows); 2 GHz
14,767; 5 GHz 21,085; 6 GHz 182,237; 10 GHz 102,328; 11 GHz 185,479;
17-19 GHz 119,609; 21-23 GHz 69,387; others below 9k each.

Grant years 2017-2026 hold 83% of the eligible FR rows before collapsing, but
only 62.8% (478,252) of the distinct assignments. The difference is ACM-mode
filing, which is concentrated in recent licences. The remaining tilt toward
recent years is not explained here.

## Reproducibility caveat

Output is deterministic for one weekly snapshot. A later snapshot adds and
removes licenses, so the totals drift. `verify.sh` compares manifest totals
strictly when the local snapshot's Last-Modified equals
`snapshot_last_modified` in the manifest. Otherwise it re-derives and checks
everything else and prints a drift warning.

## Files

- `download.sh`: snapshot identity, tail and member spans, validation.
- `scripts/ulszip.py`: EOCD/central-directory plan (zip64-aware), span
  validation, streaming inflate (shared logic with the u32 sibling).
- `scripts/build_micro.py`: the HD join, selection, conversion, collapse of
  transmitter-mode duplicates, year pooling, samples, index and statistics.
- `scripts/verify_micro.py`: independent re-derivation with its own inflater,
  integer-string MHz to Hz conversion, its own duplicate-assignment key and
  pooling. It checks bytes, the index,
  distinct values (at least 50 per sample), fill, floors, the share of values
  at or above 2^32 (at least 25%, width honesty) and the manifest.
