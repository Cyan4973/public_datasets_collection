# Vosk Kaldi HCLr decoding-graph arc destination states (uint32)

For each permissively licensed Vosk speech-recognition model that ships a lookahead decoding graph `graph/HCLr.fst` (or `HCLr.fst` at the zip root for older small models), the recipe emits the **destination state id (`nextstate`) of every arc** in stored state/arc order, as one raw `uint32` little-endian sample per model.

- Source: https://alphacephei.com/vosk/models (Alpha Cephei). Pinned 2026-12-24.
- Scope: **33 models, 76,424,884 arcs, 305,699,536 bytes**. This is every Apache-2.0/MIT row on the models page whose zip contains HCLr.fst. Sample sizes run from 393,020 arcs (small-en-in-0.4) to 28,893,970 (uk-v3-lgraph, 115.6 MB). The median is 1,035,593 values.
- Download: only the HCLr.fst member, plus the README member when present, of each zip, fetched by HTTP byte range. That is 460,111,925 compressed HCLr.fst bytes plus 4,801 README bytes; the realized download, including the 256 KiB central-directory tails, is 468,833,002 bytes.

## Material

Vosk models are Kaldi chain (TDNN-F) acoustic models. They are packaged with a decoding graph built by Vosk's `mkgraph_lookahead.sh`. `HCLr.fst` is the H∘C∘L composition (HMM topology ∘ context dependency ∘ lexicon), determinized, minimized and arc-sorted. It is stored as an OpenFST `olabel_lookahead` MatcherFst that wraps a `ConstFst<StdArc>`. At run time it is composed on the fly with the grammar `Gr.fst`. All 33 graphs were checked through header range probes: `const` version 2, `standard` (tropical float) arcs, unaligned, no symbol tables.

Each 16-byte ConstFst arc record is `<int32 ilabel, int32 olabel, float32 weight, int32 nextstate>`. Arcs are grouped per source state (each state record has `pos`, `narcs`). The `nextstate` values are **dense state ordinals** `0..numstates-1`. OpenFST assigns them during graph construction (composition, determinization, minimization), so they are not hashes or opaque keys. The graph has cycles (HMM self-loops, word-end arcs back to loop states), so the order is not strictly topological. Most arcs, though, go to the same state or to a nearby one. On `small-cs-0.4-rhasspy` (434,576 arcs), `nextstate - source` is 0 (HMM self-loop) for 27.9% of arcs, +1 for 12.9% and +2..+7 for another 5.4%. The rest are longer forward or backward jumps. Values use the upper 16 bits: in every graph except small-vn-0.4 (0%), between 18.6% (small-en-in-0.4) and 82.3% (uk-v3-lgraph) of values exceed 65,535 (22.6% small-cn-0.22, 25.8% small-cs-0.4-rhasspy, 36.0% small-pt-0.3, 59.2% small-de-0.15; per-model shares are printed in the build log). zlib -9 gives about 3.1x and xz about 5.1x on that sample.

Only `nextstate` is emitted. It is a homogeneous single scalar component, de-interleaved from the arc records. The other fields are left out on purpose:
- weight: only 3 distinct values (0, ln 2, ln 4)
- olabel: mostly zero
- ilabel: transition-id labels, a different regime
- state records: final weight, pos, narcs, epsilon counts
- the LabelReachable add-on (lookahead intervals)

## Licence

The Vosk models page has a **License** column for each model. `sources.tsv` records the cell for each pinned model: 32 are `Apache 2.0` and 1 is `MIT` (`vosk-model-small-cs-0.4-rhasspy`). The selection excludes:
- every AGPL, LGPL-3.0, GPLv3, CC-BY-NC-SA and CC-BY-NC-SA 4.0 row (daanzu, zamia, pguyot, linto-AGPL, spraakherkenning, tl-ph, pt-fb)
- `vosk-model-spk-*` (speaker embedding model) and `vosk-recasepunc-*` (text models), which are not ASR graphs

`vosk-model-small-ar-tn-0.1-linto` is listed as `Apache 2.0` on the page, unlike the AGPL linto models, so it is included. `download.sh` re-fetches the page and stops if any pinned model has disappeared or its URL or licence cell has changed. Each zip's `README` member is kept under `downloads/<id>/readme/` as provenance. The uk-v3 and ar-tn zips have none.

## Selection (discover.sh)

1. Parse every zip row and its licence cell from the models page.
2. Keep the Apache 2.0 / MIT ASR rows (65 zips).
3. Range-GET each zip's last 256 KiB and parse the central directory. Keep the zip when it has `<model>/graph/HCLr.fst` or `<model>/HCLr.fst`. Big server models and some others (vn-0.4, ar-mgb2-0.4, ar-tn-0.1-linto, uk-v3, small-sv-rhasspy-0.15, br-0.8) ship `HCLG.fst` only and are skipped. That leaves 33 models.
4. Inflate the first 64 KiB of each member (range GET) to read the FST header, and pin `fst_numstates` / `fst_numarcs`.

## Pipeline

- `download.sh` does the following for each model:
  1. Re-check the central-directory entry: local header offset, compressed and uncompressed size, CRC32.
  2. Range-GET the local header and re-read its own extra-field length.
  3. Fetch exactly the compressed member bytes, resumably. Each retry requests the remaining range and must get a `206` whose Content-Range starts where it asked.
  4. Raw-inflate the member and check CRC32 and size.

  It uses curl with `--speed-limit/--speed-time`, never `--max-time`, on members.
- `build.sh` stream-inflates each member, so the up-to-940 MB FSTs are never held in memory or on disk. It validates:
  - the outer header: magic, `olabel_lookahead`, `standard`, start −1, counts 0, properties equal to the inner ones
  - the add-on magic
  - the inner `const` v2 header and its flags
  - the state records: `pos` equals the prefix sum of `narcs`, and the epsilon counts are ≤ `narcs`
  - `sum(narcs) == numarcs == pinned`, and `nextstate < numstates`
  - non-empty add-on data, CRC32 and size

  It then writes `samples/<id>/hclr_arc_nextstate_u32/<model>.u32` and `index/<id>/samples.jsonl`. Each index row adds the model, licence cell, member, state and arc counts, min, max and sha256.
- `verify.sh` re-derives every sample with an independent streaming parser that does not import the build code. It compares byte-for-byte with the emitted file, and checks index sha256/min/max, the pinned counts and the manifest totals. It rejects a sample that:
  - has fewer than 1,000 values
  - is constant
  - has max below 90% of numstates
  - has more than 50% equal neighbours

  It also requires at least 90% of samples to use values above 65,535.

## Caveats

- `vosk-model-small-vn-0.4` has only 29,644 states (with 586,345 arcs, about 20 arcs per state, from a syllable lexicon). All its values therefore fit in 16 bits. It is kept because it is the same artefact type and the same generation process.
- The size distribution is skewed. uk-v3-lgraph is 37.8% of the bytes, small-uk-v3-small 10.9%, small-ko-0.22 7.6% and small-gu-0.42 6.7%; every other model is under 3% (en-us-0.22-lgraph 2.9%).
- Nearest corpus families are other integer graph-index streams: SNAP road-network edge lists, SuiteSparse column pointers and row indices, mesh connectivity. Strict v2 compares this recipe against them. The self-loop-then-local-forward pattern of HMM/lexicon WFSTs is the distinguishing regime.
