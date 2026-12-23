# wwPDB NMR NEF NOE distance upper limits (0.01-A calibrated regime), float64

Per-restraint NOE distance upper bounds (Angstrom) from the wwPDB combined NMR
data files in NEF (`<id>_nmr-data.nef.gz`, products of the wwPDB NMR restraint
remediation). One sample per PDB NMR entry. Only calibrated NOE upper-bound
lists on a 0.01-A decimal lattice (CYANA, XPLOR-NIH/CNS, AMBER and other
formats) are kept: about 200-350 distinct values per
entry, with a pile-up at the 5.5/6.0 A calibration ceiling.

- Source: <https://files.wwpdb.org/pub/pdb/data/structures/divided/nmr_chemical_shifts/>
- License: CC0 1.0. The wwPDB usage policy
  (<https://www.wwpdb.org/about/usage-policies>) says: "Data files contained
  in the PDB archive are available under the CC0 1.0 Universal (CC0 1.0)
  Public Domain Dedication."
- Quantity: `_nef_distance_restraint.upper_limit` of each restraint in
  `_nef_distance_restraint_list` saveframes with `restraint_origin = noe`.
- Width: float64. The values are 2-decimal text; only multiples of 0.25 (2-22%
  of kept values) are float32-exact.

## Files

| File | Purpose |
|---|---|
| `discover.sh`, `scripts/parse_listings.py` | Crawl the 927 single-line HTML directory listings (href regex, not line splitting) and write `file_list.tsv`. Not part of the acceptance path. |
| `file_list.tsv` | Pinned list of 4,708 `<id>_nmr-data.nef.gz` files (crawled 2026-12-23): pdb_id, subdirectory, URL, listing timestamp, listed size. |
| `download.sh`, `scripts/fetch_one.sh` | Fetch every pinned file (6 parallel curl jobs, retries, stall-based speed limit, no `--max-time`). Each file must pass `gzip -t`, and its first 8 KB must contain a STAR `data_` header and a `_nef_*.sf_category` tag (some wwPDB files, e.g. 7l98, have no `_nef_nmr_meta_data` saveframe). Per-file sha256 goes to `download_status.tsv`. Withdrawn files (HTTP 403/404/410) are tolerated up to 2%. Re-runs reuse validated files. |
| `build.sh`, `scripts/nef_build.py` | Stdlib STAR/NEF parser plus the regime filter; writes samples, index, stats and the exclusion log. |
| `verify.sh`, `scripts/nef_verify.py` | Independent regex-based STAR reader. Re-derives every entry and checks sample bytes, index, source hashes, floors and manifest totals. |

## Selection

1. Saveframes are tracked. `restraint_origin` is read from the
   `_nef_distance_restraint_list` saveframe, with quoted values handled
   (`'metal coordination'`), and compared case-insensitively. Only `noe` is
   kept; hbond, disulfide_bond, metal coordination, undefined and `.` are
   skipped.
2. Loop columns are mapped by tag name. The first row per `restraint_id` is
   kept in stored order, because the extra rows of ambiguous restraints repeat
   the same bound. Bounds of `.` or `?` are skipped.
3. List-level lattice test: every token must have at most 2 decimals, at least
   one token must have exactly 2, and fewer than 25% of values may be
   float32-exact. This drops XPLOR-style class bins, 1-decimal classes,
   ARIA-style 3-decimal lists and 10-digit full-precision lists.
4. Re-deposited versions are skipped (list-level overlap rule). An entry's
   lattice lists are processed in stored order. For each one, the set of
   atom-pair keys is computed: sorted ((chain_code_1, sequence_code_1,
   atom_name_1), (chain_code_2, sequence_code_2, atom_name_2)), with the bound
   left out. If a list of the entry has already been kept and at least 50% of
   this list's pair keys are already in the union of earlier kept lists' keys,
   the whole list is skipped. It is logged as `skip_redundant_version` with
   its `pair_overlap`, and its keys are not added to the union. This removes
   repeated uploads of one list whose bounds changed slightly (7d2o had 19
   versions) and AMBER/BIOSYM/ROSETTA re-deposits of a CYANA list.
5. Kept lists are concatenated in stored order. A restraint whose
   (atom pair, bound) already appeared in an earlier kept list of the same
   entry is dropped.
6. Entry gate: at least 500 restraints, at least 50 distinct values, entry
   float32-exact share below 25%, no single value at 80% or more (ceiling
   fill), all values within 1.5-15 A.
7. Duplicate samples: entries are processed in `pdb_id` order. An entry whose
   final float64 payload is byte-identical (same sha256) to an already-kept
   entry is excluded as `duplicate_sample_of:<pdb_id>`. This hit 2m17 (=2lgd),
   2mbm (=2mbl) and 2n75 (=2n3z). verify.sh mirrors this rule and fails if any
   two index rows share `sample_sha256`.
8. Values are packed as `float(token)` into `'<d'`, one `.bin` per entry.

Every excluded entry and list is logged with its reason in
`filtered/<id>/excluded_entries.jsonl`. `ingest_stats.json` summarises the
reasons, the redundant-version and duplicate counters, and the format labels
of the kept lists (from `sf_framecode`: CYANA, XPLOR-NIH/CNS, AMBER, ...).

## Caveats

- The regime is defined by the value lattice, not by the deposition software.
  The kept lists' framecodes show CYANA most often. XPLOR-NIH/CNS- and
  AMBER-format lists with 2-decimal calibrated bounds are also kept; these are
  typically CYANA/CALIBA-calibrated bounds converted to another format. All of
  them share the same unit, lattice and calibration process.
- Realized build (2026-12-23, all 4,708 pinned files downloaded): 1,392
  entries kept, 2,336,102 values, 18,688,816 bytes; per-entry median 1,492
  values (500-8,784). 3,316 entries were excluded: 2,319 have no NOE list on
  the 0.01-A lattice, 714 have fewer than 500 restraints, 143 have no distance
  lists, 109 have no noe lists, 17 have fewer than 50 distinct values, 11 fall
  outside the range check, and 3 are byte-identical duplicates of an earlier
  entry. No entry hit the 80% ceiling-fill check. The largest single-value
  share in any kept entry is 58%; the median is 5%.
- Redundant versions: 43 lists in 25 entries were skipped as
  `skip_redundant_version` (64,284 restraints, counted before the entry gate).
  8 of those entries are kept (7d2o 14,487 -> 2,464 values, 9u9x, 9wps, 8kcq,
  9wpr, 2vb5, 6d74, and 5w8y, whose CYANA list exactly duplicated its
  XPLOR-NIH list, so its count stays at 693); the others were already below 500
  restraints or failed another gate. 2m9v dropped from 526 to 283 values and is
  now excluded. Only 11 kept entries still concatenate more than one list.
- Exact (pair, bound) cross-list dedup: after the overlap rule it drops only
  57 restraints in 2 entries (8wls 56, 5mvb 1). Before the overlap rule existed,
  it dropped 39,777 duplicates in 11 entries. An earlier draft of this README
  said 0, which was wrong.
- Kept lists' framecodes, counted per entry: CYANA 742, XPLOR-NIH 568,
  AMBER 48, CNS 18, others 17 (ROSETTA, BIOSYM, SYBYL and generic labels).
  Per-entry distinct values: median 274 (decile range 212-334). Float32-exact
  share: median 8%, 90th percentile 16%, never above 25%. Values span
  1.51-11.91 A.
- The listings have no checksums. Source identity is pinned per file by the
  sha256 that `download.sh` records, and build and verify enforce it.
