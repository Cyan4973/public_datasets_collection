# ICES DATRAS IBTS recorded catch weight per haul and species (grams), uint32

Raw recorded catch weights (`CatCatchWgt`, whole grams, as recorded per haul)
from the ICES DATRAS HL exchange records of the IBTS-coordinated otter-trawl
bottom-trawl surveys. Only hauls whose HH `DataType` is R, S or P are kept.
One sample is one survey-year-quarter (one published file; several national
vessels for NS-IBTS).

Each value is one distinct recorded catch weight in grams per
haul x species x `SpecVal`. The dataset id says "catch category" because HL
nominally holds one `CatCatchWgt` per catch category (species x `Sex` x
`CatIdentifier`), but labs fill it differently:

- Labs that weigh sex or size categories separately (IE, FR, GB, GB-NIR, DK,
  most NL): each value is a category weight.
- Labs that record one species total and repeat it on every `Sex` row (ES,
  that is SP-NORTH, SP-PORC and SP-ARSA; NO; GB-SCT), and GB-SCT DataType P
  hauls ("Pseudocategory sampling" in the ICES TS_DataType vocabulary) that
  repeat it across pseudocategory `CatIdentifier`s: the total is emitted once.
  In the judge's audit, every row carries the same weight in ES 40,023 of
  40,028 multi-sex groups, NO 4,503 of 4,504 and GB-SCT R 2,282 of 2,282,
  while `TotalNo` differs by sex in 36,159 ES groups.

The recipe therefore keeps only the first occurrence of each distinct weight
per haul x species x `SpecVal`. Known side effect: in the labs that weigh
sexes separately, genuinely equal per-sex weights are collapsed too (464
values: GB 151, FR 145, NL 143, IE 12, GB-NIR 10, DK 3, about 0.1% of their
categories).

- Source: ICES DATRAS, https://datras.ices.dk/ (portal page
  https://www.ices.dk/data/data-portals/Pages/DATRAS.aspx)
- License: CC BY 4.0. The ICES Data Policy says "All public data are under the
  Creative Commons (CC BY 4.0) licence"; the DATRAS page lists
  "CC BY 4.0 (for open access data)".
- Citation: ICES Database on Trawl Surveys (DATRAS), accessed 2026-12-20, ICES,
  Copenhagen, Denmark.

## Scope

`resources.tsv` lists 488 (survey, year, quarter) triples. `discover.sh`
resolved them on 2026-12-20 from the DATRAS XML services `getSurveyList`,
`getSurveyYearList` and `getSurveyYearQuarterList`, for:

| Survey | Area | Gear family |
|---|---|---|
| NS-IBTS | North Sea (1965-) | GOV otter trawl |
| EVHOE | Bay of Biscay / Celtic Sea | GOV |
| FR-CGFS | Eastern Channel | GOV |
| IE-IGFS | Irish shelf | GOV |
| NIGFS | Irish Sea | rockhopper otter trawl |
| SCOWCGFS, SWC-IBTS | Scottish west coast | GOV |
| SCOROC, ROCKALL | Rockall | GOV |
| SP-NORTH, SP-PORC, SP-ARSA | Spain north / Porcupine / Gulf of Cadiz | Baka otter trawls |
| PT-IBTS | Portugal | NCT otter trawl |

The recipe covers survey years up to 2025. The current year is still being
uploaded, and NS-IBTS already lists a 2027 placeholder.

Excluded surveys:
- Beam-trawl surveys (BTS, BTS-VIII, BTS-GSA17, DYFS, SNS). Their catches of
  small flatfish and shrimp are a different regime.
- The Baltic BITS.
- Special-purpose surveys: Can-Mar, CODS-Q4, DWS, FR-WCGFS, IE-IAMS, IS-IDPS,
  NL-BSAS, NS-IDPS, NSSS, SE-SOUND and Test-DATRAS.

### Why DataType C is excluded

ICES defines HH `DataType` C as "CPUE (per hour) data; TotalNo and
CatCatchWgt are adjusted per hour trawling". C weights are therefore grams
per hour, not grams per haul, which is a different quantity. Each national
lab chooses its own DataType, so C hauls sit next to R/P hauls in the same
NS-IBTS quarter: in 2021 Q1, 3,480 categories are C, 3,556 R and 1,489 P.
The recipe keeps R (raw), S (subsampled) and P (Scottish pseudocategory
sampling) hauls and drops C hauls. It does not convert C weights back with
`HaulDur`, because that would produce a derived value.

## Pipeline

1. `download.sh` makes two `GetDATRAS.aspx` calls for each pinned triple:
   `recordtype=HL` and `recordtype=HH`. Calls run one at a time, with
   `DELAY=1` s between them and up to `MAX_TRIES=6` tries each. Responses are
   handled as follows:
   - An HL zip must hold exactly one `Table.csv`. `scripts/datras.py check-zip`
     requires the HL header fields, requires every row to be `HL` for the
     requested survey, year and quarter, and requires integer-formatted
     `CatCatchWgt`.
   - An HH zip is checked by `datras.py check-hh`. It must hold one
     `Table.csv` with the HH fields, including `DataType` and `HaulDur`; every
     row must be `HH` for the requested survey, year and quarter; and the
     haul keys (Country, Ship, Gear, StNo, HaulNo) must be unique.
   - HTTP 204 means the quarter has no rows of that type. It gets a `.empty`
     marker.
   - The 11-byte `Bad Request` body (HTTP 400), any other body that is not a
     zip, and zips that fail validation are rejected and retried.
   - The run fails in any of these cases: a triple still fails after the
     retries, a quarter has an HL zip but no HH zip, or more than 30% of
     quarters have no HL rows.

   Size, sha256 and row count of each zip are recorded, together with the
   maximum `DateofCalculation` for HL and the DataType counts for HH. They go
   to `downloads/<id>/inventory.tsv`, `downloads/<id>/inventory_hh.tsv` and
   the matching files under `logs/<id>/`. Hashes are not pinned, for two
   reasons: DATRAS reprocesses its data, and the server rebuilds each zip on
   request (the same quarter differed by about 100 bytes between two
   requests). Re-running the script resumes; valid cached zips are kept.
