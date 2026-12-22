# STB Public Use Waybill freight revenue uint32 development

## Outcome

Accepted `stb_puws_rail_waybill_freight_revenue_usd_u32` from the US Surface
Transportation Board (STB) Public Use Carload Waybill Sample (PUWS,
49 C.F.R. Part 1244). Each sample holds field 16, "Freight Revenue ($)": the
total line-haul revenue of one sampled rail waybill, origin to destination,
in whole US dollars. Every record of every annual public-use file from 1996 to
2024 is included. This is the corpus's first rail-freight and first STB
source. Local rail families so far cover only passenger delays and GPS speed.

## Source and rights

- Source: https://www.stb.gov/reports-data/waybill/, which links one
  `PublicUseWaybillSample<YEAR>.zip` per year under
  `https://www.stb.gov/wp-content/uploads/`. 2014 uses the `-Revised` file and
  2015-2018 use the `-REV-1-13-23` revisions, which fix the car-ownership field;
  the revenue field is unaffected.
- 29 zips, 758,227,559 bytes in total. Each zip's name and size, its record
  member's name, size and CRC32, and the expected record count are pinned in
  `resources.tsv`. `download.sh` writes a per-zip sha256 ledger.
- Record layout: the PUB*D "247-byte Record Layout" guides shipped in each zip
  give `16 Freight Revenue ($) 9 N 55-63` identically in 1996 and 2023.
- License: US Government work, public domain under 17 U.S.C. 105. The STB is
  a federal agency, and its waybill page publishes the Public Use file for
  anonymous download. The user-class and confidentiality rules on that page
  apply only to the confidential Waybill Sample. The site's policies page
  carries only a public-service and no-warranty disclaimer, with no copyright
  or reuse restriction. This is the same basis as the accepted BTS, FMCSA, SBA
  and FCC recipes.
- Caveat: the publisher states that revenue "may be masked and not equal to
  the actual revenue on the freight waybill" (49 C.F.R. 1244.3). The masked
  values are the published field and are kept as published.

## Shape and conversion

The natural record is one annual public-use record file: a fixed-width ASCII
file of 247-byte records with CRLF line ends. The member names differ by year
(`Public_u_y<YYYY>.asc`, `PU<YYYY>.DAT`, `PUB<YY>A.txt`,
`<YYYY>PUWS-REV-1-13-23.txt`, `PublicUseWaybillSample<YYYY>.txt`).

- Conversion: `int(rec[54:63])` is written as uint32 little-endian, one value
  per record, in published record order. Nothing is scaled, deflated,
  filtered or reordered, and zeros are kept.
- Members ignored:
  - 2000: `Public_a` and `Public_b`. Their sizes sum exactly to `Public_u`,
    which is used.
  - 2010: the `PUB10A.csv` duplicate.
  - 2008: `Records excluded from public sample.txt`, which has a different,
    non-public record format.
- Parser quirks: 2002-2004 pad numeric fields with spaces, which the parser
  accepts. 1996-1998 end with one trailing EOF byte, accepted only after the
  last record.
- Missing values: a blank or malformed revenue field would be dropped and
  counted, and more than a trace is fatal. None occurred.
- Sampling-design break: in 2021 (EP 385 Sub-No. 8), the single-car carload
  stratum moved from 1/40 to 1/5 sampling, and TOFC/COFC moved to its own
  stratum 6, which stays at 1/40. 2021-2024 files are therefore about 3x larger,
  and their mixture leans towards single-car waybills: median $3.6k-4.1k
  versus $1.0k-1.8k before. Per-component medians are continuous across the
  break, so the field, unit and process are unchanged.

## Accepted output

- Primary series: `freight_revenue_usd_u32` (uint32, little-endian, native
  numeric)
- Samples: 29 (one per data year, 1996-2024)
- Primary values: 23,892,690
- Primary bytes: 95,570,760
- Minimum sample: 510,453 values (1996)
- Median sample: 640,771 values
- Maximum sample: 2,166,913 values (2024)
- Value range: 0 to 8,441,737 (2008). 4.03% of values exceed 65,535
  (1.5-7.2% per year). 11,793 zeros, mostly in 2001-2008.
- Distinct values per year: 47,665-69,121. Top-value share at most 0.78%.
- Blank or malformed revenue fields: 0 in every year.
- Aggregate SHA-256 of the 29 samples concatenated in year order:
  `c99b411664ad4202f45c9a8d98eab3de29a1322e0cf5fa8fcdf667fe344678e8`
- Strict v2: OK. best_bf 2.415 (top op `zl.sparse_num`), gap 0.17%.
  Nearest is `tr_ood:boem_ogora_completion_monthly_oil_volume_u32` at
  fdist 0.273, d_bf 3.6%, c_top3 7.2%, so not a clone. There are no redundant,
  sibling, fill or interleave flags.

The local build and the independent byte-for-byte verification both
completed successfully against the pinned archives.

## Judge checks

- `gate.py` gives PASS with no warnings. I re-ran `verify.sh` myself: exit 0,
  all 29 samples re-derived byte for byte by the independent fixed-stride
  reader, and index, ledger and manifest totals consistent.
- `build.sh` reads only local zips. `download.sh` uses anonymous curl with no
  credentials.
- I decoded every sample with `struct` and recomputed per-year min, median,
  p99, max, distinct count, top share, share above 16 bits, round-number
  shares, zeros and adjacent repeats. All agree with the index and the
  README.
- Field alignment: I re-parsed the source members of 10 years (1996, 1999,
  2001, 2002, 2004, 2008, 2014, 2020, 2021, 2024). Expanded freight revenue
  (cols 231-241) equals revenue × theoretical expansion factor (cols 100-102)
  in 100.00% of records each year. Median revenue per billed ton is
  $32-79, plausible.
- The PUB1996D.doc and PUB23D.docx layout tables both give field 16 at
  cols 55-63.
- Natural records, not concatenations: exact duplicate lines are at most
  0.4% per file. The 15-19% adjacent repeats in 1996-2001 come from
  non-identical records grouped by the publisher's file order.
- The 2021 break is explained by the stratum and expansion-factor counts.
  Single-car and TOFC component medians are stable across it, so I judged
  it within-family, not a regime mix.
- Rights: I read the STB waybill page and the STB policies page myself.
  There is no restrictive term, and the federal-agency public-domain basis
  is confirmed.
- Novelty: `novelty.py` URL, term, type, instrument and archive queries give
  no STB, waybill or rail-freight match locally, in the registry, the ledger
  or downstream. Labelled `new_source`, not `new_modality`, because other
  u32 USD amount families exist.
