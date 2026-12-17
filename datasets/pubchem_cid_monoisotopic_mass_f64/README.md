# PubChem compound monoisotopic mass, per 500k-CID block (float64)

PubChem-computed **monoisotopic mass** (Da) of every live compound, in CID
order, from `CID-Mass.gz` of the PubChem Compound Monthly snapshot
**2026-12-01**. One little-endian float64 sample per complete
500,000-CID compound block (`Compound_000000001_000500000`, ...), the same
block convention PubChem uses for its `Compound/CURRENT-Full/SDF` shards.

## Source

- `https://ftp.ncbi.nlm.nih.gov/pubchem/Compound/Monthly/2026-12-01/Extras/CID-Mass.gz`
  - full object: 1,395,883,350 bytes, MD5 `6936e32875695984c0fa2cf8d1b3f3a6`
    (published `CID-Mass.gz.md5`), Last-Modified 2026-12-01 10:01:48 GMT
  - layout (README-Extras): `CID, tab, formula, tab, monoisotopic mass, tab, exact mass`
    on each line, sorted by CID
- License: PubChem FTP README, Fair Use Disclaimer: "NCBI itself places no
  restrictions on the use or distribution of the data contained therein."
  The caveat about submitter rights concerns deposited data. Monoisotopic mass is
  computed by PubChem from the standardized structure, not deposited.

**Retention warning.** `Compound/Monthly` keeps only a few snapshots
(2026-09-01, 2026-10-18, 2026-11-01 and 2026-12-01 when this recipe was written).
2026-12-01 will rotate out within months. `download.sh` then fails with
HTTP 404 and prints a re-pin hint. Re-pinning means updating `SNAPSHOT`, the full
size/MD5, the README-Extras hash and the prefix hash. The realized block
set will change slightly, because CIDs are deprecated and added over time.

## Bounded scope

The whole column (about 105M compounds × 8 B ≈ 840 MB) sits close to the 1 GB cap,
and about 100 MB per family is plenty downstream. The recipe therefore downloads only a
**pinned leading byte-range prefix of 640 MiB** (bytes 0..671,088,639) of the
gzip member. That is about half the file, and it needs no full-source fetch. The
build decodes the truncated gzip stream with `zlib` and only uses complete lines.
It emits block *b* only if a CID from a later block was decoded, which proves
the block is complete. The truncated final block is dropped.

**Realized scope (2026-12-16 build):**

- The prefix holds 62,477,852 complete rows, up to CID 103,059,537.
- 206 blocks are complete. One of them, `Compound_050000001_050500000`, holds only
  57 live CIDs, so it is skipped.
- **205 samples are emitted**, `Compound_000000001_000500000` .. `Compound_102500001_103000000`:
  62,418,336 values and **499,346,688 bytes**.
- Values per block: median 383,728, min 11,021, max 498,541.
- No row had an empty, unparsable or non-positive mass.
- The formula check agrees for 99.79% of the 1,997,405 checked rows.

## Payload validation (download.sh)

- the published MD5 file lists the pinned MD5, and HEAD gives the pinned full size
  (identity of the object the prefix is cut from)
- README-Extras SHA-256 is pinned. The FTP README disclaimer sentence is checked.
- range responses must be HTTP 206 (an ignored Range aborts). Resume works by
  re-requesting from the current length.
- the prefix is gzip. Its first row is `1  C9H17NO4  203.11575802  203.11575802`. Every
  complete row has 4 tab fields with strictly increasing integer CIDs.
- semantic check: for rows with CID % 31 == 0 whose formula uses only
  H C N O S P F Cl Br I Si B Se Na K, the monoisotopic mass recomputed from the
  formula must agree within 1e-4 Da for at least 98% of rows. On a 32 MB probe
  the agreement was 99.93%. The disagreements are isotope-labelled compounds
  (e.g. deuterated), whose formula does not show the isotope.
- at least 50 complete blocks
- prefix SHA-256 pinned in `download.sh`:
  `d60049bb89a7a32e8cffa3062162f2f720aa00938240f78d25d69fbdd958d7ff`

## Conversion

`float(column 3)` gives IEEE-754 binary64 (correctly rounded), written
little-endian in CID order to
`samples/pubchem_cid_monoisotopic_mass_f64/pubchem_monoisotopic_mass_da_f64/Compound_<a>_<b>.bin`.
Not emitted:

- column 4, exact mass: it equals column 3 in about 97% of rows (a sibling clone)
- the formula (text)
- the CID (an opaque identifier)

Missing-value policy (the same in build and verify): rows with an empty,
unparsable, non-finite or non-positive mass are skipped and counted per block.
Malformed rows are fatal. Blocks with fewer than 1,000 values (sparse CID
ranges) are skipped and logged, so they cannot drag the median.
Index min/max are computed from the stored float64.

## Natural record argument

One compound has one mass, so the atomic record (8 bytes) is far below any floor. The
material is a single-field table column. Following the case law on table
columns (`reports/protocol_case_law.md`, "Single-Sample Families"), this
recipe produces multi-MB single-field samples cut at PubChem's own documented
compound-range boundary: 500,000 CIDs, the `Compound_XXXXXXXXX_YYYYYYYYY` shard
naming of the official SDF/ASN/XML dumps. No small natural records are
concatenated: there are no per-compound files to preserve, and blocks
are never merged or re-split. Value counts per block vary with CID gaps.

## Character of the data

- Values run from 1.00783 Da (H) to 59,750.748 Da. Block medians are about 270–410 Da.
- They are printed with 3–10 decimals (about 11 significant digits). They are genuine f64:
  only about 0.002–0.004% are float32-exact.
- Overall, 73.8% of values repeat exactly within their block, because isomers share
  a formula. The share is 0.66 in early blocks and up to 0.94 in some vendor-library
  ranges.
  The values form a lattice of element-mass combinations.
- Later CID ranges skew toward larger synthetic and vendor molecules. The unit,
  computation and precision stay the same.

Strict v2 gate on the full 205-sample build: verdict `OK`, with no sibling,
fill or interleave warnings. best_bf is 3.463 (top op `zl.tokenize_numeric_sorted`)
and gap_pct is +4.41.

- Nearest family: `heasarc_nustar_mast_aspect_metrology_f64:mast_q_fbob_z_f64`,
  fdist 0.228 against a 0.15 threshold. d_bf 0.017 is inside the clone bound,
  but c_top3 0.143 is outside its 0.10 bound.
- Next: the `sensorless_drive_diagnosis_uci` features, fdist about 0.24 with d_bf about 1.0.
- An earlier 6-block probe put `hmda2023_lender_credits_f64` nearest, at fdist 0.243.

## Scripts

- `download.sh`: pinned prefix and provenance files, with validation
- `build.sh`: `scripts/pubchem_mass.py build`, which writes samples, `index/.../samples.jsonl`
  and `filtered/.../ingest_stats.json`
- `verify.sh`: `scripts/pubchem_mass.py verify`. It re-decodes the prefix with an
  independent loop, compares every sample byte-for-byte, and checks the index
  metadata, SHA-256, min/max, distinct counts, CID bookkeeping, the leading-block
  contiguity, floors, the 1 GB cap and the manifest totals.

Logs: `.data/logs/pubchem_cid_monoisotopic_mass_f64/{download,build,verify}.latest.log`.
