# UKCEH COSMOS-UK 30-minute TDT soil water content int16 development

## Outcome

Accepted `ukceh_cosmos_uk_tdt_soil_vwc_30min_i16`. It holds in-situ volumetric soil water content measured every 30 minutes by the buried TDT probes of the UK Centre for Ecology & Hydrology COSMOS-UK network. The values are stored as exact int16 hundredths of a percent.

This is the corpus's first ground-sensor soil-moisture time series. The only other soil-moisture family is `esacci_sm_combined_daily_soil_moisture_f32`, a satellite-retrieved daily global 0.25° float32 grid. That is a different source, generation process, shape and width. The novelty is labelled `new_source`, not `new_modality`, because volumetric soil moisture already exists in the corpus at 32 bits and 16-bit station time series exist as well.

## Source and rights

- **Source:** the COSMOS-UK OGC-EDR API (`https://cosmos-api.ceh.ac.uk/`, collection `30M`), anonymous HTTPS.
  - The site list is the 52-feature `/collections/30M/locations` list captured on 2026-12-16, pinned as `sites_20261216.tsv` (sha256 `becaa63c…b6e0`).
  - CAMBO, installed in 2026, has no complete past year and is excluded, leaving 51 sites. The four decommissioned sites are included.
- **Requests:** one GET per site for `tdt1_vwc..tdt10_vwc` over `2013-01-01T00:00Z/2025-12-31T23:30Z` with `f=CSV`. Each reply is a ZIP holding one CSV.
  - All 51 of 51 sites returned data, 77,141,406 bytes in total.
  - The API is live and re-QC'd, so no upstream checksum exists. The ZIP sha256 and the sha256 of the CSV minus its timestamp line are recorded per site in `download_plan.tsv`, and build and verify both re-check them.
- **License:** Open Government Licence v3.0.
  - The UKCEH catalogue record e29d2d3b-8aaf-4b13-9577-5ca9b8215e73, "COSMOS-UK API (2013 to current day)", states: "Data is freely available under an Open Government License (OGL)."
  - The API's own `/collections/30M` metadata carries a `rel: licence` link to the OGL.

## Shape and conversion

- **Natural record:** one TDT probe at one site over one UTC calendar year of 30-minute readings, in time order with blank slots dropped. Valid and missing counts are recorded in the index.
- **Conversion:** the 2-decimal published strings are converted exactly to integer hundredths with `int(d)*100 + int(f.ljust(2,'0'))`. Any value with more than 2 decimals aborts the build; none occurred.
- **Inclusion rules**, fixed before download, per probe-year:
  - coverage of at least 50 % of the year's slots
  - all values within 0..100 %, with no clamping
  - at least 2 distinct values
  - mode share of at most 80 %
- **Excluded parameters:** the TDT soil temperatures `tdtN_tsoil`, the STP soil temperatures `stp_tsoil*`, the CRNS-derived `cosmos_vwc` and the meteorology are never requested.

## Accepted output

| Item | Value |
|---|---|
| Probe-year decisions | 2,460 (2,262 kept, 197 low coverage, 1 mode share: HLACY tdt10 2018) |
| Primary samples | 2,262 (51 sites, years 2014–2025; no 2013 year reached 50 % coverage) |
| Samples by depth | 10 cm 962, 5 cm 322, 15 cm 326, 25 cm 329, 50 cm 323 |
| Primary values | 37,967,072 |
| Primary bytes | 75,934,144 |
| Sample size, values | min 8,768, median 17,520, max 17,568 |
| Value range | 0 to 9,280 (0–92.80 %; above 80 % only at peat or organic sites) |
| Aggregate SHA-256 of sample bytes in index order | `9db6cca87a38e78ada66f2d1ac9dc416de2424dc54ba18fc965fe47b6e259824` |
| Strict v2 | STRONG: best_bf 3.771, top op `zl.tokenize_numeric_sorted`, gap_pct −22.33, nearest `tr_ood:detector_counts_u16` at fdist 0.349; no redundant, sibling, fill or interleave flags |

### Known caveats

- **Dead probes:** 156,011 exact zeros make up 0.41 % of values.
  - 11 probe-years are failed deep probes, with a 90th percentile below 5 %: EUSTN tdt9/tdt10 2016, 2017 and 2019, and HLACY tdt10 2019–2023.
  - 2 more are mostly dead: EUSTN tdt9/tdt10 2018.
  - The API offers no QC flag parameters, so these are published values in range. They are kept under the pre-registered rules.
- **Scope text:** the manifest `description` and `filtering` text say "2013-2025", which is the request window. The realized years are 2014–2025, as stated in the README's "Realized build" section.
- **Heytesbury depth:** per the API's parameter metadata, Heytesbury (HYBRY) sensor 10 sits at 5 cm, but its CSV labels tdt9/tdt10 "50cm". The per-sample `depth_cm` in the index may therefore be wrong for that site. This is auxiliary metadata only; the primary bytes are unaffected.

## Judge checks

- **Gate:** `python3 tools/autocollect/gate.py staging/ukceh_cosmos_uk_tdt_soil_vwc_30min_i16` passed with no warnings.
- **Verify:** I ran `bash staging/.../verify.sh` and it passed (59 s). It re-parses every ZIP with csv + Decimal, re-derives every decision and every sample byte, and checks the checksums, the index and the manifest counts.
- **build.sh:** confirmed it uses local files only.
- **Bytes**, with stdlib `struct` scripts run from `/tmp/autocollect/<id>/`:
  - Eight random samples show plausible VWC ranges and the non-uniform TDT delta ladder (0, ±5/6/7, ±11/12, ±17/18, ±23).
  - Median per-sample zlib ratio is 2.0×.
  - tdt1 and tdt2 at the same site-year agree on at most 4 % of slots, so they are not duplicates.
  - The zero-run structure and the dead-probe samples were quantified (above).
  - Depth mapping is uniform per probe.
- **Rights:** I read the catalogue record myself and confirmed the OGL `rel=licence` link in the API collection metadata. No credentials appear in any script, and there is no personal data.
- **Novelty:** `novelty.py --terms` and `--type/--instrument/--archive` found no in-situ soil-moisture, COSMOS-UK or CEH-host family. `--url` crashed on an unrelated recipe URL (an IPv6-bracket ValueError, a tool bug), so I grepped manifests, the registry and the ledger for `ceh.ac.uk` instead; the only hit is this candidate.
