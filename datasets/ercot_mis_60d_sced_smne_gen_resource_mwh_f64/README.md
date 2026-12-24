# ERCOT 60-Day SCED Disclosure: Settlement Metered Net Energy per generation resource (float64)

Each sample covers one ERCOT operating day. It holds the "Interval Value"
column of the `60d_SCED_SMNE_GEN_RES-<DD-MON-YY>.csv` member of that day's
60-Day SCED Disclosure zip, which gives the Settlement Metered Net Energy
(SMNE) in MWh of every generation resource for every 15-minute settlement
interval. Values are written in published row order as raw little-endian
IEEE-754 float64.

## Source

- ERCOT, 60-Day SCED Disclosure Reports, NP3-965-ER, MIS report type 13052:
  https://www.ercot.com/mp/data-products/data-product-details?id=NP3-965-ER
- Listing: `https://www.ercot.com/misapp/servlets/IceDocListJsonWS?reportTypeId=13052`.
  It gives DocID, PublishDate, ContentSize and ConstructedName. It gives no
  checksum.
- File: `https://www.ercot.com/misdownload/servlets/mirDownload?doclookupId=<DocID>`.
  The server ignores Range, so every request returns the whole zip. An expired
  or unknown DocID returns HTTP 200 with a 105-byte XML body,
  `Error Downloading Content - NO Results`. `download.sh` detects this and
  fails with a message that says to re-resolve `days.tsv`.

## License

