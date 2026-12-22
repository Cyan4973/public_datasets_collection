# Petrobras 3W v1.1.1 real-well subsea TPT pressure (float32)

One float32 time series per real offshore-well instance of the Petrobras 3W
dataset 1.1.1: the subsea Christmas-tree pressure measured by the
temperature-and-pressure transducer (`P-TPT`, pascals), sampled at 1 Hz and
exported from the operator's plant historian.

## Source

- Repository: <https://github.com/petrobras/3W>, tag `v1.22.3`, which peels to
  commit `d0c412a39809f620a7eb268153f2c89bb537c807`. `dataset/dataset.ini` at
  that commit declares `DATASET = 1.1.1` and documents
  `P-TPT = Pressure at the TPT [Pa]`.
- Files: all 1,019 real instances `dataset/<class>/WELL-NNNNN_<YYYYMMDDhhmmss>.csv`
  (class 0 normal operation: 594; 1 abrupt BSW increase: 5; 2 spurious DHSV
  closure: 22; 3 severe slugging: 32; 4 flow instability: 344; 5 rapid
  productivity loss: 11; 6 quick PCK restriction: 6; 7 PCK scaling: 5; class 8
  has no real instances). 18 anonymized wells. 1,672,272,046 bytes in total.
- `SIMULATED_*` (OLGA simulations) and `DRAWN_*` (hand-drawn) instances are
  excluded because they come from a different generation process.
- `sources.tsv` pins every path with its byte size and git blob SHA-1 from the
  commit tree. `discover.sh` documents how the list was resolved. The GitHub
  REST API rate-limits anonymous calls, so the list comes from a blobless shallow
  git clone plus one HEAD request per file. Neither build nor download calls
  the API.

## License

CC BY 4.0 for the data files. From `README.md` at the pinned commit: "All the
code of this project is licensed under the Apache 2.0 License and all 3W
dataset data files (CSV files in the subdirectories of the dataset directory)
are licensed under the Creative Commons Attribution 4.0 International
License." `dataset/README.md` repeats the grant, and `dataset/LICENSE-CC-BY`
holds the full legal text. download.sh fetches these files and pins them by
SHA-256. Citation: Vargas et al. (2019), J. Petrol. Sci. Eng. 181, 106223,
doi:10.1016/j.petrol.2019.106223.

## Pipeline

- `download.sh`: fetches the 5 metadata files (SHA-256 pinned, with grep checks
  for the license sentence, the dataset version and the P-TPT unit line). It
  then fetches the 1,019 CSVs one by one from
  `raw.githubusercontent.com/petrobras/3W/<commit>/...`. Each fetch uses
  `curl -fL -C - --retry 10 --speed-limit 1024 --speed-time 120` into a `.part`
  file with no `--max-time`, and paces 0.2 s between fetches. Each CSV is
  checked for its exact size and the exact 10-column header
  `timestamp,P-PDG,P-TPT,T-TPT,P-MON-CKP,T-JUS-CKP,P-JUS-CKGL,T-JUS-CKGL,QGL,class`.
  A final pass checks the git blob SHA-1 of every file. Files with a bad hash
  are deleted, and a re-run resumes.
- `build.sh`: runs a synthetic self-test of both parsers, then
  `scripts/petrobras_tpt.py build` with `csv.reader`. The script finds the
  `P-TPT` column by name and asserts it follows `P-PDG`. It parses each token,
  rounds it to float32, and writes `<f` in row order. Output goes to
  `samples/<id>/tpt_pressure_pa_f32/class<C>__<instance>.bin`, plus
  `index/<id>/samples.jsonl`, `filtered/<id>/instance_audit.tsv` and
  `filtered/<id>/build_summary.json`.
- `verify.sh`: `scripts/petrobras_tpt.py verify` uses a separate parser
  (raw byte split) and a separate float32 path (`array('f')`, with the
  round-trip check written as `'%.6e' %`). It re-derives every instance's
  status and every sample's bytes, and checks:
  - the build audit, every index field, and the sha256 of each sample
  - min/max recomputed from the stored float32 values
  - no constant samples and no duplicate sample contents
  - the `overlap_duplicate` set, re-derived with its own per-well
    timestamp-owner map, and a pairwise check that no two kept samples of the
    same well share more than 50% of the shorter sample's timestamps
  - the median-length floor, the 1 GB cap, and the manifest's `sample_count`
    and `total_size_bytes`

## Missing-value and exactness policy

A real instance is excluded whole if its P-TPT column:

- has any empty cell,
- has a token that is not canonical `%.6e` text,
- has a value whose float32 does not print back to the identical `%.6e` token,
- is entirely zero,
- is one constant value (for example a shut-in or dead sensor).

