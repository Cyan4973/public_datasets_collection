# PubChem BioAssay NCGC qHTS primary screens: per-concentration percent activity (float64)

One coherent material: the **normalized percent activity** that NCGC (NIH
Chemical Genomics Center, now NCATS) published for each tested concentration
of each compound in 1536-well quantitative high-throughput screening (qHTS)
titrations of the MLSMR library. One sample = one PubChem BioAssay AID data
table (`<AID>.csv.gz`), with every non-empty `Activity at <conc> uM` cell in
published row order, then column order (increasing concentration), stored as
little-endian IEEE-754 float64.

- 30 pinned AIDs (`aids.tsv`), 2009-2013 depositions, 300,904-424,003
  substances each, 6-26 concentration columns (union of the plates'
  titration ladders; a compound fills 4-8 of them).
- Scale (realized build 2026-12-22, repair 1): 30 samples, 52,631,186
  values, 421,049,488 bytes of float64; 1,216,309-2,312,179 values per AID
  (median about 1.82 M).
- Values: signed percent of control. About 0 for inactives, toward -100 for full
  inhibitors, positive for activators. Artifact rows reach +-thousands
  (e.g. -8834.43 .. 6661.3 in AID 720709). The recipe does not clip; see
  the exact-zero caveat below.

## Source and rights

- Data: `https://ftp.ncbi.nlm.nih.gov/pubchem/Bioassay/CSV/Data/<range>.zip`,
  member `<range>/<AID>.csv.gz`. Members are fetched by HTTP byte range. The
  range zips themselves (40-950 MB) are never downloaded.
- Metadata: PUG REST `assay/aid/<AIDs>/summary/JSON` and `/description/JSON`.
- License: PubChem FTP README, Fair Use Disclaimer, "NCBI itself places no
  restrictions on the use or distribution of the data contained therein".
  The submitter-rights caveat does not bite here, because every pinned AID has
  SourceName `NCGC` (checked on every download). NCGC is an NIH intramural
  centre, so its depositions are US Government works (17 USC 105). This is the
  same rights basis as the accepted `pubchem_cid_monoisotopic_mass_f64`. There
  is no CC grant.

## AID selection (by checks, not by names)

Done at author time (2026-12-22). `discover.sh` / `scripts/discover.py`
reproduce it:

1. NCGC AIDs (`sourceall/NCGC/aids`): 1,868, of which 1,853 have
   summaries; 143 have `SIDCountAll >= 300,000` (full-library screens; this
   excludes Tox21 10K and confirmatory panels).
2. PUG description: `project_category == 2` (mlpcn, the MLSMR-library
   screens). At least 6 result columns named exactly `Activity at <conc> uM`,
   all with unit percent, type float and a dose-response id. No prefixed
   variants allowed (excludes multi-readout AIDs such as 2685 `Fed-`, 493014
   `CBG-`, 540253 `CFP-preread-`, 624202, 504891). 71 AIDs pass.
3. First 400 KB of each member: at least 3 values per data row (excludes
   624178, 652025, 652105) and at least 80% of tokens with 1 <= |x| < 10
   written with 4 decimals. The latter excludes 4-significant-digit tables such
   as AID 485290 ('1.235', '0.6173'). Also excluded: byte-identical
   depositions (2289 carries the same activity data as 2288; the first is
   kept). 64 AIDs qualify.
4. **Every second qualifying AID in ascending AID order** was pinned (32). This
   spreads the selection across 2009-2013 and splits most twin campaigns
   (e.g. 686970/686971, 720579/720580), while staying far under the 1 GB cap.
   One pair stays: 720707 (EPAC1 agonist mode) and 720709 (EPAC1 antagonist
   mode) screen the same 364,940 substances. They are separate runs: joined
   on PUBCHEM_SID, only 0.19% of the paired cells are equal and the
   correlation is -0.02 (|x| < 200), so neither is a transform of the other.
5. **Exact-zero share <= 5% on the full member** (added in repair 1). Two of
   the 32 pinned AIDs were removed and not replaced: 720579 (17.57% of values
   exactly 0.0; count(0<x<1)/count(-1<x<0) = 0.37) and 743266 (38.41%;
   ratio 0.12). In both, the depositor censored one side of the distribution
   to exactly 0, which is a different generation regime. Removing 743266 also
   drops its zip (0743001_0744000.zip), so the 2019 deposition is gone.
   This check needs the whole member, because the 400 KB discovery prefix
   holds only the top of the activity-sorted rows. It is therefore enforced
   at download (`validate`), build, and verify time, not in `discover.py`.
   The 5% bound lies in the gap between the largest retained share (588855,
   3.29%) and the excluded ones (17.6%, 38.4%).

