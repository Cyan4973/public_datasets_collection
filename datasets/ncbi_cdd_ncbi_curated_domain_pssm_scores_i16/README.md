# NCBI CDD v3.22 NCBI-curated domain PSSM scores (int16)

Position-specific scoring matrices (PSSMs) of every NCBI-curated conserved
domain model (CDD "scope C": 21,372 `cdNNNNN` domain models plus 31 `sdNNNNN`
NCBI-curated structural-motif models) in the official preformatted
RPS-BLAST database of the NCBI Conserved Domain Database, release 3.22.
One sample = one domain model's complete score matrix, `model_length x 28`
little-endian int16 values in stored (column-major) order.

## Source and scope

- `https://ftp.ncbi.nlm.nih.gov/pub/mmdb/cdd/little_endian/Cdd_NCBI_LE.tar.gz`
  (567,444,864 B, Last-Modified 2026-10-27 17:10:24 GMT). The README of the
  CDD FTP site gives the scope of `Cdd_NCBI` as "C: NCBI-curated CD models
  (subset 1)". The externally sourced sets (Pfam, SMART, COG, KOG, PRK, TIGRFAM)
  are separate tarballs and are not fetched. The 5.6 GB `cdd.tar.gz` is not needed.
- `cddid.tbl.gz` (pinned by SHA-256): PSSM-Id / accession / length table, used
  only for cross-checks.
- `cdd.info`: release card ("cdd version 3.22 ... 21403 models curated by
  NCBI/CDD"), checked by content.

The archive holds contiguous volumes `Cdd_NCBI.00` ... `Cdd_NCBI.NN`. Each has
`aux, freq, loo, pdb, phr, pin, pos, pot, psq, ptf, pto, rps`; volume 00 holds
2,378 profiles. Only `.rps/.pin/.phr/.aux` are extracted.

## Format (confirmed on real bytes of Cdd_NCBI.00 during authoring)

- `.rps`: Int4 LE magic `0x1e17` (28-letter ncbistdaa alphabet), Int4
  `num_profiles`, Int4 `start_offsets[num_profiles+1]` in column units, then
  columns of 28 Int4 LE scores. The file size is exactly `header + offsets[-1]*112`.
- Each profile spans `model_length + 1` columns. The extra trailing column is
  an RPS-BLAST delimiter filled with `-32767`, which is dropped (a search-engine
  separator, not model content). In volume 00, `offsets[i+1]-offsets[i]-1`
  equals the `.aux` length for all 2,378 profiles.
- `.aux`: `BLOSUM62, 11, 1, ..., 100.0` (matrix, gap costs, scale 100), then
  `length K` per profile.
- `.pin`: BLAST db v5 protein index (title `CDD_NCBI.v3.22`), giving header
  offsets into `.phr` and per-profile consensus lengths.
- `.phr`: BER deflines. The title starts with the accession (`cd00001, ...`)
  and the seq-id is `gnl|CDD|<PSSM-Id>`. In volume 00, all 2,378 accessions,
  PSSM-Ids and lengths match `cddid.tbl`.

Scores are scaled log-odds (x100). Rows follow ncbistdaa
`-ABCDEFGHIKLMNPQRSTVWXYZU*OJ`. Slots `-`, `B`, `Z`, `U`, `O` and `J` carry
`BLAST_SCORE_MIN = INT2_MIN = -32768`. `X` is about -100 and `*` is -400. In
volume 00 the non-sentinel range is about -1000..+1335, and the sentinel share
is 21.3%.

## Conversion

The .rps container stores Int4, but RPS-BLAST scores live on the BLAST Int2
lattice (BLAST_SCORE_MIN = INT2_MIN). Every kept value is range-checked, and
any value outside [-32768, 32767] aborts the build (no clipping). Values are
written as int16 LE in stored order. Sentinels are native content and are
kept. Their per-slot and total share is written to
`filtered/<id>/ingest_stats.json`, and verify requires the share to stay
below 80%.

Consistency checks per profile: columns-1 = `.aux` length = `.pin` length =
`cddid` length; PSSM-Id = `cddid`; delimiter column present; accessions
unique. Accessions absent from `cddid.tbl` (if any) are kept, because they are
still part of the scope-C database, and listed in the stats.

## Scripts

- `download.sh`: fetches `cdd.info` (content check) and `cddid.tbl.gz` (size and
  SHA-256). For `Cdd_NCBI_LE.tar.gz` it checks HEAD Content-Length and
  Last-Modified, downloads resumably (`curl -C -`, stall-based abort), then
  checks size, `gzip -t`, and the tar structure (contiguous volumes, required
  members, RPS magic, .pin version). It records the observed SHA-256, since
  NCBI publishes none.
- `build.sh` (`scripts/cdd_rps.py build`): extracts the kept members, decodes,
  and writes `samples/<id>/<id>/<accession>.i16le`, `index/<id>/samples.jsonl`
  (with accession, PSSM-Id, shape, volume/ordinal, min/max, sentinel count and
  sha256) and `filtered/<id>/ingest_stats.json`.
- `verify.sh` (`scripts/cdd_rps.py verify`): re-streams the tarball and re-hashes
  members, then re-decodes every profile through an independent
  `struct.iter_unpack` and regex defline path. It compares samples
  byte-for-byte and checks the index fields, order, floors, the 1 GB cap,
  sentinel share, non-degeneracy, and the manifest totals.
- `python3 scripts/cdd_rps.py selftest`: builds and verifies a synthetic
  two-volume RPS database and checks that an out-of-range value is rejected.

## Realized scope (build 2026-12-22)

21,403 samples (21,372 `cd` + 31 `sd`, all present in `cddid.tbl` with matching
PSSM-Id and length), 9 volumes (2,378 profiles each, 2,379 in volume 01),
3,935,413 columns, 110,191,564 int16 values, 220,383,128 bytes. The smallest
sample is 616 values (22 columns) and the median is 3,976 values. The global
range is -32768..+1348, and the sentinel share is 21.40%. Per slot: `-` is
always -32768. B/Z/U/O/J are -32768 in 3,928,071 columns; the other 7,342
columns belong to 48 cd models (e.g. cd06665, cd09760, cd10212) whose stored
matrices carry real finite scores in those slots (B/Z near the D/N and E/Q
averages, U/O/J at the X-like value). This is preserved as stored: it is a
property of how those 48 models were built, not a decode artifact (it covers
every column of each affected model). verify.sh passes byte-for-byte, and gate.py
passes with no warnings.

## Expected scope (pre-build estimate)

From `cddid.tbl`: 21,372 `cd` models, 3,931,389 columns, about 110.1 M
values, about 220 MB int16, with a median of about 142 columns (about 3,976
values). `cdd.info` reports 21,403 NCBI-curated models, so the realized count
is fixed at build time and written to the manifest. The archive's alias file
`Cdd_NCBI.pal` lists 9 volumes (`Cdd_NCBI.00`..`08`), NSEQ 21,403 and LENGTH
3,935,413 columns, so the expected output is 21,403 samples and
3,935,413 x 28 x 2 = 220,383,128 bytes.

## License

NCBI data policy (https://www.ncbi.nlm.nih.gov/home/about/policies/):
"Information that is created by or for the US government on this site is
within the public domain." and "NCBI itself places no restrictions on the use
or distribution of the data contained therein." The cd models are curated by
NCBI staff. Cite: Wang J. et al., "The conserved domain database in 2023",
Nucleic Acids Res. 51(D1):D384-D388.
