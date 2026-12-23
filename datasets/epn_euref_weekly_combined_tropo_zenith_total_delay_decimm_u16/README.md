# EPN weekly combined troposphere: hourly zenith total delay (TROTOT) as uint16 deci-mm

One little-endian `uint16` sample per GPS week. Each sample holds the hourly
GNSS **zenith total delay** (ZTD, column `TROTOT`) of every EUREF Permanent
GNSS Network (EPN) station in that week's combined troposphere product. The
values are taken in native file row order and stored as exact integers in
units of 0.1 mm.

## Source

- BKG EPN data centre, `https://igs.bkg.bund.de/root_ftp/EUREF/products/<WWWW>/`
- File per GPS week: `EUR0OPSFIN_<YYYYDDD>0000_07D_01H_TRO.TRO.gz`. The format
  is SINEX_TRO 2.00, gzip. ASI/CGS (Matera) computes the weekly combination of
  all EPN Analysis Centre troposphere solutions. Sampling is hourly at epochs
  hh:30.
- Scope: GPS weeks 2034-2442 (2018-12-30 to 2026-10-31). That is every week
  directory that lists the long-name weekly file, resolved 2026-12-23 by
  `discover.sh` into `sources.tsv`: 401 files, 352,404,922 bytes. Weeks
  2196-2200 and 2317 list no such file and are skipped; no names are guessed.
  Weeks 2138 and 2337 are excluded because the upstream file is truncated:
  the gzip stream is valid, but the text stops inside the TROP/SOLUTION
  block, with no `-TROP/SOLUTION` and no `%=ENDTRO` (2138 ends at
  2021:002:45000, 2337 at 2024:296:81000). A partial week is not a complete
  natural record. `download.sh` rejects any file without exactly one
  `-TROP/SOLUTION` and one `%=ENDTRO` line.
  Weeks 2443 and later had no FIN weekly file yet, because the product lags by
  weeks to months.
- Not used: the old short-name `eurWWWW7.tro.Z` files (TRO 0.01, 4-char site
  IDs, a different parser). Before week 2034 they are the only weekly product.
  From week 2034 on they duplicate the period.

## Licence

The EPN Data Access and Use Policy (EUREF Governing Board, 2 July 2026,
`https://epncb.oma.be/_documentation/EPNDataAccessandUsePolicy_2026.pdf`)
lists EPN Analysis Centre products as EPN datasets. It states: "EPN assets
for which no explicit licence has been declared are considered to be
distributed under CC BY 4.0". This combined troposphere product declares no
licence and has no DOI; the EPN CB troposphere page shows "In preparation".
The CC BY 4.0 default therefore applies. The citation in `manifest.toml`
follows the policy's generic format (agency, year, title, retrieval date,
URL).

## Conversion

1. `gzip` decompress and decode as ASCII.
2. Header checks: the first line is `%=TRO 2.00 ... EUR <start>`, where
   `<start>` is the Sunday of the GPS week. There is exactly one
   `+TROP/DESCRIPTION` block, in which `TROPO PARAMETERS NAMES` starts with
   `TROTOT`, `TROPO PARAMETERS UNITS` starts with `1.0e+3` (mm), and
   `TROPO SAMPLING INTERVAL` is `3600`. Two parameter layouts occur, and both
   are accepted because TROTOT stays in field 3:
   `TROTOT STDDEV #ACTAK #ACDEL` (weeks 2034 to about 2139, alternating near the switch) and
   `TROTOT STDDEV IWV STDDEV WMTEMP #ACTAK #ACDEL` (later).
3. Rows between `+TROP/SOLUTION` and `-TROP/SOLUTION`, with `*` lines
   skipped, are split on whitespace. Field 1 is the 9-char station, field 2
   is `YYYY:DDD:SSSSS` (inside the week, with `SSSSS % 3600 == 1800`), and
   field 3 is TROTOT.
4. TROTOT must match `^[0-9]{3,5}\.[0-9]$` and is converted as
   `int(int_part)*10 + int(decimal_digit)`, with no float step. For example,
   `2446.0` becomes `24460`. Any value outside 10000..30000 is fatal.
5. Values are written in native row order: station-major, each station's
   epochs strictly increasing, and station blocks contiguous. Hours without a
   row are not filled. The output path is
   `samples/<id>/trotot_zenith_total_delay_decimm_u16/gpsweek_<WWWW>.bin`.

IWV (derived from TROTOT plus met data), the STDDEV columns, WMTEMP
(auxiliary model temperature) and the AC counters are not emitted. Station
block boundaries go to `filtered/<id>/station_segments.tsv` for traceability
only.

## Expected output (from probes)

There are about 325-405 stations per week. Most station blocks have 168
values; some have 144, 120 or fewer. That gives about 52k-66k values per
week (about 104-132 KB). The realized codes span about 16,800-26,350.
Within each station block the value changes by a median of about 2 mm per
hour, and there is a level jump between stations, set by station altitude.
The total should be about 23-24 M values (about 47 MB) over 401 samples. The
exact totals are written into `manifest.toml` in the build phase.

## Scripts

- `discover.sh`: metadata only (directory listings and HEAD). It writes
  `sources.tsv` and is not run by `download.sh`.
- `download.sh`: resumable curl (`-C -`, speed-limit stall guard) for the
  pinned files. It checks the size pin, the gzip CRC and the TRO 2.00 header,
  then runs a full semantic parse (`tro_build.py check-downloads`). Observed
  sha256 digests are written to `downloads/<id>/download_plan.tsv`.
- `build.sh`: runs the synthetic self-test (2 good layouts and 13 malformed
  cases), then builds the samples and `index/<id>/samples.jsonl`.
- `verify.sh`: an independent parser (`tro_verify.py`, no shared code)
  re-derives every sample and byte-compares it. It also checks the index
  fields, sha256, min/max and station counts, the manifest totals, the
  floors, and non-degeneracy.
