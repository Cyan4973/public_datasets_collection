# DWD CDC hourly total cloud cover (oktas) uint8 development

## Outcome

Accepted `dwd_cdc_hourly_total_cloud_cover_okta_u8` from the quality-controlled
annual `historical/` version of DWD's Climate Data Center hourly cloudiness
product.

The primary series holds human-observer estimates of total cloud cover in
eighths (oktas 0..8): one uint8 sample per station, in native time order.

Comparable material elsewhere in the corpus:
- `noaa_isd_lite` has `isd_sky`, an ISD-Lite sky-cover code at int16 with
  -9999 sentinels (46 stations, 2021–2023), inside a mixed bundle.
- `open_meteo_hourly_cloud_cover` is model cloud cover in percent as f32.
- Downstream u8 has `bike_weathersit`, a 4-level weather situation.
- The other DWD recipes are `dwd_cdc_hourly_sunshine_duration_u8` (the
  hourly/sun product, a different quantity) and `dwd_radolan_rw_precip_i16`
  (radar grids).

Novelty kind: `new_content_same_modality`. Station cloud cover exists locally
only at 16 bits, from NOAA. This is the first okta lattice at 8 bits, from a new
archive. Strict v2 verdict: OK.

## Source and rights

- **Source:** `https://opendata.dwd.de/climate_environment/CDC/observations_germany/climate/hourly/cloudiness/historical/`.
  The zips are dated 10-Jun-2026 and the data run to 2025-12-31.
- **Selection:** all 594 `stundenwerte_N_<id>_<from>_<to>_hist.zip`, 233,803,424
  bytes. They are pinned by name and exact size in `scripts/pinned_files.tsv`,
  and listing drift is refused unless explicitly allowed.
- **Checksums:** DWD publishes none. `download.sh` checks zip CRCs, members,
  the product header and the station id, and records a sha256 per zip in
  `download_inventory.tsv`.
- **License:** CC BY 4.0.
  - `Terms_of_use.txt` (sha256 `85a0a576…`, at the CDC root) states "The
    Creative Commons BY 4.0 - Licence "CC BY 4.0" apply".
  - The product description PDF v24.03 (sha256 `2c1c207e…`) repeats this under
    COPYRIGHT.
  - The PDF defines `V_N` (total cloud cover, 1/8) and `V_N_I` ("P = by human
    person, I = by instrument").
- **Access and safety:** anonymous HTTPS; fixed-station weather observations
  with no personal data.

## Shape and conversion

- **Natural record:** one station's `produkt_n_stunde_*.txt` record,
  restricted to the rows observed by a person. One sample per station, in
  native time order, with no gap filling.
- **Kept:** `V_N_I == 'P'` and `V_N` in 0..8, written unchanged as uint8.
- **Dropped and counted:**
  - instrument rows (`I`, ceilometer algorithm, a different generation process)
  - rows whose `V_N_I` is -999
  - observer rows with `V_N = -1` (sky not discernible)
  - observer rows with `V_N = 9` (sky obscured; 9 rows, all at station 06312 in
    2011)
- **Same data source throughout:** every period in every zip is documented as
  "Daten aus SYNOP-Meldungen" (FM 11/FM 12).
- **Cadence follows each station's reporting schedule:**
  - 204 stations reporting mainly hourly hold 92.6% of the values.
  - 292 SYNOP stations reporting at 06/12/18 UTC in 2004–2011 hold 4.5%.
  - 31 three-hourly stations hold 2.5%.
- **Interleaved stations:** in 102 stations the P and I rows interleave (an
  observer during the day, the instrument at night). Only the human rows are
  kept.
- **Not emitted:** calendar helpers, `QN_8` and the I series.

## Accepted output

- Stations processed: 594. Kept: 538.
- Stations excluded: 56, all for having fewer than 1,000 observer values
  (7,222 values in total, mostly instrument-only stations).
- Source rows: 69,357,727. Dropped:
  - 20,864,499 instrument rows
  - 2,337,487 observer rows with -1
  - 198,748 rows with a missing flag
  - 9 rows with code 9
- Primary values and bytes: 45,949,762.
- Values per sample: minimum 1,034, median 8,205, 75th percentile 151,830,
  maximum 620,153. 161 samples hold at least 100k values.
- Histogram of oktas 0..8: 4,366,959; 3,627,878; 2,571,125; 2,647,468;
  2,148,775; 2,770,592; 4,056,589; 10,378,830; 13,381,546. The largest
  single-value share overall is 0.291, and the largest in any one station is
  0.620.
- Aggregate decoded SHA-256 over the samples in index order:
  `9fedc8392b661395527b88fe00b713f7b32781e3c5a6273e2921f268dae27d60`.
- Strict v2: verdict OK.
  - best_bf 3.07, top op `zl.sparse_num`, gap_pct -5.15.
  - Nearest family: `hf_simulamet_jammertest25_gsv_cn0_u8` (fdist 0.355,
    d_bf 0.23, c_top3 0.38).

## Judge checks

- **Gate:** `gate.py` passes with no warnings.
- **Verify:** I re-ran `verify.sh` and it passed. It is an independent
  csv-module re-derivation that matches the bytes, sha256, index min/max and
  manifest totals.
- **Local only:** I read `build.sh`, `cloud.py` and `verify_cloud.py`. They use
  only local files (`plan.tsv` and the zips) and have no network calls. The
  scripts contain no credentials.
- **Bytes:** I read 6 random samples with `struct`.
  - Every value is 0..8; distributions are U-shaped with station-specific
    climatology (the mountain station Großer Arber peaks at 7).
  - H0 is 2.7–3.1 bits, zlib ratio 2.6–3.6, and the longest runs are 30–126
    values.
  - No duplicate sample hashes. None of 45,848 probe windows of 128 values
    (each with at least 5 distinct values) is shared across stations.
- **Row accounting:** checked against `ingest_stats.json`; it closes exactly.
- **Cadence:** I parsed the timestamps of every kept row in all 538 stations
  and measured the gap classes and lag-1 persistence per class.
- **Process metadata:** I tallied `Metadaten_Parameter` (SYNOP only) and
  `Metadaten_Geraete` (cloud-base ceilometers only) across all zips.
- **Rights:** I read `Terms_of_use.txt` and extracted the PDF text to confirm
  the CC BY 4.0 COPYRIGHT section and the definition of the P/I flag.
- **Novelty:** I ran `novelty.py` by URL and terms, by breadth keys, and with
  `--vocabulary`, and grepped the accepted manifests for cloud and sky cover.
  The card's `new_quantity` overclaims and is relabelled
  `new_content_same_modality`.
- **Notes, none blocking:**
  - `natural_record_kind` says "observer_era", but the selection is by
    observer row, which the README describes accurately.
  - The station list is not byte-pinned; it supplies labels only.
