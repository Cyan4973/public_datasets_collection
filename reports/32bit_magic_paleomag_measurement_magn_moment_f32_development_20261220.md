# MagIC paleomagnetic remanent magnetic moment float32 development

## Outcome

Accepted `magic_paleomag_measurement_magn_moment_f32` from the public MagIC (Magnetics Information Consortium) repository on EarthRef.org. This is the first paleomagnetic or rock-magnetic laboratory family in the corpus. Each sample is the remanence-step `measurements.magn_moment` column (Am^2, MagIC data model 3.0) of one published contribution, in native measurement-row order. The rows are specimens one after another, each with its NRM, AF or thermal demagnetization, or Thellier steps.

It took one repair cycle. The first judge pass found three problems the exact-hash dedup missed:
- specimen tables re-published under later references (16358, 19558, 16644);
- an export defect in 16965, where 631 rows each appear 17 times;
- 33 values in 19955 recorded in pAm^2 and never converted to Am^2.

All three are now handled by documented rules in both the builder and the independent verifier.

## Source and rights

- Contribution list: `https://api.earthref.org/v1/MagIC/search/contribution?n_max_rows=10000`. Snapshot of 2026-12-20: 7,088 contributions in 4,500 reference groups. The discovery snapshot is pinned at sha256 `380c519e…a19a7`.
- Zips: `https://api.earthref.org/v1/MagIC/download?id=<id>&only_latest=true`, anonymous.
- Pinning: 2,320 contribution ids, taking the newest upload per reference DOI.
  - 2,316 were validated (181,282,926 zip bytes).
  - 4 were unavailable: 13941 returned HTTP 204; 16277, 16798 and 19020 returned persistent 5xx errors.
  - Member sha256 values are recorded in `download_plan.tsv`.
- License: CC BY 4.0, checked per contribution.
  - Each pinned id's own DataCite DOI `10.7288/V4/MAGIC/<id>` declares `rightsIdentifier: cc-by-4.0`, with rightsUri the CC BY 4.0 legalcode and publisher Magnetics Information Consortium (MagIC).
  - Legacy DOIs with an empty rightsList (2,332) and contributions without a DOI are excluded.
  - `download.sh` re-checks rights against the live DataCite listing.

## Shape and conversion

- Parse the `measurements` block of `magic_contribution_<id>.txt`, locating columns by header name.
- Drop rows identical in every column to an earlier row of the same contribution. 16965 loses 10,096 such rows; 19996 loses 1.
- Keep remanence-step rows: LP-DIR\*, LP-PI\* or LP-NRM with no other LP- code, or zero-field and NRM LT- codes only.
- Drop non-positive, non-finite and over-10 Am^2 values (at most 1% of a contribution). This removes the 33 unconverted pAm^2 values of 19955.
- Require at least 99% of values with no more than 3 effective significant digits. Float64 reprs of 3-digit values are counted as 3 digits, and all 50,245 such tokens map to the same float32 as their 3-digit rounding.
- Require a median in [1e-13, 1e-1] Am^2 and at least 1,000 kept values.
- Emit exact duplicate value streams once, keeping the newest upload.
- Reject a contribution when at least 25% of its distinct 5-grams of stored float32 values already occur in larger kept contributions.
- Convert with `float(token)`, pack as little-endian binary32, and write one file per contribution.

Outcomes over 2,316 validated contributions:

| Outcome | Contributions |
|---|---|
| No magn_moment column | 2,029 |
| Under 1,000 values | 83 |
| Other precision regime | 105 |
| Signed values (20630) | 1 |
| Exact duplicates | 2 |
| Near-duplicates | 3 |
| Kept | 93 |

## Accepted output

- Primary samples: 93 (one per contribution)
- Primary values: 814,588
- Primary bytes: 3,258,352
- Minimum sample: 1,000 values (19237, all 1,000 of its source rows)
- Median sample: 6,786 values
- Maximum sample: 39,369 values (19996)
- Value range: 1.64e-16 to 0.397 Am^2; bulk 1e-10 to 1e-5
- Aggregate SHA-256 of samples, concatenated in sample_path order: `ecdbb7ed4eece572a183e1bd62009a23090aaaa5f7c9cde05b90b7328be695a9`
- Strict v2: OK. best_bf 2.876, top op `zl.tokenize_numeric_sorted`, gap -4.71%, nearest fdist 0.324 (`nd:h1__collection1._0.pt_j`), mode share 0.0064. No redundant series, sibling, fill or interleave flags.

## Judge checks

- `gate.py` passes with no warnings. I ran `verify.sh` myself: verify ok, 93 samples, 814,588 values, all 2,316 contributions re-derived by the independent csv/Decimal implementation and compared byte for byte.
- `build.sh` and both Python scripts use only local files; I found no network calls in them.
- **Bytes:** a stdlib `struct` scan showed all 814,588 values equal float32 of their 3-digit decimal.
  - Distinct fraction per sample is 0.08-0.81.
  - The largest mode share is 0.06 (19922). Its run of 601 identical values comes from timestamped LT-NO readings of 8 specimens taken about 48 s apart over about 23 h, which is genuine, not a defect.
- **Redundancy:** pairwise 6-gram containment between kept samples, exact and scale-invariant (mantissa plus exponent delta, to catch emu-vs-Am^2 rescaling), peaks at 3% scale-invariant and 0% exact.
  - Repeated 12-grams inside one sample stay at or below 2.3%, except 7.5% in 19922 (its stable readings).
  - The three re-published tables are rejected, and the `selection.tsv` and index counters match the README.
- **Rights:** all 93 kept DOIs show cc-by-4.0 in the saved DataCite listing. Live probes of 19922, 20995, 16415 and 19237 confirm it. No credentials in any script.
- **Novelty:** `novelty.py --terms` finds only this recipe. `--type/--instrument/--archive` returns 0/0/0. `--url` crashes on a malformed URL in an existing manifest (tool bug), so I grepped manually for earthref and 10.7288 and found no other recipe.
- **Caveat:** the output is small (3.26 MB) because the open 3-digit remanence population is small. It is the whole qualifying population, so it is accepted as such.
