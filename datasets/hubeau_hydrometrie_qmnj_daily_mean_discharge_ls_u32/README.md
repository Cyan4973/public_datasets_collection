# Hub'Eau Hydrométrie: validated daily mean discharge (QmnJ), integer L/s, UInt32

This recipe collects daily mean river discharge from the French national
hydrometric network. The quantity is `QmnJ`, the "débit moyen journalier". The
French state hydrometry services (Schapi, DREAL/DEAL) compute it from
continuous stage records through each station's rating curves and store it in
PHyC/HydroPortail. BRGM's Hub'Eau Hydrométrie API v2 publishes it in exact
integer litres per second. The API documentation says "l/s pour les débits".

Each sample is one gauging station: all of its validated daily values
(`code_statut` 16, "Donnée validée"), from the start of its published record
through 2026-12-01, in date order. The values are stored unchanged as
little-endian `uint32`.

## Source and licence

- API: `https://hubeau.eaufrance.fr/api/v2/hydrometrie/`. Access is
  anonymous: no key, no captcha.
- Data endpoint: `obs_elab.csv?code_entite=<up to 100 station codes>&grandeur_hydro_elab=QmnJ&date_fin_obs_elab=2026-12-01&fields=code_station,date_obs_elab,resultat_obs_elab,code_statut,code_qualification&size=20000`.
  Pagination uses a cursor: the server returns the next page URL in
  `Link: <...>; rel="next"`. Cursor pagination has no depth limit, and the
  maximum page size is 20,000 rows.
- Station list: `referentiel/stations?size=10000`. `discover.sh` fetched it
  on 2026-12-23 UTC: 6,578 stations, of which 4,249 are in service and 2,329
  closed. The list is pinned in `stations.tsv`.
