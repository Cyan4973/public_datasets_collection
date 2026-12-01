# movebank_bas_gls_light_level_u8

Raw light levels recorded by **British Antarctic Survey (BAS) / Biotrack MK-series solar
geolocators** (GLS) worn by wild birds, from three Movebank Data Repository packages. One
sample is one geolocator deployment (one tag on one bird, deployment to retrieval). It holds
the full light-level series in timestamp order, stored as uint8.

The logger's recording interval is part of the generation process, so each interval is its own
primary series:

| series | content | samples |
|---|---|---|
| `gls_light_level_2min_u8` | max light of each 2-minute interval | 12 shrike |
| `gls_light_level_5min_u8` | max light of each 5-minute interval | 7 shrike, 6 knot, 23 petrel |
| `gls_light_level_10min_u8` | max light of each 10-minute interval | 11 shrike |

## Material

BAS MK loggers (MK10, MK10s, MK12) and the commercial Biotrack MK4083 sample a photodiode
every minute. They store the **maximum light of each recording interval** on the native integer
scale **0..64**, which clips at 64 in daylight. This raw signal feeds twilight-based
geolocation. A series has long saturation runs at 64 in daylight, runs at 0 at night,
twilight ramps through 1..63, and dips from shading by burrows, vegetation, plumage or cloud.

| package | DOI | license | tags kept by maker filter | cadence |
|---|---|---|---|---|
| shrike: red-backed shrikes (Pedersen et al. 2020) | 10.5441/001/1.4bt7365c | CC0 1.0 | 30 BAS tags (32 reference rows) | 2, 5 or 10 min (duty-cycle field) |
| knot: Red Knot NZ 2013 (Battley, Lisovski & Conklin 2024) | 10.5441/001/1.328 | CC BY 4.0 | 6 tags (no maker field) | 5 min (probed) |
| petrel: Antarctic petrels (Descamps et al. 2016) | 10.5441/001/1.q4gn4q56 | CC0 1.0 | 23 Biotrack MK4083 tags | 5 min (probed) |

The same packages also hold deployments that are excluded:
- Migrate Technology Intigeo P65 in the shrike package. These are lux codes in multiples of
  1.136, up to tens of thousands. The maker filter removes them, and so would the lattice test.
- Lotek LAT2500 and Catnip GPS tags in the petrel package. The maker filter removes them.

The Red Knot reference data has no manufacturer column. There, every deployment must pass
the **value-lattice test**: all values are integers in 0..64 and the value 64 is reached.

The recording interval is a tag setting. The shrike reference data declares it per tag in
`duty-cycle` ("max light recorded every N min"). Red Knot and petrel deployments declare none,
and all realize a 300 s step. The index records the declared interval
(`declared_cadence_s`, shrike only), the realized modal step (`modal_step_s`) and the
series interval (`recording_interval_s`) of every sample.

## Conversion

1. Stream each light table (zip members with stdlib `zipfile`), decoded as latin-1. Columns
   are located by header name; the petrel table has extra `comments` and `tag-tech-spec`
   columns.
2. Keep `solar-geolocator-raw` rows whose tag passes the maker filter. Drop and count
   `visible=false` rows and rows with an empty value.
3. Group rows by (`tag-local-identifier`, `individual-local-identifier`). Shrike tags 47 and
   48 each have two yearly reference rows for one physical deployment, so each yields one
   sample.
4. Drop a deployment if any of these holds:
   - any value is off the 0..64 integer lattice
   - it has fewer than 1,000 values
   - it never reaches 64
   - one value makes up more than 90% of it
   - it has fewer than 16 distinct values
5. Sort by (timestamp, event-id). The realized modal step (rounded seconds between
   consecutive records) picks the series: 120 s goes to 2min, 300 s to 5min, 600 s to 10min.
   Any other step drops the deployment as `unsupported_interval`. A declared duty-cycle that
   differs from the modal step drops it as `interval_mismatch`. Dropped deployments are never
   folded into another series. None were dropped.
6. Write each value as one byte into `samples/<id>/<series_id>/`. Gaps are not filled.

Per-sample statistics in `samples.jsonl` include `share_0`, `share_64`, `share_ramp_1_63`,
`mode_share`, `modal_step_s`, `non_modal_steps`, `max_gap_s`, `duplicate_timestamps`, the
tag maker and model, and `source_doi`. Every kept and dropped deployment is listed in
`filtered/<id>/ingest_stats.json`.

