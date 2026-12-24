# Neotoma fossil pollen and spore counts (NISP), uint16

Raw palynological tallies from the [Neotoma Paleoecology Database](https://www.neotomadb.org/).
Each value is the number of identified specimens (NISP): how many fossil pollen
grains or spores of one taxon were counted under the light microscope in one
sediment level of a lake, bog or marsh core. One sample is one Neotoma dataset
of type `pollen`, the count table of one collection unit (usually one core).

- License: CC BY 4.0 (Neotoma Data Use and Embargo Policy: "All data available
  through the Neotoma Paleoecology Database are free to use with attribution
  under a CC BY 4.0 license."). Attribution has three levels: Neotoma (Williams
  et al. 2018, Quaternary Research 89:156-177), the constituent database, and
  each dataset's DOI and primary publication. `build.sh` writes
  `filtered/<id>/attribution.tsv` with the constituent database, PI, DOIs, site
  and collection unit of every emitted dataset.
- Access: anonymous API v2.0, no key.

## Selection

- `pollen_dataset_ids.tsv` pins the 6,973 `pollen` datasetids that
  `GET /v2.0/data/datasets?datasettype=pollen&limit=10000` listed on
  2026-12-24. 'pollen surface sample' datasets (modern single-level samples)
  are a different datasettype and are excluded.
- Each payload comes from `GET /v2.0/data/downloads/<datasetid>`.
- A datum is kept when `units == 'NISP'`, `element` is in `{pollen, spore,
  pollen/spore}`, `ecologicalgroup != 'LABO'` and `value` is not null.
  Unidentified-grain (UNID) tallies are kept. Laboratory rows (exotic marker
  spikes, sample quantity), cysts, other elements and other units are dropped.
- A dataset is skipped (listed in `filtered/<id>/skipped.tsv`) when any kept
  value is non-integer (some analysts count half grains as 0.5), negative or
  above 65535, or when fewer than 1,000 values are kept.
- A dataset whose emitted value sequence is byte-identical to that of a lower
  datasetid is skipped as `duplicate_content_of_<id>` (re-uploads of the same
  count table, mostly in the European Pollen Database).

## Realized scope (build of 2026-12-24)

- 6,973 pinned ids, 6,973 payloads stored (0 gaps, 74,034,836 gzip bytes).
- 2,491 samples, 6,015,338 values, 12,030,676 bytes; values per sample
  1,000..30,127 (median 1,811).
- Skipped: 3,924 below 1,000 values, 535 non-integer (half-grain 0.5
  convention), 7 above 65535, 16 exact duplicate tables.
- Max value 52,736, from an Isoetes spore tally (dataset 506); the largest
  values are aquatic and peat spores (Isoetes, Sphagnum, Bryophyta). The
  datasets skipped for being above 65535 have the same cause (e.g. a Bryophyta
  tally of 556,512 in dataset 3969). About 1.5% of values exceed 255.
- 22 samples come from uploads that store explicit zero counts for absent
  taxa: a dense table with 70-81% zeros, against the sparse nonzero-only
  tables of all others. These recorded zeros are kept as served (52,128 zeros
  in total, 0.9% of values).

## Order

Values are written in the served order: `samples[]` (levels, by depth in every
probe), then `datum[]` within a level. The API serves each level's taxa
ascending by value: all 201,433 emitted levels with at least two values are
non-decreasing. So each sample is a down-core sequence of short rising ramps,
one per level (median about 30 values). This is the API's own order, not a
re-sort by this recipe, and it is kept as-is. The taxon identity of each value
is not emitted.

## Scripts

- `download.sh`: fetches the live list (drift report only), then every pinned
  payload, gzip-encoded, with 2 parallel workers and a 0.3 s delay after each
  request. It is resumable and idempotent: an id whose `.json.gz` and `.sha256`
  sidecar exist and match is skipped. It rejects payloads that do not have
  status `success`, have empty data or samples, or have the wrong id or type.
  Gaps are logged in `gaps.tsv`; the script fails only below 90% coverage. It
  writes `download_manifest.tsv` (datasetid, gzip bytes, decoded JSON sha256).
- `build.sh`: stdlib-only parse, filter and `struct.pack('<%dH')`. It writes
  one sample per qualifying dataset, plus `samples.jsonl` (with stored
  min/max, neotoma_datasetid, database, levels, sha256s), `attribution.tsv`,
  `skipped.tsv` and `build_stats.json`.
- `verify.sh`: re-derives every sample from local JSON with a separately
  written filter, requires the emitted set to equal the qualifying set, and
  checks bytes, hashes, min/max and the manifest totals. It applies the same
  lowest-datasetid rule to identical tables, and rejects duplicate,
  constant or all-zero samples, below-floor output, and output with no value
  above 255.

## Caveats

- Neotoma is a live, curated database. Records can be edited, and embargoed
  datasets are not served. The id list is pinned and per-dataset sha256s are
  recorded, but a re-run can differ slightly; drift is logged rather than
  treated as fatal.
- Only about 1.5% of values exceed 255, so the upper byte is mostly zero. uint8
  cannot hold the data, so uint16 is the minimal native width.
