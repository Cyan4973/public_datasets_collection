# NREL dsgrid TEMPO light-duty EV L1/L2 charging load float64 development

## Outcome

Accepted `nrel_dsgrid_tempo_ldv_l1l2_charging_load_f64` after one repair cycle.

The collection is modelled hourly electricity drawn at Level-1/Level-2 chargers by light-duty plug-in vehicles. It comes from NREL's *TEMPO County-level Light-duty Passenger EV Charging Profiles v2022*, published through the dsgrid toolkit. Each sample is one publisher state partition: every county x household-and-vehicle-type segment of that state, as a contiguous 8,784-hour EST-2012 profile.

What the repair changed:

- The first build kept the Parquet stored order.
- The judge decoded the key columns and found that order is a Spark shuffle: end_use alternates on every row and each segment is scattered across the whole file. That destroyed the temporal structure.
- The repair also fetches the `time_est` column. It now orders each state's values by the table's own key (county, household_and_vehicle_type, time_est).

This is the first EV charging-demand family in the local or downstream corpus. The nearest local relatives are other electricity load profiles: ResStock simulated building end-use loads, and metered household/appliance loads. Strict v2 measures it as OK; the nearest family is at fdist 0.393.

## Source and rights

- Source: AWS Open Data bucket `nrel-pds-dsgrid`, `tempo/tempo-2022/v1.0.0/full_dataset/table.parquet/scenario=reference/tempo_project_model_years=2024/state=XX/`. Spark 3.5.0 / parquet-mr 1.13.1, SNAPPY, one row group per file.
- Pinning: 25 objects pinned by key, size and ETag (`states.tsv`). There are 25 sha256-pinned footers and 125 column-chunk extents (`chunks.tsv`), all fetched with `If-Match: <ETag>`.
- Download: 492,967,795 bytes of column chunks plus 45,138 bytes of footers, about 99% of the 496.9 MB of whole files. Only the `transportation` and `weather_2012` chunks are skipped.
- License: CC BY 4.0, from two sources:
  - The `awslabs/open-data-registry` entry `nrel-pds-dsgrid.yaml` says "License: Creative Commons Attribution 4.0 United States License". It lists "Transportation Energy & Mobility Pathway Options (TEMPO) Model Datasets (https://data.openei.org/submissions/5958)" with ARN `arn:aws:s3:::nrel-pds-dsgrid/tempo/`.
  - The OEDI 5958 page ("dsgrid TEMPO Light-Duty Vehicle Charging Profiles v2022") shows CC BY 4.0 and points to `s3://nrel-pds-dsgrid/tempo/`.
