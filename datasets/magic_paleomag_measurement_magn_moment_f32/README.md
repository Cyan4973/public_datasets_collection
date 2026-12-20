# MagIC paleomagnetic remanent magnetic moment measurements (float32)

Step-wise laboratory remanence measurements from the MagIC database
(Magnetics Information Consortium, EarthRef.org): the column
`measurements.magn_moment` (Am^2, MagIC data model 3.0). This is the total
remanent moment of a rock specimen measured by a cryogenic or spinner
magnetometer after each NRM, alternating-field or thermal demagnetization
step, or each Thellier-type paleointensity step. Each public contribution
(one published study) becomes one little-endian float32 sample, in native
measurement-row order: specimens one after another, each with its own step
sequence.

## Source and license

- The contribution list comes from
  `https://api.earthref.org/v1/MagIC/search/contribution?n_max_rows=10000`
  (snapshot of 2026-12-20: 7,088 contributions). Zips come from
  `https://api.earthref.org/v1/MagIC/download?id=<id>&only_latest=true`.
  Both are anonymous and documented in `https://api.earthref.org/v1/openapi.yaml`.
- License: every contribution has a DataCite DOI `10.7288/V4/MAGIC/<id>`.
  Only contributions whose **own** DOI declares
  `rightsIdentifier: cc-by-4.0` ("Creative Commons Attribution 4.0
  International") are pinned. Of the 6,124 MagIC DOIs, 2,332 legacy ones
  carry an empty rightsList. Those are dropped, and so are contributions
  that have no DOI. `download.sh` re-checks the rights from the live DataCite
  listing.
- Versions: MagIC gives every re-upload of a paper a new contribution id,
  and that new upload duplicates the measurement table. `scripts/discover.py`
  groups the contributions by reference DOI and keeps the newest upload of
  each group. This gives 4,500 groups, of which 2,320 are cc-by-4.0
  (`sources.tsv`). `discover.sh` documents the resolution. It is not part of
  the acceptance path.
- Endpoint quirks found while probing:
  - `download?id=X` without `only_latest` returns every version that shares
    X's reference.
  - The endpoint ignores Range requests.
  - Each zip embeds its request time, so zip hashes differ on every request.
    The sha256 of the extracted member `<id>/magic_contribution_<id>.txt` is
    stable, so `download.sh` records it in `download_plan.tsv`.
  - The search API `version` field (a per-reference upload counter) and the
    `version` printed inside the file disagree for some ids (for example
    20231: 6 vs 1). Only the id is enforced.

## Selection (per contribution)

1. Parse the `measurements` block of the MagIC text format (`tab delimited\t<table>`,
   header row, rows, `>>>>>>>>>>`). Columns are found by header name, because
   column order varies between contributions.
2. Drop identical duplicate rows: a row whose cells are identical in every
   column to an earlier row of the same contribution is an export defect and
   is dropped (first occurrence kept, counted as `duplicate_rows`). Rows that
   differ in any column (e.g. repeated LT-NO readings of 19922 with distinct
   measurement names and sequence numbers) stay.
3. Keep remanence-step rows only. `method_codes` is a colon-separated list. A
   row is kept when it has at least one LP-DIR\*, LP-PI\* or LP-NRM code and no
   other LP- code. A row with no LP- code is kept only when all of its LT-
   codes are zero-field demagnetization or NRM steps (LT-NO, LT-AF-Z\*,
   LT-T-Z\*, LT-LT-Z, LT-M-Z\*). Rows from hysteresis, FORC, backfield,
   IRM/ARM/TRM acquisition, anisotropy, susceptibility and the remaining
   experiment types are dropped.
4. Skip empty `magn_moment` cells.
5. Sign and plausibility check: values that are non-positive, non-finite or
   greater than 10 Am^2 are dropped; the contribution is rejected when these
   are more than 1% of its values. 10 Am^2 is above the saturation moment
   of a 10 cm^3 pure-magnetite specimen (about 4.8 Am^2), so larger values
   are source unit errors (unconverted pAm^2); the bound removes exactly the
   33 such rows of 19955 (11,700 to 989,000 "Am^2").
6. Precision regime: the labs print different numbers of significant
   digits. The probe found pmagpy-style output with 3 digits (trailing zeros
   stripped, e.g. `3.3e-05`), exporters with 4, 5-7 or 12-13 digits, and
   float64 reprs with 16-17 digits. Many of the float64 reprs are binary
   arithmetic noise on a 3-digit value (`3.3400000000000004e-05`). So the
   rule uses **effective** significant digits: the smallest d such that
   rounding the value to d digits moves it by at most 1e-12 relative. A
   contribution must have at least 99% of its values with no more than 3
   effective digits. Its remaining rows with more digits are dropped. In the
   realized output, every one of the 50,245 noisy-repr tokens maps to the
   same float32 as its 3-digit rounding (checked during the build session),
   so the emitted stream is a single 3-digit regime. Contributions in the 4,
   5-7 or 12-13 digit regimes are rejected (105 contributions), not mixed in.
7. Unit sanity: the median must lie in [1e-13, 1e-1] Am^2. Keep the
   contribution only if at least 1,000 values remain.
8. Exact duplicate value streams are emitted once. The newest upload wins.
9. Near-duplicates: some later references re-publish an earlier specimen
   table. Qualifying contributions are visited by descending kept-value
   count (ties: newest upload first). A contribution is rejected
   (`near_duplicate_of_<id>`) when at least 25% of its distinct 5-grams of
   consecutive stored float32 values (uint32 bit patterns) already occur in
   the contributions kept so far.

`filtered/<id>/selection.tsv` records the outcome of every contribution, and
`build_summary.json` totals the outcomes.

## Realized scope (build of 2026-12-20)

- 2,316 validated contributions. Only 359 carry a `measurements` table at all,
  and 287 have a `magn_moment` column. Most cc-by-4.0 contributions hold
  site/location-level results only.
- Outcomes: no magn_moment column 2,029; under 1,000 remanence values 83;
  other precision regime 105; signed values 1; exact duplicates 2
  (16897 = 17125, 20259 = 20958); near-duplicates 3 (16358: 0.998 of its
  5-grams in 16301; 19558: 0.979 in 19557; 16644: 0.479 in 20958);
  **kept 93**. Among kept contributions the highest containment in earlier
  kept ones is 0.012.
- Identical duplicate rows: 16965 repeats 631 rows 17 times (10,096 rows
  dropped, 16,426 -> 6,330 values); 19996 drops 1. Rejected contributions
  also had some (e.g. 17130, 29,740), recorded in `selection.tsv`.
- 93 samples, 814,588 values, 3,258,352 bytes. Values per sample: min 1,000,
  median 6,786, max 39,369.
- The output is small (3.26 MB) because the open population is small. It is the
  whole 3-digit remanence population of the cc-by-4.0 MagIC contributions.
- The 33 unconverted pAm^2 values of 19955 are removed by the 10 Am^2
  plausibility bound (a source unit error). Remaining native outliers are
  kept as printed: 19557 has 421 values below 1e-13 Am^2 (min 1.64e-16), and
  17131/19658/19987 have values of 0.1-0.4 Am^2 (output max 0.397). Each
  contribution's median passes the unit check.

## Outputs

- `samples/magic_paleomag_measurement_magn_moment_f32/magn_moment/magic_<id>.f32`
- `index/magic_paleomag_measurement_magn_moment_f32/samples.jsonl`. Each row
  includes the contribution id, the DOI, the reference, the source member
  sha256, the row accounting, and min/max computed from the stored float32
  values.

## Scripts

- `download.sh`: fetches the DataCite rights listing and the pinned zips (3
  parallel, resumable per contribution). It validates each zip with
  `scripts/check_zip.py`. Up to 2% of pinned ids may be unavailable or lose
  their license; those are skipped and logged in `rejected.tsv`. This includes
  HTTP 204 (not public) and ids whose zip request keeps returning 5xx through
  a ~7.5 min backoff (16277, 16798 and 19020 returned 502/504/503 on every
  attempt on 2026-12-20). Network-level curl failures still abort the run so
  it can be resumed.
- `build.sh` → `scripts/magic_moment.py`.
- `verify.sh` → `scripts/verify_magic_moment.py`. It re-derives everything
  with an independent parser (csv over the block, Decimal digit count) and
  reads the selection parameters from `manifest.toml`, with its own csv-based row dedup and byte-window n-gram containment. It compares the
  samples byte for byte and rejects degenerate, duplicate or non-positive
  samples.
