# NOAA NCEI observatory three-hour K indices (UInt8)

The three-hour-range **K index** is a single digit, 0-9, defined by Bartels.
Each magnetic observatory reads its magnetograms for every 3-hour UT interval
of the day. It takes the range of the more disturbed horizontal component,
after removing the regular quiet-day variation, and converts that range to
the digit on a quasi-logarithmic scale. The K=9 lower limit is set per
station by geomagnetic latitude, so the digit is meant to be comparable
between stations. The planetary Kp index is built from these local K
values. Each day carries eight values, K1..K8, for 00-03 .. 21-24 UT.

NOAA NCEI (formerly NGDC / World Data Center A for Solar-Terrestrial Physics)
publishes the observatory K values it archived as fixed-column ASCII tables
in `stp/space-weather/geomagnetic-data/INDICES/RELATED_INDICES/K_INDICES/`.
This recipe keeps **every long-span observatory file** in that directory and
emits one uint8 sample per file. A sample holds the K digits of every
complete day, written unchanged and in stored (time) order.

- One series, `k_index_u8` (primary): 24 samples, 1,378,752 values
  (172,344 complete days), median 50,840 values per sample, all values 0..9.
- 20 observatories: 19 multi-year files, with first kept day 1947-01-01
  (Honolulu) and last kept day 1993-08-31 (Kakioka), plus 5 yearly Nagycenk
  files for 1994-1998.
- The derived daily SUM and A-index (AK) columns are never emitted.

## Source and rights

- Listing (2026-12-24): 38 file entries. The 24 used files, 6,109,146 bytes,
  are pinned by name, size and SHA-256 in `scripts/pinned_files.tsv`.
  `download.sh` checks that every pinned name is still listed, then fetches
  and re-validates each file: exact size, exact hash, and a full parse under
  the build rules.
- Not used: 13 short 2002 monthly snippets in other layouts, all well under
  one year. These are `chambon_0202..0206.txt`, `chambon_la_foret0201.txt`,
  `lovo0201/0203/0204/0205.txt`, `kakioka200201`, `kanoya` and `memambetsu`.
  The IAGA-style snippets have 4-digit K groups.
- Layout reference: `indices.doc` (pinned) gives the line layout
  `OBS YYMMDD K1 K2 K3 K4 K5 K6 K7 K8 SUM AK`.