- Citation: Yip et al. 2023, NREL/TP-5400-83916.
- Documentation: the dsgrid `tempo_project` README, pinned at commit 647afc9 (sha256-checked). It documents units (MWh after dsgrid's kWh to MWh conversion) and the time dimension. TEMPO's native time is one representative week per month; dsgrid maps it onto 8,784 EST hours, accounting for day of week, time zone and DST.

## Shape and conversion

- **Natural record:** one dsgrid state partition file (`state_XX.bin`).
- **Decoding:** a pure-stdlib Parquet reader decodes `time_est` (INT96), `end_use`, `household_and_vehicle_type`, `county` (dictionary codes) and `value` (DOUBLE with definition levels). It uses a Thrift compact footer, pure-Python snappy, PLAIN dictionary pages, RLE/bit-packed hybrid levels and indices, and PLAIN fallback pages.
- **Kept rows:** non-null rows with `end_use = electricity_ev_l1l2`. Dropped: DCFC (a different regime, 99.9% zeros) and null pad rows of segments that have no vehicles.
- **Ordering:** segments are ranked by (county label bytes, household_and_vehicle_type label bytes). Value `s*8784 + t` is segment `s` at EST hour `t`, counting from 2012-01-01 00:00 EST.
- **Values:** the publisher's DOUBLE bits, written little-endian, with no rounding, narrowing, de-tiling or de-duplication.
- **Fatal checks:**
  - the `time_est` dictionary differs from the exact 8,784-hour grid;
  - a data segment lacks some hour, or has one twice, for either end use;
  - a pad row falls inside a data segment;
  - time and value nulls differ;
  - the L1/L2 and DCFC segment sets differ;
  - decoded min/max differ from the footer statistics;
  - a value is non-finite, negative, or above 1000 MWh;
  - lag-168 equality falls below 0.5.
- **Width:** DOUBLE is the native stored type. About 85–87% of nonzero values are exactly float32(kWh)/1000 evaluated in double, and only 0.6–0.9% are float32-exact. Narrowing would change about 99% of the values.
- **Weekly repetition:** this is a property of the published table, not a local artefact, and the README discloses it. Lag-168 equality is 0.950–0.965, and each segment has about 22 distinct aligned weeks out of 52.

## Accepted output

- Primary samples: 25 (states DC ND DE WY SD RI WV NH MT ME LA MS NV VT NE AR OK NM ID AL AZ CT SC KS UT; not CONUS)
- Segments: 10,860 (49 in DC to 881 in UT)
- Primary values: 95,394,240 (= 10,860 x 8,784)
- Primary bytes: 763,153,920
- Minimum sample: 430,416 values (DC)
- Median sample: 3,741,984 values (MS)
- Maximum sample: 7,738,704 values (UT)
- Zero fraction: 0.709–0.741 per state
- Distinct values: 17,194–286,940 per state
- Lag-1 equality: 0.628–0.658. Lag-168 equality: 0.950–0.965 (AZ, which has no DST, is highest).
- Max value: 0.35 MWh (WY) to 28.1 MWh (AZ)
- Strict v2: OK.
  - best_bf 42.16 (top op `zl.tokenize_numeric`), production geomean 51.66, gap_pct +24.76.
  - Nearest neighbour: `noaa_stormevents_details_2024_f64` at fdist 0.393, d_bf 2.94, c_top3 0.49.
  - No redundant series, sibling clones, fill warnings or interleave warnings; mode_share 0.751.

## Judge checks

- `gate.py staging/<id>`: PASS with no warnings.
- `verify.sh`, run by me: rc=0 in 5m09s. All 25 states are byte-identical to an independent re-derivation by verify_samples.py, which uses label/INT96 objects, integer-nanosecond hours and packed-key sorting. Every index field and the manifest counts match.
- `build.sh` and `verify.sh` read only `.data/downloads/<id>/`. The only network code is the curl calls in `download.sh`. No credentials anywhere.
- Bytes, inspected with stdlib `array`/`struct` on DC, ND and AZ:
  - MWh ranges and diurnal peaks are plausible (DC 16–17 EST; AZ 19 EST = 17 MST).
  - The width lattice is as claimed.
  - Every segment's normalized profile and zero pattern is distinct, so there are no scaled copies; there are no byte-duplicate or all-zero segments.
  - Nonzero lag-1 equality is about 0.065, so there are no artificial runs.
- Time axis, checked independently with DST: week(2012-03-18)[t] == week(2012-03-04)[t+1] with 1.000 equality among nonzero pairs in DC and ND, which observe DST. AZ matches unshifted (0.986; the remainder is consistent with the Navajo Nation counties, which observe DST). A same-DST control (Mar 25 vs Mar 18) gives 1.000.
- License: I read the registry YAML in the downloads and the OEDI 5958 page.
- Novelty:
  - `novelty.py --terms` (dsgrid, tempo_project, nrel-pds-dsgrid, charging load, electric vehicle charging) matches only this candidate.
  - `--type/--instrument/--archive` returns 0/0/0.
  - `--url` crashes on a malformed URL in the existing manifests (a tool bug), so I also grepped `datasets/`, `staging/` and the registry directly.
- Nit, not blocking: the `build.sh` header comment (line 4) still says "in stored row order". The code, manifest and README all describe the key order correctly.
