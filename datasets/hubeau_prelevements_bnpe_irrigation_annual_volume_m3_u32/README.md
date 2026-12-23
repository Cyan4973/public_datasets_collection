# Hub'Eau BNPE irrigation annual abstraction volumes (m3), uint32

The French national register of water abstractions (BNPE, *Banque Nationale
des Prélèvements quantitatifs en Eau*) records, for every abstraction structure
(*ouvrage*: well, borehole, river intake, reservoir draw-off), the annual volume
of water withdrawn per usage. The volumes come from the water agencies' and
offices' abstraction-charge (*redevance prélèvement*) declarations and are
republished by the public Hub'Eau API under the Etalab Licence Ouverte.

This recipe collects the **irrigation** usage (`code_usage=IRR`) only: one
sample per abstraction year 2008-2024. Each sample is the complete national
cross-section of retained irrigation volumes for that year, in integer m3,
ordered by structure code and stored as little-endian `uint32`.

## Source and licence

- API: `https://hubeau.eaufrance.fr/api/v1/prelevements/chroniques` (v1, api_version 1.1.0),
  documented at <https://hubeau.eaufrance.fr/page/api-prelevements-eau>.
- Licence: <https://hubeau.eaufrance.fr/page/conditions-generales>:
  "La réutilisation des Jeux de données est régie par la licence ouverte
  Etalab ... librement et gratuitement utilisables et réutilisables, y compris
  dans un but commercial." Attribution to the data author is required.
  `download.sh` re-fetches the page and fails without that text.

## Download (`download.sh`)

curl only. For each year the endpoint is paged with `size=5000` and a `fields=`
projection (code, year, volume, usage, mode, instruction/volume status,
qualification, producer). The projection leaves out structure names, which can
name farms or operators, as well as communes and coordinates. Hub'Eau answers
`206 Partial Content` for pages, so curl's `-f` is not a completeness check.
Instead `scripts/check_pages.py` asserts that:

- every page parses, carries the same `count`, and has exactly 5,000 rows,
  except the last page, which holds the remainder;
- every row belongs to the requested year, has `code_usage=IRR`, and has a
  well-formed `OPR` + 10-digit code;
- per year, the collected rows equal `count` and no exact row repeats across
  pages (which would reveal unstable offset paging);
- `count` equals the count pinned on the retrieval date 2026-12-22/23. The
  register is revised, so a drifted count is fatal unless `ALLOW_COUNT_DRIFT=1`.

Re-fetching the same page twice during probing gave byte-identical output.
Paging works past 20k rows, and a year needs at most 11 pages. Valid cached
pages are reused. `retrieval_manifest.json` records every page's bytes,
SHA-256 and fetch time, and the build refuses pages that differ from it.
Expected volume: 834,379 rows, about 200 MB of JSON.

Pinned IRR counts: 2008 46,877; 2009 47,057; 2010 44,700; 2011 44,402;
2012 54,728; 2013 53,422; 2014 46,701; 2015 50,307; 2016 49,601; 2017 48,691;
2018 48,231; 2019 49,033; 2020 48,033; 2021 48,509; 2022 52,273; 2023 51,158;
2024 50,656. Years 2005-2007 and 2025-2026 return 0. 2024 is complete for the
six metropolitan agencies: their counts are within the 2021-2023 range. Only
the Martinique and Guadeloupe offices (about 56 rows) have not reported yet.

## Homogeneity policy (`scripts/bnpe_build.py`)

Kept rows:

- `code_statut_instruction = REA` (realised abstraction, not authorised or
  requested volumes);
- non-null volume;
- `code_mode_obtention_volume` in {`MED` direct measurement, `MES` measured volume}.

Dropped and counted per year in `filtered/<id>/ingest_stats.json`: `EST`
(estimated), `FOR` (flat-rate), `EVA` (evaluated) and `MEI` (indirect
measurement; in 2020 it held several of the largest values, 16-32M m3, all
from the Rhône-Méditerranée-Corse agency AERMC), plus
rows flagged incorrect (`code_statut_volume=3` or `code_qualification_volume=2`).
In the 2020 probe this kept 45,204 of 48,033 rows (FOR 1,862, EST 849, MEI 118).

No other usage is ever added. Drinking water, industry, and especially
energy/cooling (billions of m3) are different regimes.

Each retained volume must be an exact integer in [0, 2^32-1]. The API serves
it as `69360.0`, and a fraction is fatal, never rounded. Zeros (declared
no-withdrawal years, about 3% in 2020) are genuine and kept.

Two rules were added after the full download (realised build, 2026-12-22):

- **Negative volume**: exactly one retained-candidate row in all 834,379 rows is
  negative (2008, AELB, `OPR0000068692`, -79,300 m3, a charge-regularisation
  artefact; a withdrawal cannot be negative). It is dropped and counted as
  `drop_negative_volume`, never clamped or sign-flipped. More than 10 per year
  is fatal.
- **Identical status variants**: exactly one structure-year (2011, AESN,
  `OPR0000038850`) appears twice with the same mode (MED) and the same volume
  (73,672 m3), differing only in validation-status codes (status 0 /
  qualification 4 vs status 1 / qualification 1). It is one record listed
  twice, so a single copy is kept and the other is counted as
  `drop_identical_status_variant`. Nothing is summed. More than 10 per year is
  fatal.

Order key within a year: `(code_ouvrage, code_mode_obtention_volume, volume)`.
After that collapse the triples are unique, so the order is total. A structure
with several distinct rows in one year is not summed or merged. In the
realised build no retained structure-year has two distinct rows: all raw
multi-row structures pair a measured row with a FOR/EST row, which the mode
filter drops.

## Producer coverage across years

Each sample holds every retained irrigation structure that the register
publishes for that year, but the set of reporting agencies changes:

