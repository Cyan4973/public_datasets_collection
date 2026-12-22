# FAOSTAT QCL: national live-animal stocks in head, UInt32

FAOSTAT *Production: Crops and livestock products* (QCL), element 5111
**Stocks** in head (unit `An`): the national inventory of each live-animal
species, for every country/territory, one FAOSTAT reference year per sample
(1961-2024).

- Source: `Production_Crops_Livestock_E_All_Data_(Normalized).zip` from
  `bulks-faostat.fao.org` (33,921,825 bytes, Last-Modified
  `Wed, 31 Dec 2025 11:33:28 GMT`, release 2025-12-31 per `datasets_E.json`).
  The data member is a 545,005,770-byte latin-1 CSV (CRC-32 `0x4cca34d9`,
  4,209,110 rows according to the catalog). It is streamed with `zipfile` +
  `csv` and never extracted.
- Species (10): Asses, Buffalo, Camels, Cattle, Goats, Horses, Mules and
  hinnies, Other camelids, Sheep, Swine / pigs.
- Output: 64 samples (one per year), uint32 little-endian.
  Realized (build 2026-12-21): 71,388 values, 285,552 bytes; per-year counts
  from 1,053 to 1,192, median 1,147.5. Every year from 1961 to 1991 has 1,054
  values (the same area/species cells; former states USSR, Yugoslav SFR,
  Czechoslovakia and others stand in for their successors). The count rises
  to about 1,170-1,190 after 1992. The early-year median is therefore
  1,054, above 1,000.
- Starting from 117,255 element-5111 rows, the build dropped 27,463
  aggregate-item rows (1746/1749), 17,276 region rows (Area Code >= 5000),
  552 missing rows (empty/M), and 576 China (351) composite rows. `verify.sh`
  confirms that 704/704 China item-years equal the sum of their parts within
  0.5%. Former-state rows kept in years with no successor: USSR 279,
  Yugoslav SFR 217, Sudan (former) 357, Ethiopia PDR 256, Belgium-Luxembourg
  220, Czechoslovakia 160, Serbia and Montenegro 84.
- Value profile: 469 zeros; 43,236 values above 65,535; 3,183 above 2^24.
  The maximum is 480,302,400 (2012). 37,978 distinct values overall. Many
  cells are rounded estimates: 38% of the values are multiples of 1,000 and
  13% are multiples of 10,000. That is the character of national livestock
  statistics.
- Flags: A 41,500, E 22,285, I 5,000, X 2,603. From 2015 on, most non-official
  cells move from E to I (FAO imputation methodology). The values stay the
  same FAO-published stock series.

## License

FAO Database terms of use
(<https://www.fao.org/contact-us/terms/db-terms-of-use/en/>, fetched
2026-12-21): "Unless specified otherwise in their metadata or webpage, all
datasets disseminated through FAO corporate statistical databases (see
examples in Annex 1) are licensed under the Creative Commons Attribution-4.0
International licence (CC BY 4.0)". Annex 1 lists FAOSTAT. The additional
terms forbid using the data to promote a commercial enterprise or implying FAO
endorsement, forbid misrepresenting the content, and fix the citation format:

> FAO. 2025. FAOSTAT: Production: Crops and livestock products (QCL).
> Accessed on 21 December 2026. https://www.fao.org/faostat/en/#data/QCL
> Licence: CC-BY-4.0.

The accepted `fao_wapor3_*` recipes rely on the same grant and caveats.

## Row policy

Starting from all element 5111 rows (unit asserted to be `An`):

| Rule | Why |
|---|---|
| Drop items 1746 *Cattle and Buffaloes* and 1749 *Sheep and Goats* (CPC `F1746`, `F1749`) | FAO aggregates of kept items; would double count |
| Drop Area Code >= 5000 | World, continents, sub-regions, EU, LDCs, LIFDCs, ... |
| Drop empty Value / flag `M` (`O`) | missing, "data cannot exist"; not imputed |
| Drop a composite/former parent area when any part has a value for the same item-year | China (351) = mainland + HK + Macao + Taiwan; Belgium-Luxembourg, Czechoslovakia, Ethiopia PDR, Serbia and Montenegro, Sudan (former), USSR, Yugoslav SFR |
| Keep everything else, including zeros and flags A/E/I/X | one FAO-published stock series |

Former states stay in the years where no successor reports (USSR up to 1991,
etc.), so every year is one non-overlapping cross-section of countries.
`verify.sh` checks that the dropped China (351) rows equal the sum of their
parts.

Excluded on purpose and never rescaled: poultry, rabbits and rodents
(element 5112, unit `1000 An`) and beehives (element 5114, unit `No`). Those
are other unit lattices, and rescaling thousands into heads would mix a
×1000 lattice into the series. Other livestock elements (Producing
Animals/Slaughtered, Milk Animals, Laying) are different quantities and are
not used.

The FAO flags are A (official), E (estimated), I (imputed by FAO), X
(external organization). Per-sample flag counts are recorded in
`samples.jsonl`. Many cells, especially for small territories, are FAO
estimates or imputations rather than national reports. They are kept as one
generation process: the FAO-published stock series.

## Sample boundary and order

The file is sorted by area name, then item name, element and year. Rows are
grouped by `Year`, and within a year the file order is kept: countries in
alphabetical order, each with its species in alphabetical order. One FAOSTAT
reference year is the natural record of these annual national statistics.
Years are never merged or split. The early years have fewer areas (no USSR or
Yugoslav successors), so their samples are smaller. The per-year counts are
reported honestly in the build log and in `ingest_stats.json`.

## Scripts

- `download.sh` fetches `datasets_E.json` (advisory: logs DateUpdate and
  FileRows), checks the remote Last-Modified (advisory), and downloads the
  zip with `curl -C -` (resumable, bounded by `--speed-limit/--speed-time`).
  It then pins the size and the SHA-256 (`ZIP_SHA256`, recorded from the
  first driver download) and runs `scripts/validate_download.py`. That
  script checks the member set, CRC-32 and sizes, the exact header, 14
  fields per row, that 5111 always means Stocks/`An`, that only the 10
  species and 2 aggregates appear, integer values below 2^32, known area
  codes, and the 1961..2024 year set.
- `build.sh` runs `scripts/build_faostat.py`, which uses the `csv` module.
  It writes the samples, `index/<id>/samples.jsonl` and
  `filtered/<id>/ingest_stats.json`.
- `verify.sh` runs `scripts/verify_faostat.py`, an independent bytes-regex
  re-derivation with no `csv` module. It compares every sample byte for byte
  and checks the index fields, duplicate keys, the China composite, the
  degeneracy thresholds (at least 500 values, at least 300 distinct, no
  value filling 50% or more, at least 1% of values above 65535), the median
  of at least 1,000 values, and the manifest totals.
- `scripts/policy.py` holds the shared pins and row policy.

## Resolution notes (author phase, 2026-12-21)

- HEAD on the zip: `content-length 33921825`,
  `last-modified Wed, 31 Dec 2025 11:33:28 GMT`, `accept-ranges: bytes`.
- A range GET of the zip tail gave the central directory: 5 members, with
  the CRC-32 and sizes pinned in `scripts/policy.py`. The code tables were
  decoded from the same range.
- A range GET of the first 4 MB, inflated (65 MB of CSV, areas Afghanistan
  to Chad), gave the schema, the value format `NNN.000000`, the empty-value
  form (bare, flag M), the element/unit pairs (5111 `An`, 5112 `1000 An`,
  5114 `No`) and the 5111 items. The build and verify scripts were
  self-tested on a synthetic zip made from this prefix, with injected China,
  USSR and World rows and a tamper test.
