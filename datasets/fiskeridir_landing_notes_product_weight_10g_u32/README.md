# fiskeridir_landing_notes_product_weight_10g_u32

Norwegian first-hand fish sales notes (sluttsetlar), 2018-2023. Each value is
the weighed net product weight (`Produktvekt`) of one sales-note line: one lot
of one species, product condition, quality, size grade and intended use, sold
by a fisher to a buyer through a sales organisation (fiskesalslag). The value
is stored exactly as an integer number of 10 g units (kg x 100), as a
little-endian `uint32`. There is one sample per (year, sales organisation),
and values keep the published row order.

## Source and license

- Dataset page: <https://www.fiskeridir.no/statistikk-tall-og-analyse/data-og-statistikk-om-yrkesfiske/apne-data-fangstdata-seddel-koblet-med-fartoydata>
  ("Åpne data: fangstdata (seddel) koblet med fartøydata", Fiskeridirektoratet).
- Files: `https://register.fiskeridir.no/uttrekk/fangstdata_<YEAR>.csv.zip`.
  Each is one zip member `fangstdata_<YEAR>.csv`: semicolon-separated UTF-8
  with a BOM, quoted text, decimal comma, LF line ends, 133 columns, about
  1.0-1.2 GB inflated.
- Documentation: "Datadokumentasjon for fangst (seddel) og fartøy",
  `Dokumentasjon_Fangst_Fartøy_Åpne_Data.pdf`, linked from the dataset page.
- License: the page says "All bruk av data fra Fiskeridirektoratet er underlagt
  Norsk lisens for offentlige data (NLOD)". The licence page
  <https://www.fiskeridir.no/statistikk-tall-og-analyse/lisens-for-bruk-av-fiskeridirektoratets-data>
  says the data "kan fritt viderebrukes" (may be freely reused). It requires
  the attribution "Kilde: Fiskeridirektoratet", without implying endorsement.
  Its acceptance sentence links to NLOD 1.0 (<https://data.norge.no/nlod/no/1.0>).

## Field semantics (from the documentation PDF)

- `Produktvekt`: "Kvantum i netto produktvekt i kg. Informasjonen er komplett."
  This is the net product weight. `Bruttovekt` adds water, packaging and
  pallets. `Rundvekt` is `Produktvekt` x a conversion factor and is 0 for
  by-products. Neither of those is emitted.
- `Dokumenttype (kode)`: "Denne tabellen inneheldt berre dokumenttype
  0=sluttsetel og 1=landingssetel." The documentation warns that for recent
  data a quantity can sit on both a sales note and a landing note, until it
  has been written down ("nedskrive") on the landing note. In the probed
  partials, landing-note lines almost always carry `Produktvekt` 0 (4,321 of
  4,322 in a 2018 partial). The recipe therefore keeps **sales-note lines
  only** (`Dokumenttype` 0). Any other document type is fatal.
- `Dokument versjonsnummer`: "Berre siste gjeldande versjon av dokumentet vises
  i tabellen". Only the current version of each note is published, so
  corrections replace lines rather than appearing as negative lines. Any
  negative value that does appear is still counted, as described below.
- `Salgslag (kode)`: 2 Skagerakfisk S/L (named "Fiskehav SA" in 2023 after
  the merger with Rogaland), 3 Rogaland Fiskesalgslag SL, 4 Vest-Norges
  Fiskesalslag, 6 Sunnmøre og Romsdal Fiskesalslag, 7 Norges Råfisklag,
  8 Norges Sildesalgslag, 10 "Fangst registrert på annen måte". Document
  numbers are "unikt innanfor eit salslag innanfor eit år": each organisation
  issues its own annual sales-note series. That is the sample boundary.

## Why only some organisations and only 2018-2023 (homogeneity)

`Produktvekt` is published with at most 2 decimals from 2018 on. Earlier years
use 1 decimal for everyone. The probes (partial inflates of the 2018 and 2023
zips, about 18k lines each) show that the resolution depends on the issuing
organisation:

| Salgslag | 0 dec | 1 dec | 2 dec | effective lattice |
|---|---|---|---|---|
| 3 Rogaland (2018) | 73 | 442 | 2,328 | 0.01 kg |
| 2 Fiskehav (2023) | 114 | 590 | 3,780 | 0.01 kg |
| 4 Vest-Norges (2018 / 2023) | 123 / 205 | 506 / 786 | 2,625 / 5,044 | 0.01 kg |
| 6 Sunnmøre og Romsdal (2018 / 2023) | 4,287 / 2,592 | 418 / 217 | 1,328 / 487 | 0.01 kg (many whole-kg lots) |
| 7 Norges Råfisklag (2018 / 2023) | 169 / 220 | 1,309 / 1,925 | 0 / 0 | **0.1 kg** |
| 8 Norges Sildesalgslag (2018 / 2023) | 625 / 861 | 0 | 0 | **1 kg** |

The full build confirmed this on every sales-note line of 2018-2023: codes 7
and 8 never use the 0.01 kg digit (0 of 4.23 million code 7 lines, 2 of
132,411 code 8 lines). In the included organisations, 3.1-26.2% of the values
per (year, organisation) have a non-zero 0.01 kg digit.

Note the limits of the "lattice" argument. Within an included organisation the
resolution is a property of the line, not of the organisation. Most lots are
whole kg (48-90% of values per sample) or 0.1 kg. The 0.01 kg digit is
strongly seasonal: for code 2 it is used on about 0.1-1% of lines in
January-June and on 10-25% in July-September. A 2018 breakdown attributes
most of the 2-decimal lines to pot (teiner) catches of "Flatfisk, annen
bunnfisk og dypvannsfisk" (the live-wrasse fishery for salmon farms; the two
3-decimal lines below are Berggylt/Bergnebb). Every sample is still one
quantity in one unit (10 g), stored exactly. Codes 7 and 8 are excluded
because their streams are structurally coarser (all multiples of 10 and of
100 units), which would put different tick lattices into one series.

