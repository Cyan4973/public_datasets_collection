# Vosk Kaldi HCLr decoding-graph arc destination states uint32 development

## Outcome

Accepted `alphacephei_vosk_kaldi_hclr_fst_arc_nextstate_u32`. The source is the official Alpha Cephei Vosk model host. This is the first weighted finite-state transducer (WFST) / ASR decoding-graph source in the corpus.

The graph-topology modality already exists locally (`snap_roadnet_edges_i32`, `osm_daily_way_references_i64`, mesh connectivity, pangenome node walks). The novelty is therefore a new source and a new graph regime, not a new modality.

The HCLr arc destination stream has its own structure: an HMM self-loop, then mostly local forward arcs, with long jumps back to word-loop states. Strict v2 measured it as OK:
- nearest family `tr_train:wine_density`, fdist 0.309
- best_bf 4.50 (top operation `zl.tokenize_numeric_sorted`)
- production Transformer gap −7.99%

One earlier judge cycle asked for a README-only repair: the descriptive shares contradicted the realized output. That repair is done, and the scripts, `sources.tsv` and the manifest are unchanged.

## Source and rights

- Source: https://alphacephei.com/vosk/models, which lists one zip per model with a per-row License column.
- Pinned models: 33, with 32 `Apache 2.0` cells and 1 `MIT` (`vosk-model-small-cs-0.4-rhasspy`; that zip's README member also states "MIT License").
- Excluded rows: every AGPL, LGPL-3.0, GPLv3 and CC-BY-NC-SA row, plus the non-ASR `vosk-model-spk-*` and `vosk-recasepunc-*`.
- Licence enforcement: `download.sh` re-fetches the page and fails if any pinned model's URL or licence cell changes.
- Integrity: each member is pinned by its zip central-directory entry (local-header offset, compressed and uncompressed size, CRC32) and by its FST state/arc counts. There is no sha256, because only byte ranges are fetched.
- Download size: 460,111,925 compressed HCLr.fst bytes plus 4,801 README bytes. The realized download directory is 468,833,002 bytes, including the 33 × 256 KiB central-directory tails and the models page.

## Shape and conversion

Each natural record is one model's `graph/HCLr.fst` (or `HCLr.fst` at the zip root for older small models). That file is an OpenFST `olabel_lookahead` MatcherFst wrapping a `ConstFst<StdArc>` (const v2, unaligned, no symbol tables).

The build stream-inflates the raw-deflate member and validates:
- both headers and the add-on magic
- the state-record `pos` prefix sum, and epsilon counts ≤ `narcs`
- `sum(narcs) == numarcs == pinned`, and `nextstate < numstates`
- non-empty add-on data, CRC32 and size

It then emits the 4th int32 of each 16-byte `<ilabel, olabel, weight, nextstate>` arc record, unchanged, as uint32 LE. It writes one sample per model, in stored state/arc order.

ilabel, olabel, weight (3 distinct values), the state records and the LabelReachable add-on are not emitted.

## Accepted output

- Models (samples): 33. This is every Apache/MIT ASR zip with an HCLr.fst; the other 32 permissive ASR zips ship only HCLG.fst.
- Primary values: 76,424,884
- Primary bytes: 305,699,536
- Minimum sample: 393,020 values (small-en-in-0.4)
- Median sample: 1,035,593 values (small-tg-0.22)
- Maximum sample: 28,893,970 values (uk-v3-lgraph; 115.6 MB, 37.8% of the bytes)
- Share of bytes in the next-largest samples: uk-v3-small 10.95%, ko-0.22 7.62%, gu-0.42 6.73%; every other model is under 3%.
- Share of values above 65,535: 18.6% (small-en-in-0.4) to 82.3% (uk-v3-lgraph) in 32 graphs; 0% in small-vn-0.4 (29,644 states).
- Inflated HCLr bytes decoded: 2,364,348,210

## Judge checks

- `gate.py`: PASS, no warnings.
- `verify.sh`, run by me: `verify_ok samples=33 total_bytes=305699536 above_u16_samples=32`.
- Independent parse: I wrote my own struct/array parser in /tmp. It reproduces all 33 samples exactly from the downloaded members.
- Field identity:
  - Per model, 21–41% of arcs are self-loops (nextstate == source state) and 7–22% go to source+1.
  - cs-rhasspy: 27.9% of arcs at delta 0, 12.9% at +1, 5.4% at +2..+7. Weights are {0.693, 1.386, 0}; olabel is 75.9% zero; ilabel runs 11..15543.
  - Values span 1..numstates−1, and every non-start state occurs as a destination.
- Quality:
  - The equal-neighbour fraction is about 0.
  - The first 16 KiB of every sample is distinct.
  - zlib -6 gives 2.5–3.4x per model.
  - On cs-rhasspy, zlib -9 gives 3.08x and xz 5.13x, matching the README.
  - small-vn-0.4 is a documented outlier: 19.8 arcs/state, 5% self-loops, 77% backward arcs. It is 0.77% of the bytes and comes from the same generation process.
- Rights:
  - The live models page has the same sha256 as the downloaded copy (54ea4c1e…).
  - My own parse of the License column matches all 33 pinned cells and URLs.
- Scope: I re-probed the zip tails of the 32 excluded permissive ASR models; all list only `HCLG.fst` (some also a rescore `G.fst`), never `HCLr.fst`.
- README figures: the per-model shares above 65,535, the byte shares and the arc and state counts all match my per-model table.
- Novelty:
  - `novelty.py --terms` finds no other recipe, registry or downstream hits. The one other match is the place name "Hevoskallio", which is spurious.
  - `--type graph_topology_ids` matches only the road-network and OSM ID families.
  - `novelty.py --url` crashed inside the tool on an unrelated corpus URL ("Invalid IPv6 URL"), so I grepped for the host by hand.
- No credentials in any script. `build.sh` and `verify.sh` read only local files.