## Pipeline

`download.sh`:

1. README checks. PUG metadata check: SourceName NCGC, SIDCountAll equal
   to the pinned value, project category, and column definitions equal to the
   pinned column count.
2. Per range zip (12 of them), a suffix Range GET of the last 256 KiB,
   then a central-directory parse (no zip64; the tail is enlarged automatically
   if the directory is longer). Offsets are **re-derived on every run**
   because PubChem regenerates the zips. Each pinned member's CRC32 and size
   must match `aids.tsv`, or the run fails with a re-pin hint.
3. Per AID: a Range GET of the local header, then a resumable Range GET of
   exactly the compressed member bytes. Raw inflate (wbits -15) with a
   CRC32 and size check gives `<AID>.csv.gz` (the inner gzip, kept as is).
4. `scripts/qhts.py validate` does a full parse and semantic checks:
   - header layout; `Activity at` columns exact, contiguous, and strictly
     increasing in concentration;
   - `RESULT_UNIT` = PERCENT and `RESULT_TYPE` = FLOAT for them;
   - PUBCHEM_RESULT_TAG increasing, and no row wider than the header;
   - at least 300,000 data rows and at least 3 values per row;
   - 4-decimal share in [1,10) at least 0.80, and e-notation or >4-decimal
     tokens at most 0.5%;
   - at least 10,000 distinct values;
   - exact-0.0 share at most 5% (rejects one-sided zero censoring).

`build.sh` re-parses each local member with the same checks, keeps data
rows only (RESULT_* descriptor rows skipped), and writes the non-empty
`Activity at` cells as float64 LE to
`samples/<id>/qhts_percent_activity_f64/AID<aid>.bin`. The index rows carry
min/max computed from the stored values, plus the AID, CRC32, row counts,
blank cells skipped, exact-zero count, concentration span, distinct count
and SHA-256.

`verify.sh` re-checks the member CRC32 and independently re-derives every
sample: a whole-member gunzip, then `csv.DictReader` with columns addressed
by name and sorted by concentration. It then compares bytes, row and column
counts, min/max and distinct counts, and checks finiteness, structural
minimums, floors and the manifest totals. It recounts exact zeros from the
stored float64 values, matches them against the index and enforces the same
<= 5% bound. It also rejects any two AIDs with
the same value multiset (duplicate depositions).

## Missing-value policy

Blank `Activity at` cells are skipped. They are concentrations of another
plate ladder in the union column set, or points not reported. They are
counted per sample (`blank_cells_skipped`), and build and verify skip them
the same way. Non-numeric or non-finite tokens are fatal. There is no
imputation.

## Format notes

The NCGC pipeline rounds to 4 decimals, and PubChem prints at most 6
significant digits, so |x| >= 100 shows 3 decimals and |x| >= 1000 shows 2.
Values with magnitude below 1e-4 appear in e-notation (`2.03e-06`). They are
parsed as published, at about 0.002-0.1% of tokens. A 4-decimal decimal
lattice is not float32-exact, so float64 is the native width.

## Known caveats

- Exact zeros: the recipe itself does no clipping, but the NCGC pipeline
  emits an exact-0.0 point mass that is kept as published. Shares per
  retained AID: median about 0.25%, maximum 3.29% (588855). Several AIDs sit
  near 1.6-2.6% (485367, 504339, 504648, 504832, 652104, 686970), and a
  few are at about 0 (2100: 5 zeros in 1.2 M; 588456: 10). The share does
  not follow deposition year cleanly (2010's 485367 is at 1.97%, 2011's 588591
  at 0.001%). Where present, these shares run hundreds to about 10,000 times
  above the 4-decimal-lattice expectation, but the distribution is otherwise
  near-symmetric around 0. This is unlike the one-sided censoring of the two
  excluded AIDs. Per-sample counts are recorded as `exact_zero_count`.

- Rows are sorted by PubChem activity score, so the actives come first and
  statistics drift along each sample. This is the native published order.
- The row-major layout interleaves the concentrations within each
  compound's dose-response curve. All cells are the same quantity and unit on
  one axis (concentration), like a short spectrum per compound. Columns are
  not separate quantities.
- The extraction ratio is about 0.5-0.8x of the member bytes (SMILES and other
  text dominate; 0.49x for AID 720709, 0.78x for AID 2551), but the absolute
  kept volume is large.
- Early Strict v2 run (author time, 3 AIDs: 2551, 504648, 720709): verdict
  OK. The nearest family by features is `globalcmt_catalog_f64`
  (fdist 0.045), but compression differs (d_bf 0.36). best_bf 2.95x,
  production gap +2.0%.