Then, among the instances that pass that rule, same-well duplicated windows
are removed (`overlap_duplicate`). Some 3W event windows were exported again
as sub-windows of a longer window of the same well, with identical values.
Candidates are taken in descending `data_rows` order, with ties broken by
ascending `source_path`. A candidate is excluded whole when more than 50% of its
distinct row timestamps (column 0, exact text) are already covered by the
union of timestamps of instances kept earlier from the same well (filename
prefix `WELL-NNNNN`). Rows are never trimmed. build and verify implement the
rule separately: build uses `csv.reader` and set unions, verify uses a
byte-split parser and a timestamp-owner map.

Kept instances are emitted complete. No rows are dropped, trimmed or imputed,
and no sentinels are used.

Residual partial overlaps stay by design. They total 12,843 values (<0.1%):
- WELL-00004 class 6: consecutive windows share 469 s and 212 s.
- WELL-00017 class 5: consecutive windows share 9,034 s and 3,116 s.
- 12 pairs of consecutive windows share a single boundary second.

The published text has 7 significant digits. Probed values lie between 4.4e6
and 2.1e7 Pa. At those magnitudes every 7-digit token is an integer number of
pascals (a multiple of 1 Pa below 1e7, of 10 Pa above), and these integers are
exactly representable in float32 (spacing 1 Pa up to 2^24, then 2 Pa). The
round-trip rule is stricter than needed for this range. It matters only for
out-of-range values, for example around 1e10, where float32 spacing exceeds the
decimal unit. `build_summary.json` reports `values_exact_in_f32`, the number of
stored values exactly equal to their decimal token.

In the 14 whole probe instances (2026-12-21), 2 were excluded for missing
values: one had an entirely empty P-TPT column, the other had 16 empty cells out
of 17,776. The other 12 passed. All of them had canonical tokens, exact float32
values, and no zeros.

## Shape

- One sample per instance, from 3,586 to 46,542 values in the probes
  (typically about 7k to 18k). Expected total is about 14M values, about 56 MB.
- Within a sample, values are held for long runs (0 to 90% of steps repeat the
  previous value) or ramp linearly (interpolated). Magnitude varies between
  wells (about 4e6 to 2e7 Pa) but unit, sensor and lattice are the same.
- Strict v2 pre-check on 12 probe instances (2026-12-21) gave verdict
  **STRONG**. The nearest family is `nd:appl_pressmmhg` with fdist 0.31. Others
  are `fingrid_nordic_grid_frequency_10hz_f32` at fdist 0.33 and CTD pressure
  ADC counts at fdist 0.34. No clones.

## Realized build (2026-12-21)

- Download: 1,019 CSVs, 1,672,312,504 bytes under `.data/*/<id>` (735 s).
- 958 of 1,019 instances kept. 41 were excluded for missing values: 10 from
  WELL-00003 and 2 from WELL-00002 (class 0), 13 from WELL-00011 (class 2), 4
  from WELL-00014 (class 3), 9 from WELL-00004/00014 (class 4), 2 from class 5,
  and 1 from class 7. 17 were excluded as constant, all shut-in windows from
  WELL-00002, WELL-00006 and one from WELL-00015. No instance failed the
  canonical-token or float32 round-trip checks.
- 3 were excluded as `overlap_duplicate` (repair cycle 1, files already local):
  - `dataset/1/WELL-00006_20170731220432.csv`: 80,096 rows, 100% inside
    `WELL-00006_20170731180930`.
  - `dataset/5/WELL-00017_20140319020130.csv`: 32,311 rows, 86% inside
    `WELL-00017_20140319031616`.
  - `dataset/4/WELL-00002_20140126160008.csv`: 7,193 rows, 84% inside
    `WELL-00002_20140126161944`.
- Kept per class: 0: 569, 1: 4, 2: 9, 3: 28, 4: 331, 5: 7, 6: 6, 7: 4. There
  are 16 distinct wells.
- 13,292,838 float32 values, 53,171,352 bytes. Lengths range from 2,478 to
  115,143 values, with a median of 17,692. Stored values range from
  4,152,668 to 21,525,590 Pa. All 13,292,838 are exactly equal to their
  decimal token.
- Every sample has at least 112 distinct values (median 2,028). The median
  fraction of held steps is 8.7%. Ten samples hold the previous value in more
  than 95% of steps; they are kept as published.
- `gate.py` passes with one warning: "every scanned float value is integral".
  This is a consequence of the source format, not of a widened integer code.
  The values are physical pressures in Pa, published as `%.6e` text. At
  4e6 to 2.2e7 Pa, 7 significant digits resolve to 1 Pa (or 10 Pa above
  1e7). float32 is kept because it is the published representation.
- Strict v2 on the full 961-sample output, before the overlap rule, gave
  verdict STRONG. The nearest family is
  `nd:appl_pressmmhg` (fdist 0.338, d_bf 0.76), followed by CTD temperature
  ADC counts (0.436). There are no clones. best_bf is 38.2, while the
  production model reaches a geomean of 21.3 (gap -24.7%).
