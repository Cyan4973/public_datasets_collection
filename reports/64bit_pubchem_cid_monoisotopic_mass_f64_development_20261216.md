# PubChem compound monoisotopic mass float64 development

## Outcome

Accepted `pubchem_cid_monoisotopic_mass_f64`: the PubChem-computed monoisotopic mass of each live compound, in CID order. It comes from the `CID-Mass.gz` table of the PubChem Compound Monthly snapshot 2026-12-01. There is one little-endian float64 sample per complete 500,000-CID compound block.

This is the first PubChem material in the corpus and the first small-molecule computed-mass family. The nearest related quantity is the integer protein mass in `uniprot_protein_sizes` (u32). The ChEMBL molecular-property work is only a staging draft, and registry `chembl_molecules` is deferred.

## Source and rights

- Source: `https://ftp.ncbi.nlm.nih.gov/pubchem/Compound/Monthly/2026-12-01/Extras/CID-Mass.gz`
- Full object: 1,395,883,350 bytes, published MD5 `6936e32875695984c0fa2cf8d1b3f3a6`. Both are checked before any byte is fetched.
- Fetched: a leading byte-range prefix of 671,088,640 bytes (640 MiB) via HTTP 206. SHA-256 `d60049bb89a7a32e8cffa3062162f2f720aa00938240f78d25d69fbdd958d7ff`.
- Layout (README-Extras, SHA-256 pinned): `CID, tab, formula, tab, monoisotopic mass, tab, exact mass`.
- License: PubChem FTP README Fair Use Disclaimer, "NCBI itself places no restrictions on the use or distribution of the data contained therein." The submitter-IP caveat concerns deposited data; the monoisotopic mass is computed by PubChem from the standardized structure. Seven accepted NCBI recipes rest on the same basis. `download.sh` re-checks the sentence on every run.
- Retention risk: `Compound/Monthly` currently holds 2026-09-01, 2026-10-18, 2026-11-01 and 2026-12-01. The pinned snapshot will rotate out within months. `download.sh` then fails on HTTP 404 with a re-pin hint covering SNAPSHOT, the size/MD5 and the README-Extras and prefix hashes.

## Shape and conversion

- The atomic record is one compound, one 8-byte value. The material is a single-field table column.
- Samples are cut at PubChem's own 500,000-CID shard convention. The judge confirmed it against the `Compound/CURRENT-Full/SDF` listing: `Compound_000000001_000500000` … `Compound_179000001_179500000`.
- Blocks are never merged or re-split. A block is emitted only once a CID from a later block has been decoded, so the truncated final block is dropped.
- Blocks with fewer than 1,000 values are skipped and logged. Only `Compound_050000001_050500000` (57 values) was skipped.
- Column 3 is parsed with Python `float()` (correctly rounded IEEE binary64) and written little-endian.
- Not emitted: column 4 (exact mass, equal to column 3 in about 97% of rows), the formula and the CID.
- Missing-value policy, the same in build and verify: rows with an empty, unparsable, non-finite or non-positive mass are skipped and counted. None occurred. Malformed or non-increasing rows are fatal.
- A semantic download check requires that at least 98% of formula-checkable rows (CID % 31 == 0) agree with a mass recomputed from the formula within 1e-4 Da. Realized: 99.793% of 1,997,405 rows. The misses are isotope-labelled compounds.

## Accepted output

- Prefix rows decoded: 62,477,852 (last complete CID 103,059,537)
- Complete blocks: 206. Emitted: 205 (`Compound_000000001_000500000` .. `Compound_102500001_103000000`)
- Primary values: 62,418,336
- Primary bytes: 499,346,688
- Values per sample: minimum 11,021, median 383,728, maximum 498,541
- Value range: 1.0078250319 to 59,750.748 Da
- Skipped rows: 0
- Aggregate SHA-256 (over per-sample hashes): `47c1eedc7db3b7133a2d3f47d6fa2736ac480af7a6185e99bbf26af02edfa4e5`
- Strict v2: verdict OK. best_bf 3.463 (`zl.tokenize_numeric_sorted`), gap_pct +4.41. Nearest family `heasarc_nustar_mast_aspect_metrology_f64:mast_q_fbob_z_f64` at fdist 0.228 (d_bf 0.017, c_top3 0.143). No redundant, sibling, fill or interleave warnings.

## Judge checks

- `gate.py`: PASS, no warnings.
- `verify.sh`, re-run by the judge (about 56 s): verify=ok. Totals and aggregate hash match the manifest and the builder's build.
- Download log: published MD5, HEAD size, prefix SHA-256 and license sentence all validated. `build.sh` reads only the local prefix.
- Independent decode, judge's own zlib script in `/tmp/autocollect/`: block 0 has 444,828 rows and the sample equals column 3 exactly, not column 4. The first rows are chemically right (CID 1 C9H17NO4 203.11575802; CID 4 C3H9NO 75.068413911).
- Ten blocks sampled across the range: medians 283–426 Da, exact repeats 0.58–0.85, 0–13 float32-exact values per block (f64 is native), index min/max equal the stored values, no constant or degenerate block.
- Rights: read the downloaded PubChem README disclaimer, and checked that accepted NCBI recipes use the same basis.
- Novelty: `novelty.py --terms` found no accepted, registry or downstream PubChem or molecular-mass family. `--type/--instrument/--archive` returned 0 members. `novelty.py --url` crashes on a malformed URL in another recipe ("Invalid IPv6 URL"; tool bug to fix), so the host was grepped by hand: nothing accepted.
- Minor: a stale header comment in `download.sh` says "about 400 MB of float64 primary output"; the realized figure is 499 MB. Not material.
