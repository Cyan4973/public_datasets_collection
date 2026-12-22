# stb_puws_rail_waybill_freight_revenue_usd_u32

Per-waybill line-haul **freight revenue in whole US dollars** from the US Surface
Transportation Board (STB) **Public Use Carload Waybill Sample** (PUWS,
49 C.F.R. Part 1244). There is one uint32 little-endian sample per annual
public-use file, 1996-2024 (29 samples). Each sample holds every record of that
file in published order.

## Source

- Page: https://www.stb.gov/reports-data/waybill/ (the "Public Use Waybill
  Samples" section links one zip per year).
- Files: `https://www.stb.gov/wp-content/uploads/<zip_name>`. `resources.tsv`
  pins, for each year: the exact zip name (2014 `-Revised`, 2015-2018
  `-REV-1-13-23`), the zip size, the record-member name, its uncompressed size,
  its CRC32, and the expected record count. These were taken from each zip's
  central directory with range requests on 2026-12-22. HEAD sizes matched the
  central-directory end offsets, 758,227,559 bytes in total.
- Layout: the 2023 Reference Guide, Table 4-6 "247-Byte STB Public Use Waybill
  File Record Layout", lists field 16 `Freight Revenue ($)` as 9 N, columns
  55-63, described as "The total line-haul freight revenue, from origin to
  destination, shown in dollars". Probes of the start of every year's record
  stream showed the same alignment: STCC at columns 36-40 was 5 digits in 100%
  of probed records, and billed and actual tons were at 41-54.

## License

The STB is a US federal agency, so the file is a US Government work in the
public domain (17 U.S.C. 105). Download is anonymous; no key or click-through.

## Members and quirks

| Years | Record member | Notes |
|---|---|---|
| 1996-1999 | `Public_u_y<YYYY>.asc` | 1996-1998 end with one extra EOF byte |
| 2000 | `Public_u_y2000.asc` | `Public_a_Y2000.asc` and `Public_b_Y2000.asc` sizes sum exactly to `Public_u`: they partition the same records, so they are ignored |
| 2001-2003, 2005 | `PU<YYYY>.DAT` | 2002-2004 pad numeric fields with **spaces**, not zeros |
| 2004 | `Public Use 2004/PUB04A.txt` | |
| 2006-2014 | `PUB<YY>A.txt` | 2010 also ships `PUB10A.csv` (ignored); 2008 ships `Records excluded from public sample.txt` (ignored) |
| 2015-2018 | `<YYYY>PUWS-REV-1-13-23.txt` | car-ownership field fix of 2023-01-13; revenue unaffected |
| 2019-2024 | `PublicUseWaybillSample<YYYY>.txt` | from 2021, larger sample with new intermodal strata (EP 385 Sub-No. 8): about 2.1M records/year instead of 0.5-0.7M |

Every member has CRLF line ends and 247-byte records (member size = 249 × records).

## Pipeline

- `download.sh`: resumable curl (`-C -`, stall-based limits) into `.part`.
  Checks the pinned size and the zip magic, then runs `scripts/validate_zip.py`.
  That script checks the member name, size and CRC, parses every record (fails
  on wrong-length lines, alignment-guard failures, or more than a trace of
  blank or malformed revenue), and checks the record count against the pin.
  The sha256 of each accepted zip goes to `downloads/<id>/zip_sha256.tsv`.
- `build.sh` → `scripts/build.py`: iterates over lines with the shared parser
  `scripts/puws.py` and writes `samples/<id>/freight_revenue_usd_u32/<YEAR>.bin`,
  `index/<id>/samples.jsonl` and `filtered/<id>/ingest_stats.json`. The stats
  file includes the per-year median, p99, fraction above 65535, and distinct
  count, for drift review.
- `verify.sh` → `scripts/verify.py`: an independent fixed-stride (249-byte)
  reader that does not import `puws.py`. It re-derives every sample byte for
  byte and checks the index fields, the zip sha256 ledger, the manifest totals
  and the degeneracy floors.

## Caveats

- **Masking:** the STB disclaimer says "revenue reported in the freight revenue
  field may be masked and not equal to the actual revenue on the freight
  waybill. See 49 C.F.R. 1244.3." Masked values are the published field and are
  kept unchanged, together with zeros.
- Record order follows the publisher's file order, which is grouped by
  stratum, car type and commodity. That grouping is real structure.
- The stream holds nominal dollars, without deflation, across 29 years. The
  generating process is one stratified waybill sample with one field
  definition. The sampling-rate increase in 2021 makes those files about
  three times larger, but the field is the same. That design change shows in
  the distribution (realized build, 2026-12-22): 1996-2020 have medians of
  $1,035-1,766, p99 of $187k-509k, and 4.4-7.2% of values above 65535. 2021-2024
  (dominated by the new intermodal strata) have medians of $3,568-4,086, p99 of
  $173k-202k, and 1.5-1.6% of values above 65535.
- Most values fit in 16 bits. Across all years, 4.03% of values exceed 65535,
  and the maximum is $8,441,737 (2008), so the fourth byte is never used.
  No blank or malformed revenue fields occurred in any year. Zeros are rare:
  up to 1,749 per year in 2001-2008, none in most years after 2010.
- Strict v2 (2026-12-22): not redundant. The nearest neighbour is BOEM OGORA
  monthly oil volume u32 (fdist 0.273, d_bf 0.036, c_top3 0.072), which fails
  the fdist < 0.15 clone condition. The SBA 7(a) and price-paid families are
  not among the 10 nearest.