Checks (build and verify): if more than 0.5% of the code 7 or 8 weights in a
year use the 0.01 kg digit, the run fails. Every emitted sample must have at
least 1% of its values with a non-zero 0.01 kg digit (5% was the first
threshold and failed on 2018 code 2, at 3.1%). Verify also requires at least
one such value in every landing month with 500 or more lines; the realized
minimum is 3 per month. That rule catches an organisation abandoning the
0.01 kg digit. A share-per-month rule would wrongly fail on the seasonal
pattern.

The only Produktvekt values with more than 2 decimals in the six pinned files
are two lines of one 2022 Sunnmøre og Romsdal sales note (Dokumentnummer
274712, lines 1 and 2: '9,576' kg Berggylt and '8,184' kg Bergnebb, both
live). They are dropped (not rounded) by an exact allowlist keyed on (year,
Salgslag, Dokumentnummer, Linjenummer, text). Build and verify each require
the allowlist to match exactly; any other value with more than 2 decimals is
still fatal. No empty or negative Produktvekt occurs in any year (all document
types and organisations scanned).

2024, 2025 and 2026 are excluded. Their files are regenerated daily
(Last-Modified 2026-12-21), so they cannot be pinned. 2018-2023 had
Last-Modified dates between 2024-08-06 and 2026-01-27.

## Download

`download.sh` fetches the six zips (332,723,929 bytes in total) with
`curl -fL -C - --retry 10 --speed-limit 1024 --speed-time 120` into `.part`
files. Each file is validated against `scripts/pins.tsv`:

- the byte size;
- exactly one member, named `fangstdata_<YEAR>.csv`;
- the member CRC32 and uncompressed size, taken from the central directory
  with small range requests on 2026-12-21;
- the required header columns;
- a full inflate, which checks the CRC;
- the sha256, if it is pinned.

`SHA256SUMS` is written after the download. If upstream regenerates a file,
validation fails and the pins must be refreshed.

## Build

