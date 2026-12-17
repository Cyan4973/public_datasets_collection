# WebTRIS MIDAS motorway 15-minute mean speed uint8 development

## Outcome

`webtris_midas_motorway_15min_avg_speed_mph_u8` is accepted. Each sample is one English motorway MIDAS dual inductive-loop detector site over calendar year 2024: the National Highways TRIS/WebTRIS 15-minute mean vehicle speed (`Avg mph`, integer mph), stored as native uint8 in time order.

No road-traffic speed family exists before this one, locally, in the registry or downstream, at any width. The nearest existing material is different: Barcelona congestion state codes (`opendata_bcn_trams_traffic_state_u8`), train GPS speed (`digitraffic_rata_train_gps_speed_u8`) and Seattle loop occupancy scan counts (u16, staging). Strict v2 measured the family as OK.

## Source and rights

- Source: National Highways WebTRIS API v1, `GET /api/v1/reports/Daily?sites=<id>&start_date=01012024&end_date=31122024&page=1&page_size=40000`. Access is anonymous HTTPS with no key.
- Site list: pinned `sites.tsv`, 511 sites. `scripts/select_sites.py` derived it from the 2026-12-16 `/api/v1/sites` snapshot (gzip sha256 `67d0e974…c69`) with these rules:
  - Status Active, 'MIDAS site' in the description.
  - Name matching `^M<n>/<4-digit chainage><A|B>$`.
  - Greedy by Id, keeping at least 5.0 km of spacing on the same carriageway and at least 1.0 km on the opposite one.
- Transfer: 527,742,001 bytes of gzip for 504 valid payloads. Seven sites that cover only part of 2024 (row_count 21,024, 15,456 or 5,952) were rejected by `download.sh`.
- Licence: UK Open Government Licence v3.0. Evidence:
  - The data.gov.uk dataset 9562c512 "Highways England - Network Journey Time and Traffic Flow Data", publisher National Highways, shows "Licence: UK Open Government Licence (OGL)". It names the new service "WebTRIS" and describes 15-minute speed and flow data from sources that include inductive road loops.
  - The DfT Find Transport Data entry "WebTRIS Traffic Flow API" lists the licence as Free / Other (Open).
  - The WebTRIS site itself carries no licence text. The recipe states this and carries the OGL attribution.

## Shape and conversion

- **Natural record:** one detector site's calendar-2024 Daily report, one API call per site.
- **Decode:** `gzip.decompress` and `json.loads`. Every payload must match the exact 2024 row template, 35,040 rows:
  - 2024-02-25 is absent for all sites.
  - 2024-03-31 lacks intervals 4..7 (start of BST).
  - 2024-10-27 repeats intervals 4..7 (end of BST).
- **Missing policy:**
  - Blank `Avg mph` rows are dropped.
  - Rows with `Total Volume == '0'` are dropped. WebTRIS writes 0 mph there, but the mean speed of zero vehicles is undefined.
  - Nothing is filled or interpolated.
  - A site-year is kept only if at least 95% of its rows survive, every value is an integer from 0 to 255, and it has at least 10 distinct values.
- **Output:** `int(Avg mph)` is written as one byte, so the width is native.
- **Excluded columns:** Total Volume, the four length bins and the fourteen speed bins.

## Accepted output

- Pinned sites: 511. Kept: 197. Skipped for low coverage: 307, of which 95 had under 5% valid rows and 44 were in the 90–95% band. Skipped with no payload: 7.
- Primary samples: 197 on 27 motorways (107 A and 90 B carriageway).
- Primary values and bytes: 6,792,575.
- Values per sample: minimum 33,291, median 34,617, maximum 34,802.
- Dropped intervals across the kept samples: 91,279 blank and 19,026 zero-volume (at most 863 for one site).
- Value range: 0–147 mph, 124 distinct. The most common value, 65, has a 9.07% share.
- Aggregate SHA-256 of the samples concatenated in path order: `1026609cc7dbceb8ef365126f0c71844d49d241e03c1b4623d6205d62d6934d9`
- Strict v2: OK. best_bf 2.914, top op `zl.range_pack`, gap −1.47%. The nearest family is `ncei_idd_ionosonde_hourly_critical_frequency_u8:fmin_0p1mhz_u8` at fdist 0.159, d_bf 6.2% and c_top3 14.2%, so not a clone. No redundant series, sibling clones, fill warnings or interleave warnings.

## Judge checks

- **Gate:** `gate.py` passes with no warnings.
- **Verify:** I ran `verify.sh` myself (2 min). It re-derives all 197 samples byte for byte through a separate decoder and template, and it reproduces the keep/skip decision for every one of the 511 sites.
- **Local build:** `build.sh` reads only local payloads.
- **Values:** I inspected every sample with stdlib Python.
  - The distribution has a free-flow plateau at 60–69 mph with congestion and incident dips.
  - The longest equal-value runs (up to 49 intervals at 47–50 mph on M1 and M5 sites) have naturally varying Total Volume, e.g. 516–1,080 vehicles per 15 minutes. They are real roadworks or average-speed-camera regimes, not imputed fills.
  - 37 zero values occur with nonzero volume and 105 values exceed 90 mph, all low-volume intervals. They are kept as published.
  - Documentation nit: the README remark that Avg mph 0 appeared only with zero volume holds for the probes but not for the full output. The policy itself is consistent.
- **Near-duplicates:** I aligned kept site pairs on the template.
  - Opposite carriageways about 1 km apart: r 0.13–0.54, mean absolute difference (MAD) 1.8–14.5 mph.
  - Same carriageway 5 km apart: r 0.35–0.79, MAD 0.83–8.1 mph.
  - These are related network neighbours, not clones.
- **Rights:** I fetched the data.gov.uk and DfT catalogue pages myself, and confirmed the WebTRIS site has no licence text. The scripts contain no credentials.
- **Novelty:**
  - `novelty.py --terms` and `--type/--instrument/--archive` found no matches.
  - `novelty.py --url` crashed on a bracketed URL in another recipe, and host-only queries skip URL matching. I therefore grepped `datasets/`, `staging/`, `attempts/` and `pipeline/` for the webtris, nationalhighways and highwaysengland hosts: the only hits were this candidate.
  - Downstream family names at all four widths include no road-traffic speed family.
- **Volume:** the extraction ratio is about 1.3%, because the API has no column projection and each row has 24 columns. The kept signal (197 full-year series, 6.8 MB) is material, so this is tolerated under the criteria.