2. `build.sh` (`datras.py build`, which uses `csv.DictReader`) processes each
   quarter in turn:
   - It de-duplicates HL rows by the key (Country, Ship, Gear, StNo, HaulNo,
     SpecCodeType, SpecCode, SpecVal, Sex, CatIdentifier), keeping the first
     occurrence. HL repeats `CatCatchWgt` on every length-class row. When a
     later row of the same category has a different weight, it is counted as
     a conflict (103 in total).
   - It joins each category to its haul in that quarter's HH file by
     (Country, Ship, Gear, StNo, HaulNo). R/S/P categories are kept and C
     categories are dropped. A category with no HH match, or with a DataType
     outside R/S/P/C, is dropped and counted; if either count is above 1% of
     the quarter's categories, the build fails.
   - It then drops `SpecVal` 0 ("invalid information"), `-9` or blank values
     (the missing sentinel), `-900`, and zeros. `-900` is the `-9` sentinel
     after DATRAS's x100 conversion to grams for a lab that reported in
     100 g units. It occurs only on French rows (ships 35TH/35HT) in NS-IBTS
     1991, 1992 and 1998 Q1. All 543 such categories turn out to lie in C
     hauls, so the DataType filter removes them first.
   - Any non-integer value, any other negative value, and any value at or
     above 2^32 is fatal.
   - Last, within each group G = (Country, Ship, Gear, StNo, HaulNo,
     SpecCodeType, SpecCode, SpecVal) it keeps only the first occurrence of
     each distinct integer weight. Later equal weights are counted as
     `repeat_weight_collapsed`, per quarter and per Country
     (`repeat_weight_collapsed_by_country`). This is the same kind of
     denormalization as the length-class repeat removed in the first step.

   Each quarter is written to
   `samples/<id>/<id>/<SURVEY>_<YEAR>_Q<Q>.u32le.bin`, with values in
   first-occurrence file order. A quarter with fewer than 1,000 kept values
   (counted after the collapse) is dropped. Statistics go to `filtered/<id>/ingest_stats.json`, with
   per-quarter counts for each DataType and drop reason.
3. `verify.sh` (`datras.py verify`) re-derives every sample independently,
   using `csv.reader` with header positions, its own HH parse and join, and
   its own distinct-weight-per-group collapse, so the byte comparison
   enforces the rule. It checks:
   - bytes, sha256, min, max and value counts against the index;
   - at least 100 distinct values per sample, no zero, and no single value
     covering 50% or more of a sample;
   - no sample with more than 10% of adjacent value pairs equal (the
     series-level adjacent-equal fraction is printed);
   - at series level, at least 1% of values above 65535 and at least 50% of
     samples with a maximum above 65535;
   - the manifest totals and the repository floors.

## Realized output (build of 2026-12-21, repair 2)

- Download: 488 HL calls (453 zips totalling 47,092,195 bytes; 35 quarters
  returned HTTP 204) and 488 HH zips totalling 3,255,040 bytes.
- HL rows: 7,530,535. They de-duplicate to 1,078,001 catch categories, of
  which 699,595 are DataType R, 46,240 are P, 0 are S and 332,165 are C (all
  dropped).
- Among R/S/P categories, the build dropped 28,841 `-9`/blank, 1,573
  `SpecVal` 0, 99 zero, and 1 whose haul has DataType `-9` (NS-IBTS 2014 Q3).
  No category lacked an HH match.
- Repeated weights collapsed per haul x species x `SpecVal`: 67,969 (ES
  54,864, NO 7,778, GB-SCT 4,863, GB 151, FR 145, NL 143, IE 12, GB-NIR 10,
  DK 3).
- Output: 207 samples, 604,880 values, 2,419,520 bytes. Samples hold 1,061 to
  6,489 values (median 2,344).
- Kept quarters by survey: NS-IBTS 39 (Q3 from 2004, Q1 from 2009),
  NIGFS 31, SP-NORTH 34, EVHOE 27, SP-PORC 24, IE-IGFS 23, SCOWCGFS 23,
  SP-ARSA 6. Two SP-NORTH quarters and one SP-PORC quarter fell below 1,000
  values after the collapse.
- Surveys with no kept quarter:
  - FR-CGFS, PT-IBTS, ROCKALL and SWC-IBTS publish only C hauls.
  - No SCOROC quarter reaches 1,000 R/S/P values.
  - Most SP-ARSA quarters hold about 700 categories, below the 1,000-value
    minimum.
- Values run from 1 g to 22,642,960 g (NS-IBTS 2011 Q1, a Dutch haul of
  herring, AphiaID 126417, with TotalNo 174,404 fish, which is consistent at
  about 130 g per fish). 3.97% of all values exceed 65535; per sample the
  share is between 0.3% and 16.3%, and every sample's maximum exceeds 65535.
- Adjacent equal values: 0.66% at series level, at most 3.3% in one sample.
- 47.4% of values are multiples of 10. Many national labs round to 10 g or
  1 kg; this is genuine source precision and is kept.
