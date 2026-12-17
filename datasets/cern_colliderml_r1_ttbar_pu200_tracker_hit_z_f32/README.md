# CERN ColliderML Release 1: ttbar pu200 silicon-tracker hit z (float32)

Global z coordinate (mm) of every digitized silicon-tracker hit in simulated
14 TeV proton-proton collision events: ttbar production overlaid with 200
pileup interactions (HL-LHC conditions), in the Open Data Detector (ODD)
geometry. The simulation chain is MadGraph5/Pythia8 event generation, then
DD4hep + Geant4 detector simulation, then ACTS digitization, converted by the
ColliderML team to Parquet. **This is simulation output, not a measurement.**

- Source: <https://huggingface.co/datasets/CERN/ColliderML-Release-1>, pinned
  at commit `a3b0f0777c7d0944aa124f4788975483c30f4b2c`
- DOI: [10.57967/hf/7269](https://doi.org/10.57967/hf/7269); paper
  arXiv:2512.15230 (Elitez et al., 2025)
- License: CC-BY-4.0 (card front matter `license: cc-by-4.0` and Dataset
  Summary "**License**: CC-BY-4.0"; API: not gated, not private)

## What is collected

| | |
|---|---|
| table | `ttbar_pu200_tracker_hits` (1000 shards × ~100 events) |
| shards | `train-00000-of-01000`, `train-00001-of-01000` |
| column | `z` (`list<float32>`, "Measured hit position (mm)") |
| sample | one simulated collision event = one parquet row |
| samples | 200 (event_id 0..199) |
| values | 49,678,914 (about 250k hits per event) |
| bytes | 198,715,656 |

There is one series, `tracker_hit_z_f32`. It is native float32, with the bytes
copied unchanged from the parquet FLOAT values and written little-endian.

The z stream mixes three kinds of hit position. Endcap-disk hits sit on a few
fixed plane positions (±2947.5, ±2547.5 mm, ...). Barrel hits fall on
module-pitch lattices. The remaining hits are continuous. Adjacent hits repeat
exactly about 51% of the time. Values span ±3025.5 mm, which matches the
footer statistics.

Excluded on purpose:
- `x` and `y`: their rotated-lattice statistics form a different regime, and
  they are siblings of z.
- `true_*`: undigitized truth positions.
- `time` and the id columns.
- pu0 and the other physics processes: hit multiplicity changes about 60×,
  which is a different regime.
- The particles, calo_hits and tracks tables.

## How it is fetched (no whole-shard download)

Each shard is about 708 MB. `download.sh` fetches only these byte ranges
through the pinned resolve URL (`curl -L`; the signed xet CDN redirect is
never stored):

1. A HEAD request checks `x-repo-commit`, `x-linked-size` and
   `x-linked-etag` (the LFS sha256 of the whole file) against `shards.tsv`.
   The sha256 of each fetched z chunk is also pinned there. Build and
   download both check it.
2. It fetches the last 64 KiB and checks the footer sha256. It parses the
   Thrift FileMetaData and takes the `event_id` and `z.list.element` column
   chunk ranges from the footer (they are not hard-coded).
3. It fetches the z chunk (~49.6 MB per shard) and the event_id chunk (561 B)
   in fixed 8 MiB range pieces. Each piece must return HTTP 206 with the exact
   length and is retried on failure. Finished pieces survive a re-run, since
   `curl -C -` cannot be combined with `--range`.
4. It concatenates the pieces and page-walks the result. The pages must tile
   the chunk exactly, their value counts must sum to the footer's
   `num_values`, and only dictionary and v1 data pages are allowed.

It also fetches the dataset card (sha256-pinned; the license line and DOI are
checked) and the small dataset API JSON (gated, private and license are
checked). The total download is about 99.2 MB.

## Decode (`scripts/`)

- `minipq.py` is a pure-stdlib Parquet reader copied from the accepted
  `hf_unitree_g1_dex3_teleop_joint_state_f32` recipe. It handles raw snappy,
  Thrift compact, the RLE/bit-packed hybrid, and schema-derived max levels:
  def 3 and rep 1 for `z.list.element`. It decodes the PLAIN dictionary page,
  then RLE_DICTIONARY pages and the PLAIN fallback pages. This recipe adds
  `RangeFile`, which maps absolute file offsets onto a locally stored range,
  and `walk_pages`.
- `selftest_minipq.py` is a synthetic test that runs before both build and
  verify. It covers snappy with every tag kind, overlapping copies and
  corruption, the hybrid decoder at widths 0-19, LIST<FLOAT> with null lists,
  empty lists and null elements, and dictionary/PLAIN-fallback pages in v1 and
  v2 layouts. It decodes from the chunk byte range alone, rejects truncated
  ranges, and round-trips a ColliderML-shaped file with the row split at
  repetition level 0.
- `colliderml_z.py` implements footer, check-chunk, build and verify. Events
  are split where the repetition level is 0, and each event's bytes become one
  `.bin` file named `<config>_<shard>_event<event_id>.bin`.

Missing-value policy (fatal, in both build and verify): a definition level
other than 3 (null or empty list, or null element), NaN or inf, |z| > 3030 mm,
fewer than 1000 hits in an event, a constant or degenerate event, a missing or
duplicate event_id, or a value count that differs from the footer. Per the
dataset card, events with no hits have no row upstream.

`verify.sh` re-decodes every event and compares the bytes with each sample
file. It checks the index fields, including min/max of the stored float32,
sha256 and distinct counts. It checks that per-shard min/max and null_count
match the parquet column statistics, that totals match the footer
`num_values`, and that `sample_count` and `total_size_bytes` match the
manifest.

## Novelty and risks

- This would be the first collider tracker-hit family. No ColliderML, ODD or
  tracker-hit recipe exists locally, in the registry or downstream.
  `zenodo_trackml_event_truth_f32` was rejected because its events were too
  small (median 235 values). Here each event holds about 250k values in a
  single field, which meets that entry's retry condition.
- Strict v2 (`tools/autocollect/strict_v2.py gate`) on the full 200-event
  output: verdict OK, no redundant series. The nearest family is
  `aemo_nem_fpp_bess_4s_measured_mw_f32`. Two of the four clone criteria hold:
  d_bf 0.6% (under the 5% threshold) and gap_compat (gaps -3.35% vs -2.25%,
  a difference of 1.1 pp). The other two do not: fdist 0.233 (threshold 0.15)
  and c_top3 0.1125 (threshold 0.10). It is not a clone, but c_top3 is only
  just over its threshold. Best depth-3 ratio is 3.29 (top op
  `zl.range_pack`). The next neighbours (modelnet10 mesh vertices, worldclim
  tavg) are far away: fdist ≥ 0.37 and d_bf ≥ 0.6.
- About 51% of adjacent values repeat exactly (index field
  `adjacent_repeat_fraction`, 0.49-0.53 across events), and about 27% of
  values are distinct per event. That comes from the upstream hit order and
  the digitization lattice; it is not a local artefact.
- The data is Geant4/ACTS Monte Carlo simulation, which a judge may weigh
  against a measured source.
