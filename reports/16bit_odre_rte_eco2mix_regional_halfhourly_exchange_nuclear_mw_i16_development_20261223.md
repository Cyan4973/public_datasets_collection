# ODRÉ / RTE éCO2mix regional exchanges and nuclear generation int16 development

## Outcome

Accepted `odre_rte_eco2mix_regional_halfhourly_exchange_nuclear_mw_i16`, built from the RTE éCO2mix regional balance that ODRÉ publishes as `eco2mix-regional-cons-def`.

The recipe keeps two separate homogeneous int16 series from the regional half-hourly balance:
- `ech_physiques`: each region's net physical exchange with its neighbours.
- `nucleaire`: aggregate nuclear generation per region.

Measured breadth is Strict v2 **OK**:
- `ech_physiques`: nearest family `ncei_tn188_em300_d_datagram_depth_soundings_u16` at fdist 0.178, d_bf 8.9%.
- `nucleaire`: nearest family `ncei_tn188_em300_d_datagram_depth_soundings_u16:em300_d_range_u16` at fdist 0.360.

There are no redundant series, sibling clones, fill flags or interleave flags. The closest local relative by modality is `elexon_bmrs_fuelinst_interconnector_flow_5min_i16` (GB interconnector flows), and Strict v2 does not find it close.

## Source and rights

- **Source:** ODRÉ Opendatasoft Explore API v2.1, dataset `eco2mix-regional-cons-def`, "Données éCO2mix régionales consolidées et définitives", publisher RTE.
- **Metadata at build:**
  - records_count 2,880,672 (12 regions x 4,991 days x 48 slots)
  - modified 2026-10-07T08:15:32Z
  - data_processed 2026-12-22T23:01:40Z
- **License:** `metas.default.license = "Licence Ouverte v2.0 (Etalab)"`, with `license_url` the Etalab v2.0 PDF.
  - This is the dataset-level license for exactly the exported records.
  - It allows reuse, redistribution and commercial use with attribution.
  - `download.sh` re-checks license, license_url, publisher, records_count and field types on every run.
- **Access:** anonymous CSV exports with server-side projection: `select=date_heure,date,heure,nature,nucleaire,ech_physiques`, filtered by region and the local-year UTC bounds.
  - 156 files, 204,863,177 bytes.
  - A sha256 inventory is written to `logs/<id>/download_sha256.txt`.
  - 157 API calls in total, well inside the portal's 50,000 calls/month quota.

## Shape and conversion

- **Natural record:** one administrative region x one Europe/Paris calendar year of the half-hourly balance, which is UTC `[Y-1-12-31T23:00Z, Y-12-31T23:00Z)`.
  - This local-year boundary is also exactly where the source switches from définitives to consolidées.
  - The partial 2026 consolidated year is not requested.
- **Cells:** ODS type `int`, integer MW, packed once as little-endian `<h` in UTC order. No rescaling and no widening.
- **Spring forward:** the source publishes filler rows for the non-existent local 02:00 and 02:30. Their `date_heure` duplicates the real 03:00/03:30 instants and their values are copied. Both are dropped, 2 per sample.
- **Autumn:** the CEST 02:00–02:59 hour is not published. That leaves one asserted 1-hour gap per year, which is not filled.
- **Nulls:** only the first half-hour of 2013 (one per region) is null. It is dropped and counted. A null share above 0.1% would be fatal.
- **Non-nuclear regions:** nuclear is not emitted for regions 11, 27, 52, 53 and 93. Their `nucleaire` is null (2013-2019) or 0 (2020-2025), and both build and verify assert this.

## Accepted output

| series | regions | samples | values | bytes | range (MW) |
|---|---|---|---|---|---|
| `ech_physiques_mw_i16` | 12 mainland | 156 | 2,734,524 | 5,469,048 | -12,787..13,959 |
| `nucleaire_mw_i16` | 24, 28, 32, 44, 75, 76, 84 | 91 | 1,595,139 | 3,190,278 | -144..13,689 |

- **Total:** 247 samples, 4,329,663 values, 8,659,326 bytes.
- **Sample sizes:** minimum 17,517 values (2013), median 17,518, maximum 17,566 (leap years).
- **Aggregate SHA-256** of all sample payloads in sorted path order: `bb1b33b0aa0546fd165f10a5094b77cda4217cc0b6bf8a7cec1a2a2af7ef2a52`.

## Judge checks

- **Gate:** `gate.py` PASS with no warnings.
- **verify.sh:** I re-ran it myself and got `verify_ok samples=247`. Its implementation is separate from build: it converts local time to UTC under the EU DST rule, must reproduce every published `date_heure`, and requires byte-identical payloads and matching index and manifest totals.
- **Local-only build:** `build.sh`, `verify.sh` and `scripts/eco2mix.py` make no network calls.
- **DST in the raw CSV:** in `84_2023.csv`, the 2023-03-26 02:00 and 02:30 rows duplicate the 01:00Z/01:30Z instants and values of 03:00/03:30. On 2023-10-29, 00:00Z and 00:30Z are absent.
- **Spot check:** my own derivation (dedup duplicated instants by keeping the UTC+2 row) reproduced 84/2023 ech, 76/2019 nuc, 53/2016 ech and 32/2013 nuc exactly.
- **Byte scan:** I decoded all 247 samples.
  - `ech_physiques`: mode share ≤ 0.0018, at least 2,053 distinct values, longest constant run 3. Signs match the region type: importers positive, nuclear exporters negative.
  - `nucleaire`: Occitanie 2023 has 51% zeros, from the full Golfech outage, still below the 0.8 fill threshold. Every other sample has ≤ 5% zeros. Regional maxima are consistent with installed fleets.
  - Repeated values show no :00/:30 parity asymmetry, so the data is not hourly upsampled.
- **License:** I re-fetched the live ODS metadata and confirmed license, license_url and publisher RTE. No credentials or personal data.
- **Novelty:**
  - `novelty.py` found no eco2mix, ech_physiques or nucleaire hits locally, in the registry or downstream. I had to wrap it, because it crashes on a bracketed URL in another recipe.
  - The only URL overlap is the separate ODRÉ PTDF i32 recipe.
  - Labelled `new_source`: a new TSO source in a grid-power modality that already exists (Elexon interconnectors i16, EIA-930 i32).
- **Volume:** modest (8.7 MB), but it is the entire published definitive population. The 247 region-year samples are well above the sample-count guidance.