`verify.sh` re-parses every table with an independent split-based tokenizer, not the csv
module. It re-derives the selection, every sample byte, the index statistics and each
deployment's modal step from its own timestamps. It checks that each sample sits in the
matching series directory and index `series_id`, that each series directory holds exactly its
expected files, and that each manifest `[[series]]` matches its realized `sample_count` and
`total_size_bytes`. The floors (at least 10,000 values or 100 KB, median at least 1,000) are
applied per series.

## Scope

Download: about 145.6 MB (41.1 MB + 78.0 MB + 26.2 MB, plus small metadata). The shrike
2017/2018 packages are subsets of the 2020 package and are not fetched.

Realized output: **59 samples, 7,105,786 bytes** of uint8.

| series | package | samples | values | values per sample |
|---|---|---|---|---|
| `gls_light_level_2min_u8` | shrike | 12 | 3,017,718 | 212,399..288,831 (median 245,025.5) |
| `gls_light_level_5min_u8` | shrike | 7 | 814,085 | 89,279..211,391 |
| | knot | 6 | 523,137 | 53,856..100,800 |
| | petrel | 23 | 2,216,718 | 82,943..111,167 |
| | all | 36 | 3,553,940 | median 98,063 |
| `gls_light_level_10min_u8` | shrike | 11 | 534,128 | 43,716..54,552 (median 48,638) |

In every shrike sample the realized modal step equals the declared duty-cycle. All 6 knot tags
pass the lattice test, including V025 and RK.

| series | share of 0 | share of 64 | share of 1..63 | largest per-sample mode share |
|---|---|---|---|---|
| 2min | 46.4% | 40.7% | 13.0% | 0.561 |
| 5min | 46.6% | 47.2% | 6.2% | 0.753 (petrel 4181999, 75% dark) |
| 10min | 42.6% | 54.2% | 3.2% | 0.587 |

The petrel 4181999 dark share comes from polar winter, burrows or plumage shading. Shrike and
knot deployments never exceed a mode share of 0.59. No deployment failed the lattice,
degeneracy or interval rules. There are no
hidden, empty or duplicate-timestamp rows. 1,616,421 shrike rows belong to Migrate Intigeo tags
and are excluded by the maker filter. All 2,216,718 petrel rows carry BASTrak
`comments=ok`; none is flagged `suspect`. Recording gaps are not filled: they are recorded as
`non_modal_steps` and `max_gap_s` per sample.

## Attribution and licenses

- **Red Knot NZ 2013 (CC BY 4.0)**: Battley PF, Lisovski S, Conklin JR. 2024. Data from:
  Study "Red Knot geolocator tracking New Zealand 2013". Movebank Data Repository.
  https://doi.org/10.5441/001/1.328. Licensed under CC BY 4.0
  (https://creativecommons.org/licenses/by/4.0/). Samples `knot__*.bin` are unmodified copies
  of the published integers, converted to uint8. The data are described in Lisovski S et al.
  2024, PNAS 121(19): e2311146121, https://doi.org/10.1073/pnas.2311146121.
- **Red-backed shrikes (CC0 1.0)**: Pedersen L, Onrubia A, Vardanis Y, Barboutis C, Waasdorp S,
  van Helvert M, Geertsma M, Ekberg P, Willemoes M, Strandberg R, et al. 2020. Data from:
  Remarkably similar migration patterns between different red-backed shrike populations
  suggest that migration rather than breeding area phenology determines the annual cycle.
  Movebank Data Repository. https://doi.org/10.5441/001/1.4bt7365c. Paper: J Avian Biol,
  https://doi.org/10.1111/jav.02475.
- **Antarctic petrels (CC0 1.0)**: Descamps S, Tarroux A, Cherel Y, Delord K, Godø OR, Kato A,
  Krafft BA, Lorentsen S-H, Ropert-Coudert Y, Skaret G, Varpe Ø (2016). Data from: At-sea
  distribution and prey selection of Antarctic petrels and commercial krill fisheries.
  Movebank Data Repository. https://doi.org/10.5441/001/1.q4gn4q56. Paper: PLoS ONE 11(8):
  e0156968.

Every download checks the license, both from the DSpace `dc.rights` and `dc.rights.uri`
fields and from the README text of each package. The CC0 READMEs ask that the works still
be cited appropriately.

## Running

```bash
bash staging/movebank_bas_gls_light_level_u8/download.sh   # driver / user only
bash staging/movebank_bas_gls_light_level_u8/build.sh
bash staging/movebank_bas_gls_light_level_u8/verify.sh
```

All three scripts honour `DATA_DIR` (default `.data`) and log to
`$DATA_DIR/logs/movebank_bas_gls_light_level_u8/`.