`scripts/fangst.py build` streams each year in parallel, using `zipfile` and
`TextIOWrapper(utf-8-sig)` with `csv.reader(';', strict=True)`. Columns are
found by header name. Every row must have exactly the header's field count.
`Produktvekt` must match `^-?[0-9]+(,[0-9]+)?$` in every sales-note line. It
is converted with `Decimal(s.replace(',', '.')) * 100` and an exact-integer
check. More than 2 decimals (outside the two-line allowlist above), or a value of 2^32 units or more, is fatal
(2^32 units is 42,949,672.95 kg).

For included lines, empty and negative values are dropped and counted. The
run fails if they exceed 0.1% of a year's included lines. Zeros are kept.
Output:

- `samples/<id>/produktvekt_10g_u32/<YEAR>_salgslag<CODE>.bin`
- `index/<id>/samples.jsonl`, which adds the fields `year`, `salgslag_code`,
  `salgslag_name`, `min`, `max` and `sha256`
- `index/<id>/build_report.json`, with per-sample statistics (zeros, median,
  max, distinct values, top fill, hundredths-digit share, whole-kg share,
  per-month lattice counts) and per-year exclusion counts (landing-note lines,
  coarse organisations, other codes, missing, negative, duplicate
  (Salgslag, Dokumentnummer, Linjenummer) keys, Fangstår distribution)

## Verify

`scripts/verify_fangst.py` does not import the builder. It re-derives every
sample with `csv.DictReader` and integer string arithmetic, then checks:

- the sample bytes, sha256 and index fields;
- the exact sample set, with at least 3 organisations per year;
- the coarse-exclusion, per-sample lattice and per-month lattice rules;
- no constant sample, top-value fill below 80%, and distinct values at least
  2% of the values;
- the floors, the 1 GB cap and the manifest `sample_count` and
  `total_size_bytes`.

## Realized scope (build 2026-12-21)

There are 20 samples, 1,384,481 values and 5,537,924 bytes. Codes 2, 3, 4 and
6 are present in 2018-2019. From 2020 code 3 (Rogaland) is gone: it merged
into code 2, which is named "Fiskehav SA" from 2020. Codes 2, 4 and 6 remain
from 2020 to 2023.

| year | code 2 | code 3 | code 4 | code 6 |
|---|---|---|---|---|
| 2018 | 142,525 | 32,126 | 46,132 | 48,586 |
| 2019 | 121,506 | 34,542 | 52,076 | 47,127 |
| 2020 | 135,848 | - | 42,975 | 50,516 |
| 2021 | 121,495 | - | 44,258 | 50,118 |
| 2022 | 117,423 | - | 41,783 | 50,061 |
| 2023 | 120,049 | - | 38,244 | 47,091 |

- Median sample: 49,323.5 values (mean of the two middle samples). Smallest: 32,126.
- Per-sample medians run from 9.5 kg to 56 kg.
- Maximum: 71,051,300 units (710,513 kg, a pelagic lot), about 1.7% of the
  uint32 range.
- 91,752 values (6.6%) exceed 65,535, so uint16 would not hold them.
- No emitted value is 0. The landing-note lines, which carry the zeros, are
  excluded.

Excluded lines over the six years: 560,769 landing-note lines (Dokumenttype
1), 4,228,812 code 7 lines, 132,411 code 8 lines and the 2 allow-listed lines.
There are no duplicate (Salgslag, Dokumentnummer, Linjenummer) keys among the
included lines, and Fangstår always equals the file year.

## Nearest relatives / risks

- `ices_datras_hl_catch_category_weight_g_u32` holds research-survey haul
  catch weights in grams. This recipe holds commercial first-hand-sale weighed
  lots on a 10 g lattice, with an industrial pelagic tail.
- `fdic_sod_branch_deposits_kusd_u32`, `usda_rma_*` and `magyp_*` are other
  heavy-tailed administrative `uint32` columns. They could be close on Strict
  v2 features; this is unmeasured.
- Norges Råfisklag, the largest organisation, is left out because of its
  0.1 kg lattice. It would be a separate family, for example in 100 g units.
