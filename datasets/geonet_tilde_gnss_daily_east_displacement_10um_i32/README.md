# geonet_tilde_gnss_daily_east_displacement_10um_i32

Daily east displacement of every long-running GeoNet / Earth Sciences NZ
continuous GNSS (cGNSS) station, stored as little-endian int32 in
10-micrometre units. There is one sample per station: its complete published
daily history inside the fixed window 2000-01-01..2026-12-01, in date order.

## Source

- GeoNet Tilde time-series API v4, domain `gnss`
  (DOI https://doi.org/10.21420/30F4-1A55).
  - Station list: `https://tilde.geonet.org.nz/v4/dataSummary/gnss`. It lists 256
    stations, all with `sensorCode` `nil`, each with `displacement/1d/{east,north,up}`
    record counts.
  - Data: `https://tilde.geonet.org.nz/v4/data/gnss/<STA>/displacement/-/1d/east/2000-01-01/2026-12-01`
    requested with `Accept: text/csv`. The whole series comes back in one CSV:

    ```
    domain,station,name,sensorCode,method,aspect,timestamp,value,valueUnit,error,errorUnit,qualityControl
    gnss,WGTN,displacement,nil,1d,east,2000-01-01T11:59:00Z,0.3152100,m,0.0033900,m,
    ```
- The same series exist as monthly ~300-byte `csv.gz` objects under
  `s3://geonet-open-data/time-series/tilde/v1/domain=gnss/`. That route would
  take about 60,000 requests, so the API is used instead (one request per station).

## License and attribution

CC BY 3.0 NZ (https://creativecommons.org/licenses/by/3.0/nz/).

- GeoNet disclaimer (https://www.geonet.org.nz/disclaimer) and policy
  (https://www.geonet.org.nz/policy) say: "GeoNet content is copyright Earth Sciences New
  Zealand and is licensed under a Creative Commons Attribution 3.0 New Zealand
  License".
- The accepted `geonet_gnss_rinex3_gps_l1ca_snr_decidbhz_u16`,
  `geonet_benchmark_seismic_phase_pick_arrival_time_us_i64` and
  `geonet_dart_bpr_raw_water_pressure_kpa_f64` recipes rely on the same terms.

**We acknowledge the GeoNet programme and its sponsors: Earth Sciences NZ
(formerly GNS Science), MBIE, Natural Hazards Commission Toka Tu Ake (NHC),
LINZ and NEMA.**

## Scope (one regime)

- One network, one processing product (GeoNet daily `1d` solutions) and one
  component (`east`). North and up are not collected, so there are no sibling
  series.
- One unit and lattice (metres on an exact 1e-5 m grid) and one cadence (one
  solution per UTC day, timestamped 11:59Z).
- Steps (earthquakes, antenna changes) and postseismic transients belong to the
  signal. They are not separate regimes.
- Station set: `stations.tsv`, written by `discover.sh` on 2026-12-23.
  - Of the 256 stations in dataSummary, 217 have an east `recordCount` of at least 1000.
    The other 39 are short or new (e.g. RDH1 71, SC22 87, CLSG 109 records).
  - **Landslide sites are excluded** (`excluded_stations.tsv`). Three of the 217 have a GeoNet
    `stationLocality` that names a landslide: FOX1 "Fox Glacier landslide", NLS3 and NLS4
    "Nelson Landslide 3/4". They track slope movement, not crustal deformation. FOX1 moves from
    +24.39 m to -14.14 m east over 2019-2026, metres per year. That is a different physical regime,
    and FOX1 alone would set the family range at 38 m. `select` in `scripts/geonet_gnss.py` applies
    the rule (`stationLocality` contains "landslide"), and `verify.sh` checks that no excluded station
    is pinned or indexed. The three CSVs had already been fetched by the first download; they now sit
    unused under `downloads/`, and later `download.sh` runs do not fetch them.
  - Kept but worth noting: the Utiku borehole stations (UTK1-UTK4, ranges about ±10-14 cm) and the
    Christchurch Port Hills sites (CLS3/CLS5/CLS6/CLSK). Their localities do not say "landslide",
    and their motion is cm-scale, like tectonic stations. Volcano-geodesy stations (VG* Tongariro,
    RGW* Whakaari) are kept as ground deformation of the same kind.
  - The result is 214 pinned stations. `build.sh` keeps a station only when it has at least
    1,000 non-empty values inside the window; all 214 pass (realized 214 samples, 1,340,069 values,
    0 empty values).
- Fixed end date 2026-12-01. The live `latestRecord` was already 2026-12-22,
  so the range is never open-ended.
- CSV row counts are often a little above the dataSummary `recordCount` (2406: 5,327 rows
  against 5,256). The summary count looks stale or computed differently. The pinned counts are
  the realized CSV rows. Dates are strictly increasing on every row, so there are no duplicates.
- Isolated source outliers are kept as published, e.g. QUAR 2013-01-24 = +1.658 m
  (error 2.54 m), CLS6 2015-12-06 = -1.015 m, CLS5 2015-12-06 = +0.745 m. No values are
  interpolated or filtered.

## Vintage pinning

GeoNet may reprocess solutions, so the recipe pins each download and fails
rather than mixing vintages:

- `stations.tsv` pins each station's exact Content-Length, taken from a HEAD
  request in `discover.sh`.
- After the first complete download, the per-station `sha256` and `rows`
  (from `downloads/<id>/vintage.tsv`) are copied into `stations.tsv`.
  This was done on 2026-12-23 from the driver's download: all 214 rows have sha256 and rows
  filled in. An offline re-run of `download.sh` against a copy of the cache validated every pin,
  with 214 cache hits and 0 fetches.
- `download.sh`, `build.sh` and `verify.sh` refuse any CSV whose size, sha256
  or row count differs. That includes cached files.

## Conversion

- Parsed with the `csv` module. Every row must have:
  - the series key `gnss,<STA>,displacement,nil,1d,east`;
  - `valueUnit` equal to `m`;
  - a date inside the window, strictly after the previous row's date.
- Conversion: `v = Decimal(value) * 100000`. The result must be an integer
  inside int32, and it is packed `<i`.
- Rows with an empty value are skipped and listed in `filtered/<id>/empty_values.tsv`.
  Any other malformed row is fatal.
- Not emitted: the `error` (1-sigma) and `qualityControl` columns, and the timestamps.
- Output: `samples/<id>/east_displacement_10um_i32/<STA>.bin`.
- Index rows add `station`, `first_date`, `last_date`, `min`/`max` (from the
  stored int32), `values_outside_int16`, the source URL, the CSV sha256 and the
  sample sha256.

## Width honesty

Realized numbers from `verify.sh`, all 214 samples:

- 23 of 214 samples (10.7%) leave the int16 range. 39,388 of 1,340,069 values (2.94%) are outside
  ±32,767. **Most stations (191 of 214) would fit int16 one by one.**
- The global range is -101,513..165,806 (QUAR's one +1.658 m outlier). Steady out-of-int16 stations:
  CMBL -87,055..69,680, VAVS (Vava'u, Tonga) -95,267..106,379, MQZG -53,685..57,433,
  KAIK -50,235..47,034, HANM -56,827..18,722, DUNT, LYTT, PARW, MTJO, TRAV, CHTI, BLUF, LEXA, FALE.
  These are long, fast-moving or Kaikoura-stepped series.
- int32 is the smallest standard width that holds the 1e-5 m lattice losslessly for the whole
  family. int16 would need a coarser unit (e.g. 0.1 mm), which throws information away.
- `verify.sh` prints each sample's min/max and int16 overflow count, plus the global summary.
  The index also carries `values_outside_int16` for each sample.

## Verification

`verify.sh` (`scripts/verify_gnss.py`) re-parses every CSV independently, using
line splitting and integer digit arithmetic instead of `csv` and `Decimal`. It
then checks:

- the samples are byte-equal to its own result;
- the index fields;
- the set of kept and dropped stations;
- pinned sha256 and row counts, when present;
- manifest totals and the acceptance floors;
- non-degeneracy: at least 100 distinct values and a range of at least 1 mm per sample.

## Files

- `discover.sh`: summary GET plus one HEAD per station, written to `stations.tsv`.
- `excluded_stations.tsv`: the landslide stations left out of the family, with reasons.
- `download.sh`: paced per-station GETs with validation, plus `vintage.tsv`.
- `build.sh` / `scripts/geonet_gnss.py`: self-test and build.
- `verify.sh` / `scripts/verify_gnss.py`: independent verification.
