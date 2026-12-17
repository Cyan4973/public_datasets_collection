# CERN ColliderML ttbar pu200 tracker-hit z float32 development

## Outcome

Accepted `cern_colliderml_r1_ttbar_pu200_tracker_hit_z_f32`. It is the first collider silicon-tracker hit family in the corpus. Each sample is the digitized global z coordinate (mm) of every tracker hit in one simulated 14 TeV proton-proton ttbar event with 200 pileup interactions (HL-LHC conditions), in the Open Data Detector geometry.

The material is Monte Carlo simulation (MadGraph5/Pythia8, then DD4hep + Geant4, then ACTS digitization), published by the ColliderML collaboration as an open benchmark. The repository already accepts simulation outputs as precedent, e.g. `zenodo_calochallenge_showers_f64` and `hf_pilarnet_m_lartpc_point_records_f32`.

## Source and rights

- Source: Hugging Face `CERN/ColliderML-Release-1`, pinned commit `a3b0f0777c7d0944aa124f4788975483c30f4b2c`; DOI 10.57967/hf/7269; paper arXiv:2512.15230
- Shards: `data/ttbar_pu200_tracker_hits/train-00000-of-01000.parquet` (708,265,723 B, LFS sha256 `d5984789…`) and `train-00001-of-01000.parquet` (709,286,901 B, LFS sha256 `f92443e4…`)
- Only the footer, the `event_id` chunk (561 B) and the `z.list.element` chunk of each shard are fetched, by HTTP range requests at offsets parsed from the footer: 49,587,610 B and 49,502,691 B, pinned sha256 `b8577d00…` and `fb3bd3e8…`. Total range bytes: 99,222,495.
- License: CC-BY-4.0. The pinned card (sha256 `6dd159c3…`) has `license: cc-by-4.0` in its front matter and "**License**: CC-BY-4.0" in its Dataset Summary. The API reports `gated=false` and `private=false`.

## Shape and conversion

One natural record is one simulated collision event, i.e. one parquet row of `ttbar_pu200_tracker_hits`. The decoder is a pure-stdlib parquet/snappy/thrift reader. Each shard decodes as 1 dictionary page, 3 RLE_DICTIONARY v1 pages and 91 PLAIN-fallback v1 pages. DATA_PAGE_V2 is rejected.

Events are split at repetition level 0. The FLOAT bytes of each event are written unchanged as little-endian float32, in upstream hit order (by detector volume and layer). Within each event this order runs through the pixel endcap disks (fixed plane z), the continuous pixel barrel, the strip endcaps (0.5 mm lattice) and the strip barrel (0.25 mm lattice). Every event has the same layout.

The following are all fatal in both build and verify:
- a definition level other than 3, NaN or inf, or |z| > 3030 mm;
- fewer than 1000 hits in an event, or a degenerate event;
- a missing or duplicate event_id;
- a value count that differs from the footer.

Excluded on purpose: the sibling `x`/`y` coordinates, the `true_*` truth positions, `time`, the id columns, pu0, the other physics processes, and the other tables.

## Accepted output

- Samples: 200 (event_id 0..199, 100 per shard)
- Primary values: 49,678,914 (24,819,105 + 24,859,809, equal to the footer num_values)
- Primary bytes: 198,715,656
- Values per sample: minimum 176,078, median 247,144, maximum 341,925
- Value range: [-3025.5, 3025.5] mm on every shard, equal to the parquet column statistics; null_count is 0
- Adjacent-repeat fraction per event: 0.494–0.528; distinct-value fraction: 0.260–0.294
- Aggregate SHA-256 of the samples in index order: `3eb19f85be70b7844f3024a2dca82e014fde1b88147c7714b8c655ea0c58a8da`
- Strict v2: OK. Nearest family is `aemo_nem_fpp_bess_4s_measured_mw_f32` (fdist 0.2326, d_bf 0.006, c_top3 0.1125, gap -3.35% vs -2.25%). It is not a clone, because fdist and c_top3 are both above their thresholds. Best depth-3 ratio is 3.29 (`zl.range_pack`). There are no fill, sibling or interleave warnings.

## Judge checks

- `gate.py staging/<id>`: PASS with no warnings.
- `bash verify.sh` (run by the judge): exit 0. The self-test passed, and 200 events were re-decoded and matched byte for byte, along with the index, footer statistics and manifest totals.
- Independent decode: I wrote a separate snappy, thrift-compact and RLE-hybrid decoder in /tmp that shares no code with the recipe. On both shards, all 91 PLAIN and 3 dictionary data pages match the concatenated samples byte for byte. All definition levels are 3, and the 100 repetition-level-0 positions per shard equal the cumulative sample boundaries.
- Bytes: I inspected samples 0, 57, 123 and 199. The physically expected structure is present: endcap planes at ±2947.5, ±2547.5 and ±2197.5 mm, a continuous pixel barrel, and strip lattices. Only about 19% of values are exactly representable in f16 and the low 16 bits are zero for 4.4%, so float32 is the honest width. All 200 sha256 values are distinct.
- Rights: I read the pinned card's front matter, Dataset Summary and schema (`x, y, z list<float32> Measured hit position (mm)`) and the API JSON.
- Novelty: `novelty.py` (URL, terms, vocabulary, type, instrument, archive) found no collider tracker-hit family locally, in the registry, in the ledger or downstream. `zenodo_trackml_event_truth_f32` was rejected for 235-value events, and this recipe meets its retry condition of a median of at least 1,000 values. novelty.py `--url` crashed on an unrelated malformed `exomol` URL in another recipe; I ran it through a /tmp wrapper that skips that URL.
- No network calls in build.sh or the scripts. No credentials anywhere.