| Years | Producers (raw rows) |
|---|---|
| 2008-2011 | AEAG, AELB, AESN, AEAP only (Adour-Garonne, Loire-Bretagne, Seine-Normandie, Artois-Picardie) |
| 2012-2023 | adds AERMC (Rhône-Méditerranée-Corse), AERM (Rhin-Meuse) and the overseas offices OEREU, OEMAR, OEGUA |
| 2024 | all of the above except OEMAR and OEGUA (about 56 rows not yet reported) |

The quantity and the regime are unchanged (annual measured irrigation
withdrawal per structure), and the early years are not thin (41-43k values).
The largest values do come from AERMC and Réunion, though. The yearly maximum
is 3.7-5.2M m3 in 2008-2011 and 22-41M m3 from 2012 on. Consumers that need a
constant agency set should use 2012-2023.

## Realised output (build 2026-12-22)

| Year | API rows | Kept | EST | FOR | MEI | other drops | Zeros | Max |
|---|---|---|---|---|---|---|---|---|
| 2008 | 46,877 | 42,228 | 1,167 | 3,481 | 0 | 1 negative | 3,171 | 3,684,399 |
| 2009 | 47,057 | 42,856 | 1,172 | 3,029 | 0 | 0 | 2,587 | 5,191,868 |
| 2010 | 44,700 | 41,043 | 1,013 | 2,644 | 0 | 0 | 2,352 | 5,121,226 |
| 2011 | 44,402 | 41,270 | 985 | 2,146 | 0 | 1 identical | 1,998 | 4,704,011 |
| 2012 | 54,728 | 49,011 | 1,051 | 4,350 | 316 | 0 | 4,895 | 36,743,143 |
| 2013 | 53,422 | 48,176 | 977 | 3,962 | 307 | 0 | 4,333 | 30,907,515 |
| 2014 | 46,701 | 43,620 | 787 | 2,174 | 120 | 0 | 3,077 | 32,548,259 |
| 2015 | 50,307 | 46,723 | 937 | 2,457 | 190 | 0 | 2,886 | 26,129,507 |
| 2016 | 49,601 | 46,167 | 914 | 2,318 | 202 | 0 | 3,946 | 23,883,223 |
| 2017 | 48,691 | 45,492 | 843 | 2,190 | 166 | 0 | 2,787 | 28,759,783 |
| 2018 | 48,231 | 44,652 | 845 | 2,561 | 173 | 0 | 1,816 | 22,019,711 |
| 2019 | 49,033 | 45,553 | 835 | 2,476 | 169 | 0 | 1,524 | 30,942,467 |
| 2020 | 48,033 | 45,204 | 849 | 1,862 | 118 | 0 | 1,427 | 23,100,002 |
| 2021 | 48,509 | 44,874 | 783 | 2,744 | 108 | 0 | 2,169 | 31,878,867 |
| 2022 | 52,273 | 48,305 | 833 | 2,989 | 146 | 0 | 1,659 | 40,987,952 |
| 2023 | 51,158 | 47,626 | 767 | 2,643 | 122 | 0 | 2,209 | 33,094,168 |
| 2024 | 50,656 | 47,099 | 763 | 2,660 | 134 | 0 | 2,760 | 25,564,190 |

Total: 17 samples, 769,899 values, 3,079,596 primary bytes, plus the same for
the auxiliary series. The most common value (always 0) fills 3.2-10.0% of a
sample, and zeros are 3.2-10.0% per year. No fractional volume occurs anywhere,
in kept or dropped rows, and no volume reaches 2^32. No row was flagged
incorrect, null, or non-REA. Per year there are 16k-31k distinct values,
7-19% of values exceed 65,535, and 41-72% are multiples of 10 m3.

## Output

- Primary `bnpe_irrigation_annual_volume_m3_u32`:
  `samples/<id>/bnpe_irrigation_annual_volume_m3_u32/annee_<YYYY>.u32`, 17 samples,
  about 45-52k values each.
- Auxiliary `bnpe_irrigation_ouvrage_code_number_u32`: the aligned numeric part of
  `code_ouvrage`, for alignment and provenance only. The year is in the file
  name and in the index field `year`.

2020 probe character: median 25,836 m3, p99 455k, max 23.1M (one overseas
measured value). 19% of values exceed 65,535, 46% are multiples of 10 m3
(meter lattice), 5.7% are multiples of 1,000, and the most common non-zero
value is 10,000. 22.6% are below 10,000 m3. That low tail is censored, because
volumes under 10,000 m3 are not declared for the charge (documented by Hub'Eau).

## Verification (`scripts/bnpe_verify.py`)

The verify script finds the raw pages by glob and re-derives every year with
its own restatement of the retention policy. It then compares primary and
auxiliary files byte for byte and checks the index fields, sizes, min/max and
SHA-256, and the manifest `sample_count`/`total_size_bytes`. It fails when:

- one value fills 80% or more of a sample;
- a year has fewer than 1,000 distinct values;
- fewer than 5% of a year's values exceed 65,535;
- the auxiliary codes are not ascending.

```bash
bash staging/hubeau_prelevements_bnpe_irrigation_annual_volume_m3_u32/download.sh
bash staging/hubeau_prelevements_bnpe_irrigation_annual_volume_m3_u32/build.sh
bash staging/hubeau_prelevements_bnpe_irrigation_annual_volume_m3_u32/verify.sh
```

## Known caveats

- The register is revised. Outputs reflect the retrieval date recorded in
  `retrieval_manifest.json`.
- Consecutive years share most structures in the same order, but the values
  swing with weather (for example the 2019 and 2022 droughts).
- Hub'Eau also serves the separate hydrometry API (Schapi discharge), which is
  a different dataset and producer.
