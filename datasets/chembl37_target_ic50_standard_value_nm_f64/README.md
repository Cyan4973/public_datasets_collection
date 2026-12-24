# chembl37_target_ic50_standard_value_nm_f64

Literature-curated IC50 potencies from **ChEMBL release 37** (EMBL-EBI,
`ChEMBL_37`, released 2026-05-01), stored as little-endian IEEE-754 float64.
One sample per protein target: every activity of that target with
`standard_type = IC50`, `standard_relation = '='`, `standard_units = nM` and a
non-null `standard_value`, in `activity_id` order, minus rows ChEMBL itself
flags as invalid.

## Attribution and license (CC BY-SA 3.0 Unported)

ChEMBL data is licensed under the Creative Commons Attribution-ShareAlike 3.0
Unported license; the full text ships as `LICENSE` in the versioned release
directory <https://ftp.ebi.ac.uk/pub/databases/chembl/ChEMBLdb/releases/chembl_37/>
and `download.sh` pins it by size and SHA-256 (`f0c22ca3…a3ffba`). Derived
works must keep the attribution and be shared under the same license.

`REQUIRED.ATTRIBUTION` (also pinned) asks to cite:

> Mendez D, Gaulton A, Bento AP, Chambers J, De Veij M, Félix E, Magariños MP,
> Mosquera JF, Mutowo P, Nowotka M, Gordillo-Marañón M, Hunter F, Junco L,
> Mugumbate G, Rodriguez-Lopez M, Atkinson F, Bosc N, Radoux CJ, Segura-Cabrera
> A, Hersey A, Leach AR. ChEMBL: towards direct deposition of bioassay data.
> Nucleic Acids Res. 2019 47(D1):D930-D940. DOI: 10.1093/nar/gky1075

and to preserve ChEMBL IDs and show the release number. Here, each sample is
named by its `target_chembl_id`, every index row carries
`chembl_release = "ChEMBL_37"`, and the kept `activity_id`s for each sample
are written to `filtered/<id>/activity_ids/<target>.txt`.

## Source and access

- ChEMBL REST API, anonymous: `https://www.ebi.ac.uk/chembl/api/data/activity.json`
  with filters `target_chembl_id`, `standard_type=IC50`,
  `standard_relation=%3D`, `standard_units=nM`, `standard_value__isnull=false`,
  projection `only=activity_id,standard_value,data_validity_comment`,
  `order_by=activity_id`, `limit=1000`, `offset=k*1000`.
- `status.json` must report `ChEMBL_37` / `2026-05-01`. The check runs before
  and after the page loop, so a release change during the run aborts it.
- Target list: `scripts/targets.tsv` pins the **100 SINGLE PROTEIN targets
  with at least 3,000 such activities** (623,731 rows, 673 pages) and each
  target's expected `total_count`. `discover.sh` records how the list was
  resolved: a terms aggregation through the public ChEMBL interface
  Elasticsearch proxy, then a REST `total_count` check for every target (all
  agreed on 2026-12-23) and a `target.json` check that `target_type` is
  SINGLE PROTEIN. Organisms: 94 human, 3 HIV-1, 1 each of Electrophorus
  electricus (AChE), Equus caballus (BChE), SARS-CoV-2 (Mpro).
- The ≥3,000 threshold is the one the screener specified. A ≥1,000 threshold
  would give 324 targets (1,006,678 rows, 1,189 pages) of the same quantity,
  if more samples are wanted.

## Download validation (`download.sh`)

Each page goes to a `.part` file. `scripts/check_page.py` then checks it: the
pinned `total_count` (catches drift), `page_meta.offset`/`limit`, the exact row
count `min(1000, total-offset)`, strictly increasing integer `activity_id`, a
finite decimal `standard_value` string, and no unexpected keys. Only then is
the file renamed into place. curl uses `--fail --retry 10 --retry-delay 5
--retry-all-errors`, so an HTTP 500 is retried and then fails the run; it
never produces a short page. Each page is fetched at most 5 times before the
run fails. Re-runs skip pages that already validate, so an interrupted run
resumes. `scripts/check_downloads.py` then checks every target's row total,
the activity_id order across pages and activity_id uniqueness across targets,
and writes `download_summary.json` with per-target page SHA-256 values.
Expected volume is about 64 MB of JSON.

## Build (`build.sh`, local files only)

For each target in `targets.tsv` order (descending count), build concatenates
the pages in offset order and applies this policy:

- `data_validity_comment` = `Outside typical range` (8,478 rows at pin time,
  including `0.0` nM and >1e9 nM entries) or `Potential transcription error`
  (1,623 rows): **dropped**. The ChEMBL schema defines "Outside typical range"
  as a value outside ACTIVITY_STDS_LOOKUP normal_range_min/max.
- null comment or `Manually validated`: kept. Any other comment is fatal,
  because it signals drift.
- null `standard_value`, or an unflagged value that is ≤ 0 or non-finite:
  fatal. No such row existed at pin time. In the realized 100-target output,
  kept values span [0.01, 6.88e6] nM.

Each kept decimal string is parsed once with `float()`, which rounds correctly
to binary64, packed as `'<d'`, and written to
`samples/<id>/<id>/<target_chembl_id>.bin`. Index min/max are taken from the
stored doubles. Expected output at pin time: 100 samples, 613,630 values,
4,909,040 bytes.

## Verify (`verify.sh`)

`verify.sh` re-derives every sample from the pages with separate code and the
same policy, then compares bytes and the index fields (counts, sha256, min/max,
activity_id range), the activity_id sidecars, the sample directory contents
against the pinned list, the manifest `sample_count`/`total_size_bytes`, and
the floors. It rejects any sample with fewer than 1,000 values, fewer than 50
distinct values, constant values, or one value filling ≥ 50% of the sample.

## Homogeneity and width notes

- One quantity, one unit, one curation process: the standardized IC50 in nM,
  exact relation only. Ki, EC50, pIC50, % inhibition, censored values and
  other units are excluded by the query. Assay formats (biochemical or
  cell-based) are mixed within a target. Within each target, values come from
  many publications, and their round-number habits (10, 30, 100, 1000,
  10000 …) are part of the material.
- Width: about 72% of the realized values are integer nM, but the rest are
  non-dyadic decimals (0.45, 5.31, 0.03) that neither an integer type nor
  float32 represents exactly, and values reach 6.88e6. float64 is the faithful carrier of the
  source decimal NUMBER column. Reviewers may still read this as a partly
  widened family.
- Sample boundary: a target's complete IC50 set is a database grouping, not a
  published per-file record. Samples are neither concatenated nor split.
- Expected Strict v2 neighbours: rounded-decimal float64 families (e.g. HMDA
  closing costs). Values were not altered to influence the gate.