- Rights: the NCEI ISO 19115-2 record `gov.noaa.ngdc.stp.indices:G00590`
  ("K Indices of Magnetic Activity Relative to an assumed Quiet-day for each
  3-Hour Period") states "Use Constraints: None" and "Access Constraints: No
  Constraints". `download.sh` requires both strings on every run. This is the
  same NCEI/NGDC STP public-domain basis as the accepted
  `ncei_idd_ionosonde_hourly_critical_frequency_u8`.

## Decode (`scripts/kindex.py`)

**Spaced layout (19 files).** Lines are 34 characters. K1..K8 are read only
from columns 12, 14, ..., 26, never by splitting on whitespace, so SUM and AK
cannot leak in. Columns 3, 10, 11, 13..25 and 27 must be blank. The rules:

- A trailing `\r` is tolerated (none occur).
- Text beyond column 34 must be blanks and is cut. One Port Moresby line
  carries 22 trailing blanks.
- After that cut, a line must be 34 characters, or 10 for a label-only day
  such as `KAK 570101`. Any other length is fatal.
- These lines are dropped and counted per sample:
  - OBS code not in the pinned set (`GNB,GNA` for Gnangara): 1 line, the
    `odG` row at Port Moresby, 1984-03-01.
  - exact repeat of an earlier full line: 365 lines. Mawson's file repeats
    its whole 1975 block verbatim right after a block also labelled 1975,
    and 1974 is absent.
  - non-blank separator column: 2 lines with misaligned `****` rows,
    `KAK 700328  2 211 5 2 4 2 2 30****` and `KNY 710629  113 2 ...`.
  - blank day (no K digit): 2,304.
  - partial day (some K slots blank): 1,085.
- The date label is not used for selection. The files hold dozens of
  keying typos: single out-of-order labels, `FRD 861131`, `NEW 72 3   `,
  `940929` for 940919. Stored line order is kept, and label irregularities
  are only counted (`info_counts` in the index).

**Packed layout (`Nagycenk.94`..`98`).** Lines are 20 characters,
`YYMMDD  KKKKKKKK  SS`. Every line must match exactly. A file must run from
YY0101 to YY1231 with exactly one line per day of the year. There are no
blank or partial days.

Build and verify fail on any value above 9, on a series with fewer than 3
distinct values, and on any pin mismatch. SUM disagreement with the K sum is
counted, not acted on. San Juan's SUM column is 3x the K sum for long
stretches, which is a source quirk of the derived column.

Each kept K digit is written as one byte: `ord(c) - 48`.

## Output

- `samples/ncei_stp_observatory_three_hour_k_index_u8/k_index_u8/<name>.bin`:
  raw uint8, a whole number of days (value_count % 8 == 0).
- `index/ncei_stp_observatory_three_hour_k_index_u8/samples.jsonl` holds the
  standard fields plus `source_file`, `source_sha256`, `observatory`,
  `obs_codes`, `first_kept_label`, `last_kept_label`, `kept_days`,
  `drop_counts`, `info_counts`, `min`, `max`, `histogram_0_9`,
  `h0_entropy_bits` and `sha256`.
- `filtered/.../build_stats.json` holds the aggregate histogram, H0 and drop
  totals.

Realized per sample, from the 2026-12-24 pins. The kept-label span shows the first and last kept stored labels, written as dates. Kanoya's file name says 199210, but its labels run to 1993-12-31 and K is blank after 1993-10-31.

| sample | file | OBS | kept labels | days | values | blank | partial | other drops | H0 bits | max |
|---|---|---|---|---|---|---|---|---|---|---|
| `nagycenk_1994` | Nagycenk.94 | (none) | 940101..941231 | 365 | 2920 | 0 | 0 | - | 2.60 | 8 |
| `nagycenk_1995` | Nagycenk.95 | (none) | 950101..951231 | 365 | 2920 | 0 | 0 | - | 2.50 | 7 |
| `nagycenk_1996` | Nagycenk.96 | (none) | 960101..961231 | 366 | 2928 | 0 | 0 | - | 2.34 | 6 |
| `nagycenk_1997` | Nagycenk.97 | (none) | 970101..971231 | 365 | 2920 | 0 | 0 | - | 2.31 | 7 |
| `nagycenk_1998` | Nagycenk.98 | (none) | 980101..981231 | 365 | 2920 | 0 | 0 | - | 2.51 | 8 |
| `barrow_brw_197001_197503` | barrow197001-197503 | BRW | 1970-01-01..1975-03-24 | 1837 | 14696 | 56 | 24 | - | 2.71 | 9 |
| `boulder_bou_197001_197802` | boulder197001-197802 | BOU | 1970-01-01..1978-02-28 | 2957 | 23656 | 3 | 21 | - | 2.41 | 9 |
| `canberra_can_198001_199112` | canberra198001-199112 | CAN | 1980-01-01..1991-12-30 | 4252 | 34016 | 66 | 65 | - | 2.41 | 8 |
| `college_cmo_195701_199106` | college195701-199106 | CMO | 1957-01-01..1991-06-30 | 12591 | 100728 | 0 | 7 | - | 2.77 | 9 |
| `fredericksburg_frd_195701_199106` | fredericksburg195701-199106 | FRD | 1957-01-01..1991-06-30 | 12444 | 99552 | 0 | 3 | - | 2.42 | 9 |
| `gnangara_gna_195901_199112` | gnangara195901-199112 | GNB,GNA | 1959-01-01..1991-12-31 | 11902 | 95216 | 54 | 97 | - | 2.43 | 9 |
| `guam_gua_197001_198612` | guam197001-198612 | GUA | 1970-01-01..1986-12-31 | 6132 | 49056 | 27 | 50 | - | 2.26 | 9 |
| `hermanus_her_195707_199212` | hermanus195707-199212 | HER | 1957-07-01..1992-12-31 | 12874 | 102992 | 273 | 2 | - | 2.42 | 9 |
| `honolulu_hon_194701_199012` | honolulu194701-199012 | HON | 1947-01-01..1990-12-31 | 15816 | 126528 | 108 | 147 | - | 2.30 | 9 |
| `kakioka_kak_195704_199308` | kakioka195704-199308 | KAK | 1957-05-01..1993-08-31 | 12645 | 101160 | 868 | 0 | malformed 1 | 2.32 | 9 |
| `kanoya_kny_195801_199210` | kanoya195801-199210 | KNY | 1958-01-01..1993-10-31 | 13087 | 104696 | 61 | 0 | malformed 1 | 2.33 | 9 |
| `kerguelen_kgl_196301_198112` | kerguelen196301_198112 | KGL | 1963-01-01..1981-12-31 | 6144 | 49152 | 3 | 62 | - | 2.48 | 9 |
| `lunping_lpn_196901_199212` | lunping196901-199212 | LPN | 1969-01-01..1992-12-31 | 8705 | 69640 | 15 | 46 | - | 2.19 | 9 |
| `mawson_maw_195705_199104` | mawson195705-199104 | MAW | 1957-07-01..1991-04-30 | 11529 | 92232 | 681 | 208 | duplicate_line 365 | 2.77 | 9 |
| `newport_new_197001_198204` | newport197001-198204 | NEW | 1970-01-01..1982-04-30 | 4502 | 36016 | 0 | 1 | - | 2.47 | 9 |
| `portmoresby_pmg_195803_199112` | portmoresby195803-199112 | PMG | 1958-03-10..1991-12-31 | 11993 | 95944 | 70 | 295 | obs_mismatch 1 | 2.35 | 9 |
| `san_juan_sjg_197001_198712` | san_juan197001-198712 | SJG | 1970-01-01..1987-12-31 | 6538 | 52304 | 7 | 29 | - | 2.35 | 9 |
| `sitka_sit_196401_198612` | sitka196401-198612 | SIT | 1964-01-01..1986-12-31 | 8398 | 67184 | 0 | 3 | - | 2.60 | 9 |
| `tucson_tuc_197001_198612` | tucson197001-198612 | TUC | 1970-01-01..1986-12-31 | 6172 | 49376 | 12 | 25 | - | 2.42 | 9 |

Aggregate histogram for K = 0..9:
147,522 / 318,785 / 386,228 / 293,710 / 135,233 / 63,563 / 24,384 / 7,535 /
1,422 / 370. Aggregate H0 is 2.51 bits. Per-sample H0 ranges from 2.19 bits
(Lunping) to 2.77 bits (College and Mawson, both auroral zone). On the probe
files, College compresses 3.17x with xz -9e and 3.09x with zstd -19.

Files with internal gaps, counted from stored labels:

- Kerguelen has no 1967-1968 (labels jump from 1966-12-31 to 1969-01-01).
- Fredericksburg jumps from 1987-12-31 to 1988-06-01.
- Mawson lacks 1974 (see the duplicate block above).

Samples are not cut at these gaps. The sample is the archived file.

## Homogeneity and caveats

- **One quantity, one generation process.** Every value is a local K digit
  scaled by an observatory under the same IAGA/Bartels rules, at 3-h UT
  cadence. Station latitude changes the activity distribution: auroral
  College and Mawson have more K>=5. That is regime content within one
  quantity, not a different unit. No other column is mixed in.
- **Nagycenk differs in layout and era only.** It uses the packed layout and
  covers 1994-1998, after the other files end. Its yearly files are small
  natural records (2,920-2,928 values each) and are kept as separate samples,
  not concatenated.
- **Scale of the collection.** The whole published population of this
  directory comes to only 1.38 MB of values. This is the natural scope of
  the source.
- **Strict v2 risk.** The family is a low-cardinality ordinal with a strong
  8-per-day pattern. It may sit near other small-integer code families,
  e.g. `dwd_cdc_subdaily_wind_force_beaufort_u8` (Beaufort 0-12, 3 per day).
  The gate decides this.

## Scripts

- `download.sh`: rights check, docs, listing check, then the 24 pinned files.
  Each is resumable with curl `-C -` and validated by `kindex.py validate`.
- `build.sh` runs `scripts/kindex.py build`.
- `verify.sh` runs `scripts/verify_kindex.py`, an independent regex-based
  re-derivation. It compares bytes, sha256, histograms, drop counts, the
  floors and the manifest totals.