- Licence: Licence Ouverte / Open Licence (Etalab). The Hub'Eau conditions
  générales (<https://hubeau.eaufrance.fr/page/conditions-generales>) say:
  "La réutilisation des Jeux de données est régie par la licence ouverte
  Etalab, https://www.etalab.gouv.fr/licence-ouverte-open-licence . Les Jeux de
  données sont donc librement et gratuitement utilisables et réutilisables, y
  compris dans un but commercial. L'utilisateur de ces données doit néanmoins
  veiller à citer l'auteur des Jeux de données." `download.sh` fetches that
  page and fails if these sentences are missing. Reuse requires attribution;
  see the manifest citation.

## Why station-code queries, not site or wildcard queries

`obs_elab` serves two kinds of series. Station series are keyed by a 10-character
`code_station`. Site series are keyed by an 8-character `code_site` and have
`code_station` empty. A site series is a copy of one reference station's series.
For example, site V7200010 equals station V720001002 day for day from 1995 to
2000, and differs from the other station there, V720001001. A site query or a
wildcard pattern (`K*`) returns both kinds, which would duplicate about half of
the 89 million national QmnJ rows. Querying explicit station codes (100 per
request) returns station series only. Each station is a separate gauging
section with its own rating curve, so the natural record here is the station.

## Download (`download.sh`)

- License page, then the live referential. Drift between the live referential
  and `stations.tsv` is logged, not fatal.
- 66 batches of 100 codes in `stations.tsv` order. For each batch the script
  follows the cursor chain page by page, with a 1 s pause between pages, and
  stores the raw gzip body (`Accept-Encoding: gzip`) as
  `batches/bNNN/pNNNN.csv.gz`, plus the response headers.
- Each page is validated by `scripts/hubeau.py page`. The checks are:
  - the HTTP status is 200 or 206;
  - the CSV header is exact;
  - every row matches `"code";"YYYY-MM-DD";"result";"statut";"qualif"`;
  - every code belongs to the batch;
  - no date is after 2026-12-01;
  - every result is empty or decimal text, and a non-empty result has a
    status;
  - `(code_station, date)` keys increase strictly across the pages of a batch;
  - the next link keeps the pinned query.

  A page that fails is fetched again, up to 6 times with back-off. A batch
  that fails is restarted, up to 3 times.
- A batch is complete when it has a `DONE` file. That file records each page's
  sha256, its row count and the per-station row counts. Re-runs skip complete
  batches, so the script resumes.
- `download_inventory.jsonl` aggregates the batches.
- Probe-based estimate: about 44 million station rows, about 2,200 pages and
  about 230 MB of gzip, in 1-2 h. A 60-station random probe returned 398,101
  rows in 20 pages of about 100 KB each, at 1.5 s per page.

## Build (`build.sh`)

The build applies row rules, then station rules. `verify.sh` re-applies the
same rules.

Row rules:
- An empty `resultat_obs_elab` is a missing day: the row is dropped.
- A `code_statut` other than 16 is dropped: 4 brute, 8 corrigée, 12
  pré-validée. Non-validated values are still subject to revision.
- Validated rows of every qualification are kept: 20 Bonne, 16 Non qualifiée,
  12 Douteuse. The mix per station is recorded in `samples.jsonl`.
- Gaps are never filled.

Station rules. The whole station is rejected, never rounded, clipped or
rescaled, if:
- `type_station` is `FICTIVE` (12 virtual stations);
- any validated value is non-integral, negative or at least 2^32. The probe
  found a negative validated value (-2,331 L/s at D019801201, probably a
  tidal reach);
- fewer than 3,650 validated values remain (10 years of days);
- the record maximum is below 65,536 L/s. Such a sample would never leave the
  uint16 range. This follows the width-honesty rule of
  `usbr_rise_daily_reservoir_storage_af_u32`;
- fewer than 100 distinct values remain (constant or degenerate series).

Copy rule. Some stations republish another station's history, typically a
replacement station that inherited the record of the station it replaced. The
build therefore takes the stations that pass the rules above in order of
decreasing value count, with ties broken by `stations.tsv` order. It drops a
station when at least half of its values are identical non-zero values on the
same dates as a station already retained. The counts are exact, for all pairs.
The realized build dropped 11 stations:
- 6 complete copies: K077322101, H507101003, Q250332002, K338201002,
  V144002003, and K001872302 (24,105 of 24,107 days identical to K001872303);
- 5 partial copies with 67-96% identical days: L320061001, X103402304,
  H123101101, O384000201 and H300000201.

Every pair of kept stations with at least 5% identical days is listed in
`filtered/duplicates.tsv`. The largest remaining overlap is 48%, and the
remaining pairs together share about 0.1% of all values.

Closed stations (`en_service=false`) are included under the same rules. Their
count is reported in `filtered/build_summary.json`.

Outputs:
- `samples/<id>/qmnj_daily_mean_discharge_ls_u32/<code_station>.bin`.
- `index/<id>/samples.jsonl`. Besides the required fields, it records the
  station metadata, first and last date, span, missing days, gap runs,
  min/max, distinct count, dropped-row counts, qualification counts and the
  sample sha256.
- `filtered/<id>/station_decisions.tsv`, with every pinned station's outcome
  and reason.
- `filtered/<id>/gaps.tsv`, with every gap run of every kept station (start,
  length). This is auxiliary metadata only. It is not a series and does not
  count toward the floors.
- `filtered/<id>/duplicates.tsv`, with identical-value counts for station
  pairs (auxiliary).
- `filtered/<id>/build_summary.json`.

## Verify (`verify.sh`)

`verify.sh` re-parses every stored page with a regex line parser, without the
`csv` module. It derives integers with exact digit arithmetic, without
`Decimal`, and re-applies the row and station rules. It then checks:
- the page sha256s against `DONE`;
- each sample is byte-identical to the re-derivation;
- every index field, including dates, gaps and counts;
- the decision of every station, and that no rejected station is in the index;
- the copy rule, using a separate exact per-day pair counter. Tampering with
  one `copy_of` entry made verification fail;
- the per-station gap-run counts in `gaps.tsv`;
- that the sample directory holds no stray files;
- the floors;
- the manifest `sample_count` and `total_size_bytes`.

The parsers were self-tested on the probe pages plus synthetic stations. The
synthetic cases covered a fractional value, a negative value, a maximum below
65,536, exponent-formatted values (`0.98400E5`), a FICTIVE station, a short
record and a constant record. Tampering with one sample byte, or with the
manifest count, made verification fail.

## Realized scope (build of 2026-12-22)

The download took 2,394 pages: 264 MB of gzip and 47,243,741 station rows.
Station decisions:

| decision | stations |
|---|---|
| kept | 1,293 (373 of them closed stations) |
| no QmnJ rows (level-only stations) | 1,584 |
| fewer than 3,650 validated values | 2,061 |
| maximum below 65,536 L/s | 1,590 |
| negative validated value | 35 |
| FICTIVE | 4 |
| copy of a longer station | 11 |
| fractional or >= 2^32 | 0 |

Output:
- 17,725,292 values, 70,901,168 bytes.
- Values per station: median 12,088, minimum 3,651, maximum 46,021.
- Earliest date 1900-01-01. Largest value 10,981,621 L/s.
- 2,293,416 missing or non-validated days lie inside the kept spans and are
  not filled.
- Qualification mix of the kept values: 20 Bonne 16,002,845; 12 Douteuse
  1,230,969; 16 Non qualifiée 491,478.

Strict v2 (`zlsim.py gate` on the final output): verdict OK. There were no
sibling clones and no fill or interleave warnings. The nearest neighbour is
`wikimedia_pageviews_daily_u32`, at fdist 0.247 and d_bf 0.19, and is not
flagged as a clone. The next is `boem_ogora_completion_monthly_oil_volume_u32`,
at fdist 0.34. The top OpenZL operation is `sparse_num`, with best ratio 2.96.
An earlier run on the pre-dedup set of 1,304 stations reported fdist 0.29,
`divide_by_gcd` and ratio 6.69, so these numbers depend on the run.

## Scope estimated at authoring time

A random probe took 60 of the 6,578 stations. Of those, 10 passed all the
rules. 12 others had at least 3,650 validated days but never reached 65,536 L/s.
The remaining stations had too few validated days, no QmnJ data (level-only
stations) or negative values. Extrapolated, that gives roughly 1,000-1,200
samples, around 13 million values and around 50 MB. The realized numbers are
written to the manifest after the build.

A Strict v2 gate ran early on the 10 probe samples
(`zlsim.py gate` on a throwaway copy of the recipe). Verdict OK. The nearest
family was `wikimedia_pageviews_daily_u32` at fdist 0.39, which is not a
clone: d_bf 0.53. The top OpenZL operation was `divide_by_gcd`, which reflects
the coarse lattices of old records. No match against
`usbr_rise_daily_reservoir_storage_af_u32` or the energy u32/i32 families
appeared among the nearest neighbours.

## Caveats

- The API is live. Hub'Eau revalidates history continuously, and `date_prod`
  changes when it does. A later re-download can therefore differ slightly from
  the pinned build. The raw page hashes guard local integrity only. The
  realized per-station output sha256 values are in `samples.jsonl`.
- Lattice drift across eras: early records are coarse. K447001001 in 1900
  reads 155,000, 160,000 and 195,000, so the step is 5,000 L/s, and
  mid-century records often keep 3 significant digits. Modern records are exact
  to 1 L/s. It is one unit and one process, and records are kept whole.
- Several stations at one site measure the same river at nearby sections.
  Their hydrographs are correlated but not identical, and each is a separate
  natural record.
- Zeros are genuine: intermittent streams run dry. A station is excluded only
  if it is degenerate overall (fewer than 100 distinct values) or never
  reaches 65,536 L/s.
- Novelty: the nearest local families are USGS NWIS daily streamflow (float64
  cfs bundles), USGS annual peak streamflow (float32, one value per year) and
  NWM v3 retrospective streamflow (int32, simulated). This recipe is a new
  source: the first French or European observed discharge source, published
  in native integer L/s. It is not a new modality, since daily streamflow
  exists at 64-bit.
