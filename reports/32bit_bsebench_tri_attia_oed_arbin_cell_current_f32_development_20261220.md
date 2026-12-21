# TRI / Attia 2020 closed-loop fast-charging Arbin cell current float32 development

## Outcome

Accepted `bsebench_tri_attia_oed_arbin_cell_current_f32`. It holds the measured cell current that an Arbin LBT cycler logged for the A123 APR18650M1A (1.1 Ah LFP/graphite) cells of the four closed-loop-optimization (CLO) rounds in Attia et al., "Closed-loop optimization of fast-charging protocols for batteries with machine learning", Nature 578, 397-402 (2020).

This is the first 32-bit battery cell-current family in the corpus. Battery cell current exists locally only at 64 bits: `borealis_mcmaster_a123_hev_wltp_aging_ah_current_f64`, a Digatron cycler running HEV WLTP drive cycles. This recipe has a different source (the TRI Experimental Data Platform), a different instrument and a different regime: multi-step constant-current fast charge, CV taper, exact-zero rests and a 4C discharge. Novelty kind: new content in a known modality.

## Source and rights

- Canonical publisher: Toyota Research Institute Experimental Data Platform, https://data.matr.io/1/projects/5d80e633f405260001c0b60a.
- Download host: BSEBench Hugging Face raw mirror `bsebench-org/tri-attia-fast-charge-2020-raw`, pinned at git revision `d708eaba2379fdb87839e05e080073de012f5815`. The mirror re-hosts the official `data.matr.io/1/api/v1/file/<id>/download` files unmodified.
- Downloaded CSV bytes: 2,597,377,802 (188 files). Each file is pinned by size and SHA-256 in `selection.tsv` and cross-checked against the mirror's `SHA256SUMS.txt` (sha256 `277a8ed8…fe33`).
- License: CC BY 4.0. The evidence:
  - The platform's own configuration endpoint, `https://data.matr.io/1/api/v1/edp/configuration`, returns `"license": {"label": "CC BY 4", "url": "https://creativecommons.org/licenses/by/4.0/"}`. download.sh fetches and greps the mirror's capture of it (499 bytes, sha256 `5951a239…842a`), which is byte-identical to the live endpoint.
  - The mirror card front matter says `license: cc-by-4.0`.
  - `BSEBENCH_SOURCE.json` gives spdx `CC-BY-4.0`, with `source_catalog_license_verified: true`.
  - The Nature data-availability section points to data.matr.io.
- Attribution: the Nature article (doi:10.1038/s41586-020-1994-5) and the TRI data platform.

## Shape and conversion

- **Natural record:** one per-cell Arbin channel CSV, covering one cell's CLO-round test of about 107 to 121 cycles. Each sample is that test's `Current` column in logging order, about every 5 s plus event-triggered records.
- **Parsing:** the column is located by header name. Exactly one 16-column header layout appears across all 188 files.
- **Encoding:** each string is rounded to float32 and must be a float32 rendering of at most 8 significant digits; otherwise the build stops. Values are written as raw little-endian IEEE-754 float32. There is no scaling or unit change.
- **oed_2 prefix trim:** 45 of the 48 Batch_oed_2 exports begin with a verbatim copy of the last ~22 h of the oed_1 cell previously on the same channel. Those 17,208 to 23,103 rows per file, 1,007,877 in total, are dropped. The trim is all-or-fatal:
  - the file has exactly one Cycle_Index reset, and it lands on 0;
  - the prefix equals the oed_1 tail row by row in DateTime and Current;
  - no other round may contain a reset.
- **Exclusions:**
  - two aborted oed_0 tests (CH17, CH27) that never completed a cycle;
  - the 46 Batch9 long-life validation CSVs (8.68 GB, up to 4 GB each; a different campaign stage);
  - all other columns, and the MAT/JSON struct files.

## Accepted output

| Round | Samples | Values per sample | Dropped prior-round rows |
|---|---:|---|---:|
| oed_0 | 46 | 87,327 to 107,367 | 0 |
| oed_1 | 46 | 85,093 to 90,894 | 0 |
| oed_2 | 48 | 86,573 to 128,954 | 1,007,877 (45 files) |
| oed_3 | 48 | 85,216 to 144,844 | 0 |

- Primary samples: 188
- Primary values: 17,090,152
- Primary bytes: 68,360,608
- Minimum sample: 85,093 values (oed_1)
- Median sample: 89,279.5 values
- Maximum sample: 144,844 values (oed_3_CH07)
- Value range: -4.658 to 8.853 A
- Zero share: at most 2.43% per sample
- Distinct values: at least 24,370 per sample
- Empty Current cells: 0
- Aggregate decoded SHA-256, samples concatenated in index order: `f20c3e0ef8efc1e9dc4bd29b73c0b59d5795222ca23698daeafceceaa572bd82`
- Strict v2: OK. No redundant, sibling-clone, fill or interleave flags. The nearest family is local `mendeley_sns_hvcm_ccl_pulse_waveforms_f32:mod_i_f32`: fdist 0.1994, d_bf 0.23, candidate best_bf 2.35 vs 2.97. The production gap is +0.23%.

## Judge checks

- **Gate:** `gate.py` passed with no warnings.
- **verify.sh:** I re-ran it myself and it ended VERIFY OK. All 188 samples were re-derived byte-exact by the independent parser, and the 276 same-channel sample pairs have disjoint DateTimes.
- **build.sh:** confirmed local-only, with no network calls. No credentials anywhere in the recipe.
- **Rights:** I fetched the live data.matr.io configuration endpoint. Its sha256 matches the pinned capture and it carries the CC BY 4 label. I read the mirror card and `BSEBENCH_SOURCE.json` in full.
- **Bytes:** decoded 6 samples spread across the rounds with `struct`.
  - Plateaus at 4.86 to 8.85 A (fast charge), about 1.100 A (1C), about -4.400 A (4C discharge), and exact 0.0 rests. No -0.0. Exponents are spread across 122 to 129.
  - All 17M printed strings pass the float32-print check. Random 8-digit decimals would fail it about 75% of the time, so float32 is the native width and not narrowed float64.
- **Channel 7:** it has more rows in every round because of extra event-triggered records (dt 0.0 to 0.1 s) on top of the same 5 s base cadence. This is instrument logging behaviour, not a regime change.
- **Duplicates:** a scan of every position for shared 6-value windows across samples found 0 pairs.
- **oed_2 trim:** the trimmed oed_2_CH20 begins with 181 rest zeros and then a 1C discharge ramp, the same fresh-test signature as untrimmed samples.
- **Scope:** `selection.tsv` plus `excluded.tsv` equals exactly the 190 Batch_oed_* CSVs in the mirror's `SHA256SUMS.txt`.
- **Novelty:**
  - `novelty.py --url` crashes on every URL with "Invalid IPv6 URL", caused by a malformed URL in an existing recipe; this is a tooling issue.
  - I searched by hand instead: matr.io, tri-attia, Attia and APR18650 appear in no datasets/ manifest, registry row or ledger row other than this candidate.
  - `--terms` finds only kollmeyer: the same mirror org, but a different dataset, terminal voltage, and f64.
  - `--type`, `--instrument` and `--archive` give 0 same type, 0 same instrument, and 1 same archive (kollmeyer).
  - The downstream corpus has no 32-bit battery current.
- **Novelty label:** I downgraded it from the card's `new_quantity` to `new_content_same_modality`, because the 64-bit borealis Digatron `cell_current_f64` already exists.