The ERCOT website Terms of Use (https://www.ercot.com/help/terms), item 5,
fetched 2026-12-23:

> The publicly available contents of this website may be used, reproduced, and
> redistributed, provided that the contents are not modified and that you
> maintain all copyright and other notices contained in the contents, including
> this Agreement. Notwithstanding the foregoing, raw data provided in public
> portions of this website may be used, reproduced, and redistributed in
> compilations, charts, and analyses without maintaining such notices.

The documents are public (`SecurityStatus` P) and were fetched anonymously.
This is a custom permissive grant, not an SPDX license
(`LicenseRef-ERCOT-Website-Terms`). Item 6 forbids use that degrades site
performance, so `download.sh` fetches the files one at a time and pauses
between them.

## Selection (`discover.sh`, `days.tsv`)

The 2026-12-23 listing has 1,012 documents. 1,004 of them are regular daily
zips (FriendlyName exactly `60_Day_SCED_Disclosure`), one per publish date
from 2024-03-24 to 2026-12-23. The only gap is 2026-02-03, which has only a
`_CORRECTION` zip. Excluded from selection:

- corrections;
- multi-day SUPPLEMENTAL zips, including the 1.0 GB
  `60d_SCED_Resource_AS_OFFERS_..._SUPPLEMENTAL`.

The docs are sorted by PublishDate, and listing indices `round(i*1003/63)`,
i = 0..63, are kept. That gives 64 days, about one every 16 days. Operating
days run from 2024-01-24 to 2026-10-24, and each is 60 days before its
publish date. The rule never looks at file sizes.

Zip sizes come in two regimes:

- about 9-12 MB through early February 2026;
- about 54-56 MB afterwards, when ERCOT's RTC+B go-live added the ESR and
  AS-offer members (an inference from the member list, not an ERCOT statement).

The 64 pinned zips total 1,639,819,765 bytes. `days.tsv` pins each DocID,
ContentSize and ConstructedName. SHA-256 is pinned only for the two zips the
probe fetched: 2024-03-24 and 2026-12-23. For the other zips, `download.sh`
records `SHA256SUMS` on first fetch, then fails if a re-fetch differs.
`verify.sh` re-checks the zips against these hashes.

None of the 64 operating days is a DST transition day. The parser still
requires the DST-aware interval count: 92 on the second Sunday of March, 100
on the first Sunday of November, and 96 on every other day.

## Member format (checked on every day)

Header, identical in the 2024-03-24 and 2026-12-23 probes:
`"Interval Time","Interval Number","Resource Code","Interval Value"`

Example rows:
```
"10/24/2026 00:14:59","1","19599_1_PV_A1","0"
"10/24/2026 23:59:59","96","YNG_WND_UNIT2","28.575548"
```

Probe results:

- 2024-01-24: 1,528 resources x 96 intervals, rectangular. 65.8% exact
  zeros, max 307.686216, no negatives.
- 2026-10-24: 1,632 resources x 96 intervals. 61.2% exact zeros, max
  295.8114279999, no negatives.

Values have 0 to 10 fractional digits. The 10-digit values are 6-decimal
meter values that carry the publisher's binary-rounding artifacts, for
example `9.2404019999` and `212.1784849999`. Float32 cannot hold these
values, so float64 is the native width.

## Conversion

`scripts/smne.py` uses only the standard library and reads only the SMNE
member of each zip. Any of the following makes the day fatal:

- the member is missing or duplicated, or its date is not the publish date;
- the header differs;
- a row does not have exactly 4 fields;
- the rows span more than one operating date;
- the operating date is not 55 to 65 days before the publish date;
- Interval Number decreases, has a gap, or does not cover 1..K, where K is
  the DST-aware count;
- a resource appears twice within one interval;
- a value is not a plain decimal literal (blank, NaN, `1_0`, and so on) or
  is not finite;
- the zero fraction is at least 0.80;
- the day has fewer than 1,000 values or fewer than 1,000 distinct values.

A day is never replaced by a neighbouring day.

Values come from `float(text)` and are packed in row order with
`struct '<d'`. That order is interval-major, and within each interval the
published Resource Code order, which the probes showed is ascending
code-point order. Rows are not re-sorted. The other columns are used only
for validation.

Output:

- one `.bin` file per day, `samples/<id>/smne_gen_res_interval_value_f64/smne_op<YYYYMMDD>_pub<YYYYMMDD>.bin`;
- `index/<id>/samples.jsonl`, which holds the standard fields plus
  operating date, DocID, interval and resource counts, zero fraction,
  negative count and SHA-256;
- `filtered/<id>/build_stats.json`.

`build.sh` runs a synthetic self-test first, with 4 accept cases and 15
reject cases. `verify.sh` re-decodes every member with a second parser that
splits lines by hand and does not use the csv module. It then requires the
sample bytes to match exactly, and recomputes the index fields, degeneracy
and zero-fraction checks, and the manifest totals.

## Homogeneity

The series holds one quantity in one unit (MWh per 15-minute settlement
interval) from one settlement metering process and one report table. The
fleet mix (gas, coal, nuclear, wind, solar and other generation
resources) is the natural population of the table. Every row has the same
meaning, as in a CEMS fleet. The Gen_Resource_Data telemetry and the offer
curves in the same zip are float32-widened values from another process, and
they are not read. Negative values could occur, because net energy can go
negative for a resource that is consuming station load. None appeared in the
probes. Build counts them per day and reports them in `build_stats.json`.
The full build found none on any of the 64 days.

Roster change at RTC+B (found in the build, not in the probes). The header
and the quantity do not change, but the set of resources in the member does:

- Through operating day 2025-11-23, which covers 43 samples, the member
  lists 1,528 to 1,876 resources. About 300 of them are battery
  energy-storage resources (codes like `*_BESS1`, `*_ESS1`, `*_BES1`, plus
  some `*_UNIT1` storage sites). They appear as generation resources with
  non-negative discharge energy.
- From operating day 2025-12-10, which covers 21 samples, the member lists
  1,575 to 1,632 resources. Between 2025-11-23 and 2025-12-10, 306 codes
  drop out, 252 of them `*_BES*`, and 5 new non-storage codes appear. This
  fits ERCOT's RTC+B go-live on 2025-12-05, which moved storage to the
  single-model ESR in a separate `60d_ESR_Data_in_SCED` member. That member
  is not read.

Both periods are kept because the meaning of every value is unchanged:
settlement-metered net MWh per 15-minute interval of one resource in the
generation-resource SMNE table. The roster also grows by a few resources
every few weeks in both periods. Before RTC+B the stream contains more
storage rows, which are mostly zero, but the zero fraction stays within the
same band: 0.53 to 0.68 over all days. Anyone who wants one roster can split
on `operating_date` < 2025-12-05 in the index. The recipe does not split.

## Scope and size

There are 64 samples of 146,688 to 180,096 values each (median 155,424).
That is 10,197,888 float64 values and 81,583,104 bytes in total. Daily
maxima run from 288.5 to 330.1 MWh, and the minimum is 0 on every day. The
extraction ratio is poor: the SMNE
member is about 1.2-1.35 MB compressed in each zip of 9-56 MB, and the server
ignores Range. No leaner public source of this table exists.
