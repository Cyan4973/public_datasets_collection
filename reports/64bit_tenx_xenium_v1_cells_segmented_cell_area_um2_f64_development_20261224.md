# 10x Xenium V1 per-cell segmented cell area (um^2) float64 development

## Outcome

Accepted `tenx_xenium_v1_cells_segmented_cell_area_um2_f64`. It holds the native float64 `cell_area` column of the complete `cells.csv.gz` of ten public 10x Genomics Xenium V1 runs, all processed with Xenium Onboard Analysis (XOA) 1.0.2: six FFPE human breast sections and four fresh-frozen mouse brain sections.

This family is distinct from the accepted `tenx_xenium_v1_transcript_qv_f32`:
- **That recipe:** reads a different published object (`transcripts.csv.gz`) for a different quantity (per-transcript decoder qv, float32).
- **This recipe:** collects per-cell segmentation morphology.

Novelty kind is `new_quantity`. There is no cell-segmentation-area family locally or downstream at any width. Strict v2 verdict is OK.

## Source and rights

- **Source:** `https://cf.10xgenomics.com/samples/xenium/1.0.2/<run>/<run>_cells.csv.gz`, ten objects of 6,094,872 to 38,980,532 bytes (187,596,585 bytes total), last modified 2023-01-22.
  - Size, ETag and SHA-256 are pinned per object in `scripts/runs.tsv`.
  - `download.sh` checks size and ETag before fetching, and size and SHA-256 after.
- **License:** CC BY 4.0. The five 10x dataset pages covering the ten runs each state "This dataset is licensed under the Creative Commons Attribution 4.0 International (CC BY 4.0) license."
  - The live pages sit behind a browser checkpoint, so the evidence is five pinned raw Wayback `id_` snapshots (`scripts/pages.tsv`, shared with the transcript-qv recipe).
  - Each snapshot also states "analyzed using Xenium Onboard Analysis 1.0.2" and links the run's `samples/xenium/1.0.2/<run>/` directory and `outs.zip`.
  - The cells files are served from those same run directories.
- **Safety:** the human tissue is de-identified vendor demonstration material. Only per-cell areas are emitted: no coordinates, counts or gene data.

## Shape and conversion

- **Natural record:** one Xenium run (one tissue section) and its complete `cells.csv.gz`.
  - One sample per run, cells in stored `cell_id` order. `cell_id` is consecutive from 1 to N in every run.
  - No sharding, no concatenation.
- **Field:** `cell_area`, located by header name inside the exact 9-column XOA 1.0.2 header.
  - Each value is `float(token)` packed with `struct.pack('<d')`.
  - Every token must be finite, > 0, and bit-exactly the binary64 product `k * 0.04515625`, where k is the mask pixel count and 0.04515625 µm² = (0.2125 µm)².
  - Any off-lattice value is fatal, because it would mean a different XOA version.
- **Excluded:**
  - `nucleus_area` and every other column.
  - XOA 1.3+ runs: polygon-based areas, entirely off this lattice.
  - The two XOA 1.0.1 Rep1/Rep2 runs, to keep one software version.
  - The cropped Coronal_Subset_CTX_HP, which duplicates the Coronal run.
- **Width:** the source writes shortest-repr decimals of binary64 products.
  - About 96% of values change after a float32 round trip.
  - About 28% are not the nearest double to the exact decimal product (e.g. `400.85203125000004`).
  - So the stored float64 is exactly what the XOA software computed and wrote, not a widened code. This matches accepted f64 lattice families such as `dandi_000021_allen_npx_unit_spike_times_f64`.

## Accepted output

- Primary samples: 10
- Primary values: 4,255,822
- Primary bytes: 34,046,576
- Per-sample values: 130,870 (Mouse Coronal) to 892,966 (Breast IDC_Big_1); median 361,175
- Value range: 2.94 to 1,910.29 µm² (pixel counts 65 to 42,304)
- Medians: breast 97.6-155.6 µm²; mouse brain 250.6-319.1 µm²
- Distinct values per run: 15,377 to 22,797
- Highest mode share in any run: 0.00046
- Aggregate SHA-256 of sample SHA-256s: `c13f2d304eb0da2cc6ba5eb36831ff3cbfcf6dfa2ed972c110a7b2c31285cc32`
- Strict v2 OK:
  - best OpenZL ratio 4.68 (`zl.tokenize_numeric_sorted`), transformer gap 0.56%
  - nearest family `nasa_power_daily_wind` ws10m: fdist 0.065, d_bf 0.37, c_top3 0.52, not a clone
  - no redundant series, sibling-clone, fill or interleave warnings

## Judge checks

- **Gate:** `gate.py` PASS with no warnings.
- **Verify:** I ran `verify.sh` and it succeeded. The independent zlib/byte-split re-derivation is byte-equal for all 10 runs. Source and sample SHA-256 values and stored-dtype min/max/median also match.
- **Build:** `build.sh` contains no network access; it calls the helper's build on local `.data/downloads` files only.
- **Bytes:** I read all 10 samples with `struct`.
  - 0 values off the k×0.04515625 lattice.
  - About 4% of values are float32-exact.
  - Lag-1 autocorrelation is 0.30-0.59, consistent with spatial cell ordering.
  - Percentile profiles are plausible for nuclei grown by expansion. The upper range is about 1,400-1,900 µm² in every run, which points to one expansion parameter.
  - I re-confirmed the 27.9% not-nearest-decimal fraction on Mouse Coronal with `Decimal`. Raw CSV tokens are double reprs.
- **Duplicates:** no 6-value window is shared between any pair of runs. Same-index equality between IDC/IDC_With_Addon, ILC/ILC_With_Addon and Big_1/Big_2 is at chance level (74-133 matches). These are distinct sections, not re-analyses.
- **Rights:** I opened all five downloaded Wayback snapshots. Each has the CC BY 4.0 sentence, the XOA 1.0.2 statement and the run directory links. No credentials appear in any script.
- **Novelty:** `novelty.py --terms` and `--type` matched only the sibling transcript-qv recipe (a different file and quantity) and unrelated CFD mesh `cell_area` recipes. The downstream `le-u64` tree has no cell or segmentation families. The `--url` check crashed with an "Invalid IPv6 URL" error, so I grepped the manifests and ledger by hand: no other recipe fetches `cells.csv.gz`.
- **Homogeneity:** one unit, one lattice, one pipeline version. The 2-3x median shift between breast and mouse brain has overlapping ranges on the same lattice; I judged it tissue variation, not a regime change.
