# NZ EMI half-hourly grid-metered net reactive energy (kVArh), int32

Signed whole-number **net reactive energy (kVArh)** metered every 30-minute
trading period by reconciliation revenue meters at New Zealand
transmission-grid points of connection (GXP/GIP). The source is the Electricity
Authority's EMI wholesale dataset `Metered_data/Reactive_power`
(<https://www.emi.ea.govt.nz/Wholesale/Datasets/Metered_data/Reactive_power>).
It is served from the anonymous Azure container
`emidatasets.blob.core.windows.net/publicdata`.

One sample is one monthly CSV (`YYYYMM_Reactive_power.csv`), and the recipe
takes every month of the net-flow ('N') era: **170 samples, 2012-10 to
2026-11**, realized as 48,113,984 int32 values (192,455,936 bytes) from
1,002,375 source rows (1,002,357 F, 18 I). The median sample holds 284,208
values.

## License and attribution

CC BY 4.0. The Electricity Authority copyright statement,
<https://www.ea.govt.nz/copyright-disclaimer-transparency/>, says:

> Copyright material on this website is protected by copyright owned by the
> Electricity Authority on behalf of the Crown. Unless indicated otherwise for
> specific items or collections of content (either below or within specific
> items or collections), this copyright material is licensed for re-use under
> the Creative Commons Attribution (CC-BY) 4.0 international licence.

The EMI site footer reads "Copyright material on this site is protected by
copyright owned by the Electricity Authority or its licensors" and links to
that statement. The statement's exclusions cover logos, design, imagery,
third-party works and MOSP agreements, not market data.

Caveat: there is no dataset-specific licence page. The grant is the
Authority's site-wide statement, which applies to the EMI subdomain through
the footer link.

Credit: *Electricity Authority (Te Mana Hiko), Electricity Market Information
(EMI), Metered_data/Reactive_power, CC BY 4.0.*

## Source layout

Each file has the header
`POC,Nwk_Code,Generation_Type,Trader,Unit_Measure,Flow_Direction,Status,Trading_Date,TP1..TP50`.
Each row is one POC × network × trader × trading date. Two layouts exist:

| months | header case | Trading_Date | TP cells | line ending |
|---|---|---|---|---|
| ..201912 | upper case (`NWK_Code`, `UNIT_MEASURE`, ...) | `DD/MM/YYYY` | plain integers (`-68`) | CRLF |
| 202001.. (re-published 2023-08) | mixed case (`Nwk_Code`, ...) | `YYYY-MM-DD` | `NNN.0000` | LF |

Because of the `.0000` text, the 2020+ files are about twice as large; the
values are still whole kVArh. Headers are matched case-insensitively.

### Why the recipe starts at 201210

Files before 201210 use `Flow_Direction = 'X'`. Files from 201210 onward use
`'N'` on every row. The cutover was located by full scans:

- 201012, 201101, 201201, 201204, 201207, 201208 and 201209 are all 'X'.
- 201210 and 201212 are all 'N', and so are the probed 201304, 202404, 202409
  and 202611.

The recipe never mixes the two conventions. Build and verify both fail on
any row that is not 'N'. EMI publishes no column dictionary, so reading 'N' as
"net" comes from the flow codes and the signed values.

## Conversion

- Rows are taken in published file order, which groups them by POC and then
  date. Within a row, TP1..TPn are taken in order. Each value is written as
  little-endian signed int32.
- `Unit_Measure` must be `kVArh` on every row. Any other unit is fatal.
- `Status` must be `F` (final) or `I` (interim). Both are kept, and no
  POC/network/trader/date key is duplicated. For example, 201210 has
  6,033 F rows and 11 I rows.
- TP cells must be whole numbers. A non-zero fractional part is fatal, as is
  any value outside int32.
- **DST handling.** The number of trading periods depends on the NZ trading
  day:
  - 46 on DST-start days (last Sunday of September, a 23-hour day);
  - 50 on DST-end days (first Sunday of April, a 25-hour day);
  - 48 on every other day.

  TP1..TPn must all be non-blank, and TPn+1..TP50 must be blank. Anything
  else is fatal. Only those structural trailing blanks are skipped.
  `build` uses the statutory rule; `verify` derives the same count
  independently from the `zoneinfo` `Pacific/Auckland` day length. The probes
  confirm the pattern: 202404 has 190 rows with 50 periods (2024-04-07),
  202409 has 191 rows with 46 periods (2024-09-29), and 201304 has 198 rows
  with 50 periods.
- POC, network, trader, generation type, status and date are used only for
  validation and ordering. They are not emitted, not even as auxiliary series.

## Width honesty

Most values need only 8 to 15 bits. Every probed month still has values
beyond the int16 range:

| month | values | min | max | share with \|v\| > 32767 |
|---|---|---|---|---|
| 201210 | 290,112 | -15,514 | 81,284 | 0.51 % |
| 201211 | 282,240 | -12,843 | 96,435 | 0.51 % |
| 201304 | 285,516 | -15,564 | 86,887 | 0.51 % |
| 202404 | 273,980 | -47,665 | 110,398 | 1.13 % |
| 202409 | 274,658 | -44,121 | 98,675 | 1.04 % |
| 202611 | 283,680 | -50,146 | 113,719 | 0.73 % |

Negative values make up about 28–31 % of the 2012–13 months and 52–59 % of
the 2024–26 months, so sign extension also exercises the upper bytes. Int32
is the natural lossless signed container (the realized range would fit in
int24, which is not a standard width).

Realized over all 170 months: the global range is -58,916..125,697 (max |v| =
125,697). 304,902 of 48,113,984 values (0.634 %) have |v| > 32767. The
per-month share runs from 0.495 % (min) through 0.519 % (median) to 1.251 %
(max), and **no month stays entirely inside int16**. So the int32 width rests
on a thin (~0.5–1.3 %) but consistent tail of large flows at the biggest
GXPs; the bulk of the values would fit in 16 bits. The repository gate's
prefix scan (range -12,153..18,748) samples only the start of the first
files, which happen to be small POCs, and so warns "possible hollow width".
The full-scan figures above are the authoritative ones.

Row counts by trading-day length are 996,955 rows of 48 periods, 2,714 of 46
and 2,706 of 50.

`build_stats.json` and verify report:

- the per-sample minimum, median and maximum share of |v| > 32767;
- the global max |v|;
- the list of any month that stays entirely inside int16.

All 170 months are emitted, without cherry-picking.

## Pinning and integrity

`sources.tsv` comes from the container listing taken on 2026-12-20 (see
`discover.sh`). It pins every file's Content-Length, ETag and Last-Modified,
plus the base64 Content-MD5 for the 81 files whose listing carries one
(201210..201807 and 201902..201912). The other 89 files (201808..201901 and
202001..202611) have no listing MD5.

`download.sh` then:

1. checks the size and the response ETag;
2. verifies the MD5 when one is pinned;
3. fully validates each file with the build parser;
4. records each file's SHA-256 in `download_plan.tsv`.

The total is 170 files and 389,458,951 bytes. Transfers use `curl -C -` with
`--speed-limit 1024 --speed-time 120` and no `--max-time`.

`build` records each source file's SHA-256 in `samples.jsonl`. `verify`
recomputes it, re-derives every sample byte-for-byte with an independent
line-split parser, and checks:

- index fields and the manifest totals;
- contiguous month coverage;
- non-degeneracy: at least 100k values, at least 2,000 distinct values, both
  signs present, zero share at most 25 %, and no duplicate payloads.

## Scripts

- `discover.sh`: re-lists the container and diffs it against `sources.tsv`.
  Documentation only.
- `download.sh`: fetches and validates the 170 pinned CSVs into
  `$DATA_DIR/downloads/<id>/csv/`.
- `build.sh`: runs `scripts/emi_reactive.py selftest` and then `build`
  (local files only). Output goes to
  `$DATA_DIR/samples/<id>/reactive_power_net_kvarh_i32/YYYYMM.bin` and
  `$DATA_DIR/index/<id>/samples.jsonl`.
- `verify.sh`: runs `scripts/verify_emi.py`.

Logs are written to `$DATA_DIR/logs/<id>/{download,build,verify}.latest.log`.

## Scope and siblings not bundled

Only `Reactive_power` is collected. The sibling EMI metered datasets
(Grid_import, Grid_export, Unit_level_generation, Embedded_generation, all in
kWh) are a different quantity and are deliberately not mixed in. The 'X' era,
1997-01..2012-09, is excluded.
