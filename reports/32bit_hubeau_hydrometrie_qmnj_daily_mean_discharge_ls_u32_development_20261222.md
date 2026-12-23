# Hub'Eau Hydrométrie QmnJ daily mean discharge uint32 development

## Outcome

Accepted `hubeau_hydrometrie_qmnj_daily_mean_discharge_ls_u32`. Each sample is the complete validated daily mean discharge record (QmnJ, "débit moyen journalier") of one French national-network gauging station, as published by BRGM's Hub'Eau Hydrométrie API v2. Values are native integer litres per second, stored unchanged as little-endian uint32 in date order.

This is a new source rather than a new modality. Observed daily station discharge already exists locally at 64-bit (USGS NWIS float64 cfs). At 32-bit the corpus has only USGS annual peaks (f32, one value per year) and simulated model streamflow (NWM int32 per-reach vectors, MRMS grids). This is the first French or European observed discharge source, and the first daily station discharge recipe in native integer units.

## Source and rights

- API: `https://hubeau.eaufrance.fr/api/v2/hydrometrie/obs_elab.csv`, with `grandeur_hydro_elab=QmnJ`, `date_fin_obs_elab=2026-12-01` (pinned) and projected fields `code_station,date_obs_elab,resultat_obs_elab,code_statut,code_qualification`. Pagination follows the cursor at 20,000 rows per page.
- Station list: 6,578 codes from `referentiel/stations` (2026-12-23 UTC), pinned in `stations.tsv`. The live referential matched the pin exactly at download time.
- Download: 66 cursor chains of 100 explicit station codes, 2,394 pages, 264,040,548 bytes of gzip, 47,243,741 station rows; 4,994 stations returned rows. Explicit station codes avoid the site-level series, which copy a reference station.
- Licence: Licence Ouverte / Open Licence Etalab 2.0. Section 5.1.3 of the Hub'Eau conditions générales, "Jeux de données diffusés par les API offertes par la Plateforme", says: "La réutilisation des Jeux de données est régie par la licence ouverte Etalab … librement et gratuitement utilisables et réutilisables, y compris dans un but commercial. L'utilisateur de ces données doit néanmoins veiller à citer l'auteur." `download.sh` validates that sentence; attribution is in the manifest citation.
- Access is anonymous: no key or captcha, and no personal data.

## Shape and conversion

- Row rules:
  - empty results (missing days) are dropped;
  - `code_statut` other than 16 (validated) is dropped;
  - gaps are never filled; gap runs are recorded in `filtered/gaps.tsv` and index fields as auxiliary metadata only.
- Value conversion: decimal text becomes an exact integer in L/s, then uint32 LE.
- Station rules, each rejecting the station whole:
  - FICTIVE stations;
  - any fractional, negative or ≥2^32 validated value;
  - fewer than 3,650 validated values;
  - a record maximum below 65,536 L/s (width honesty);
  - fewer than 100 distinct values.
- Copy rule: going from the longest station down, a station is dropped when at least 50% of its values are identical, non-zero, same-date values of a longer kept station. It dropped 11 stations: 6 complete copies and 5 with 67–96% identical days.
- Single series: one quantity and one unit. No other elaborated quantities (QmM, QIXnJ, HIXnJ) are mixed in.
- Known caveat, coarser precision in older records: legacy values are often rounded to 3 significant digits, or to multiples of 10–5,000 L/s, while data from 2000 on is exact to 1 L/s. The unit and generation process are the same throughout, records are kept whole, and the drift is documented in the manifest and README.

## Accepted output

| decision | stations |
|---|---|
| kept | 1,293 (373 closed) |
| no QmnJ rows | 1,584 |
| fewer than 3,650 validated values | 2,061 |
| maximum below 65,536 L/s | 1,590 |
| negative validated value | 35 |
| FICTIVE | 4 |
| copy of a longer station | 11 |

- Primary samples: 1,293
- Primary values: 17,725,292
- Primary bytes: 70,901,168
- Values per sample: minimum 3,651, median 12,088, maximum 46,021
- Earliest date: 1900-01-01. Largest value: 10,981,621 L/s (V720001002, Rhône at Beaucaire)
- Missing or non-validated days inside kept spans (not filled): 2,293,416
- Qualification mix: 20 Bonne 16,002,845; 12 Douteuse 1,230,969; 16 Non qualifiée 491,478
- Strict v2: OK
  - nearest family: `wikimedia_pageviews_daily_u32`, fdist 0.247, d_bf 0.186, c_top3 0.201;
  - best_bf 2.96 (top operation `zl.sparse_num`), production gap -3.9%;
  - no redundant series, sibling clones, fill or interleave warnings.

## Judge checks

- **Gate:** `gate.py` passed with no warnings and the same totals.
- **Verify:** I ran `verify.sh` myself: exit 0 in 1 min 48 s. It uses a regex parser, exact digit arithmetic and a separate per-day pair counter, and checks every sample byte for byte.
- **Spot checks:** I decoded V720001002, K447001001 and O600001001 from the raw gzip pages with a small parser of my own. They match the sample bytes exactly (e.g. "1666249.0" becomes 1,666,249).
- **Bit lengths** (41 spaced files, struct): 0 to 24 bits, mode around 13, about 20% of values above 16 bits. Every station's maximum is at least 65,572. Zeros 0.6%, mode share 1.03%, adjacent-equal values 6.7%. The longest constant runs are dry-season zeros.
- **Gaps:** rebuilding each date from first_date plus gaps.tsv lands exactly on last_date for all 1,293 stations.
- **Precision by decade** (values ≥10,000 L/s, share with 3 or fewer significant digits): 69–93% in 1900–1960s, 75% in 1970s, 53% in 1980s, 17% in 1990s, 1–3% from 2000 on. 106 stations (8.2%) are entirely on a coarser grid (whole-file GCD 2/5/10/50/100/500/1000).
- **Per-file OpenZL bruteforce** (strict_v2 `_eval_one_sample`, 32 files):
  - the 12 driver picks: 1.89–3.32;
  - GCD above 1: 3.17–6.29;
  - ended before 1985: 2.21–5.79;
  - started 1995 or later: 1.73–5.46.

  The groups overlap. The builder's 6.69 vs 2.96 instability is an artefact of strict_v2 taking a per-operation median over only the picked files where an operation applies.
- **Duplicates:** I reviewed `duplicates.tsv`; the largest remaining exact overlap is 48%. Same-site pairs (97 sites, 202 stations) agree within 2% on at most 70% of shared days, are never byte-identical, and are separate gauging sections.
- **Pagination:** stations with no rows are spread evenly across batch positions (18–27% in every decile), so no cursor chain was cut short. The download log shows 0 invalid payloads or transport failures.
- **Rights:** I read the stored conditions-generales page; section 5.1.3 applies Etalab to API data sets. No credentials in any script.
- **Novelty:**
  - novelty.py's `--url` mode crashes with an "Invalid IPv6 URL" error while parsing URLs (a tool bug), so I grepped datasets/, staging/, attempts/ and pipeline/ for hubeau/eaufrance; the only other hit is an unrelated Hub'Eau BNPE staging draft.
  - `--type streamflow_stage` lists only USGS recipes at 64-bit and 16-bit.
  - The HYDAT f32 screen-out precedent concerned a float narrowing of SQLite doubles and does not apply to native integer L/s.
