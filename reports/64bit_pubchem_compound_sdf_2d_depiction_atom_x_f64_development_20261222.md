# PubChem Compound SDF 2-D depiction atom x coordinate float64 development

## Outcome

Accepted `pubchem_compound_sdf_2d_depiction_atom_x_f64` from the NCBI PubChem `Compound/CURRENT-Full/SDF` dump.

PubChem computes a canonical 2-D depiction for every standardized compound with OpenEye OEChem. The depiction is written as the V2000 molfile atom block of the record, z = 0. The family has one primary float64 series: the depiction x coordinate of every atom, explicit hydrogens included, in CID then atom order. There is one sample per evenly spaced 500,000-CID shard. Each sample holds the complete records of a pinned leading 8 MiB of the gzip shard.

Molecular coordinates already exist in the corpus: `pubchem3d_omega_conformer_atom_x_f64` (3-D OMEGA conformers in Å, same publisher and file format), `wwpdb_mmcif_atom_coords_f32` and `alexandria_pbe_crystal_fractional_coordinates_f64`. This family is therefore a **new quantity**, not a new modality, despite the card's claim. It is a 2-D drawing layout in bond-length units, from a different generation process: a hexagonal-lattice layout algorithm instead of force-field conformers.

Strict v2 verdict is OK: best_bf 12.81 (top op `zl.range_pack`) and gap_pct -1.52. The nearest family is `uci_wine_quality:wine_citric_acid` at fdist 0.357. The 3-D conformer family is not among the 10 nearest; its best_bf is 3.29, so d_bf ≈ 1.36. There are no redundant, sibling, fill or interleave warnings.

## Source and rights

- Source: `https://ftp.ncbi.nlm.nih.gov/pubchem/Compound/CURRENT-Full/SDF/`.
  - 359 `Compound_<lo>_<hi>.sdf.gz` shards of 500,000 CIDs each (25.7 MB to 1.3 GB), each with a published `.md5`.
  - All 359 shards are dated 2026-12-20, a full regeneration.
- Selection: 40 shards at index `round(i*358/39)`, i = 0..39 (`discover.sh`). They span CID 1 to 179.5M, i.e. the deposition history from 2004 to 2026.
  - Each shard contributes bytes 0..8,388,607: 335,544,320 bytes of download in total.
- Pins and fetch guards: `shards.tsv` pins each shard's published MD5, exact Content-Length and Last-Modified.
  - `download.sh` checks this identity before and after each fetch and sends `If-Range: <Last-Modified>` on every range request.
  - It rejects HTTP 200, so a mixed-version prefix is impossible. It writes `SHA256SUMS`, which build and verify re-check.
- License:
  - Evidence: the NCBI Fair Use Disclaimer in `Compound/README` and `CURRENT-Full/SDF/README-Compound-SDF`: "Therefore, NCBI itself places no restrictions on the use or distribution of the data contained therein." `download.sh` re-checks the sentence on every run.
  - Scope: the 2-D layout is computed by PubChem for the standardized compound, not submitted by depositors.
  - SPDX: `LicenseRef-NCBI-No-Restrictions`, the same as the accepted PubChem mass, qHTS and PubChem3D recipes.

## Shape and conversion

- Each record has:
  - a title CID line and an OEChem `…2D` program line;
  - a V2000 counts line;
  - `n` atom lines (`%10.4f` x/y/z, element, …);
  - bonds, `M  END`, the PubChem SD items and `$$$$`.
- Parsing:
  1. Decompress the truncated gzip with `zlib.decompressobj(31)` and decode as latin-1.
  2. Cut after the last `\n$$$$\n`.
  3. For each record, read `atoms = int(counts[0:3])`, then `x = float(line[0:10])` for each atom line.
  4. Write the values as little-endian IEEE-754 binary64 in CID then atom order.
- Validation: the parse asserts the title CID equals the `PUBCHEM_COMPOUND_CID` tag, strictly increasing in-range CIDs, the OEChem 2D header, the V2000 counts line, a `%10.4f` pattern for every coordinate, z = 0, complete bond blocks and `M  END`.
- Not emitted: y, z, CIDs, elements, bonds and SD items. This keeps one homogeneous component.
- Missing-value policy, the same in build and verify: V3000, zero-atom and failed-layout records (any |x| or |y| ≥ 1000) are skipped whole and counted. One such record occurred: CID 160500559, a Zr salt flung to x ≈ 70444 with the `99999.9999` overflow sentinel. Any other irregularity is fatal.
- Rule 8: one compound is about 48 atoms, below the 1,000-value median floor. The sample is the leading complete records of one published shard, following the per-CID-block bounded-prefix precedent of `pubchem_cid_monoisotopic_mass_f64`. The prefix is deterministic (first records in CID order) and not cherry-picked.
- Width: 4-decimal text parsed to float64, the standard molfile parse type and the same convention as PubChem3D. Only 1.0–4.5% of the stored values are exactly representable in float32.

## Accepted output

- Samples: 40. Compound records: 438,482, with 1 skipped.
- Primary values: 21,258,418. Primary bytes: 170,067,344.
- Values per sample: min 408,794, median 512,556.5, max 823,907.
- Records per shard: 2,554–22,140. Distinct values per sample: 13,517–189,969; 336,565 distinct values overall.
- Range: -4.949 to 703.446 overall, with 244 negative values (0.0011%). Most samples top out between 12 and 90.
- Repetition: the largest single-value share in any sample is 6.8% (3.732 in `Compound_114500001_115000000`). Motif values 2.0, 2.866, 3.7321, 4.5981 and 5.4641 each make up about 2–5%.
- Aggregate SHA-256 of the samples in index order: `0f8ae19db078ec3ab1fc67bd287b004333c7d0dfb847e4869330223ae813af0d`.

## Judge checks

- **Gate**: `gate.py` PASS with no warnings (21,258,418 values, 170,067,344 bytes, 40 samples, median 512,556.5, width 64).
- **Verify**: I ran `verify.sh` myself. It exited 0 in 49 s, with all 40 samples byte-identical to the independent re-derivation (gzip `read1` loop plus regex atom-line split). It also checked the index rows, stored-dtype min/max, the distinct and top-share floors, duplicates, the SHA256SUMS re-hash and the manifest totals.
- **Local only**: `build.sh` reads only `.data/downloads/<id>/` and the parser imports only the stdlib. The download log shows all 40 prefixes validated or cache-hit.
- **Own decode**: my parser in `/tmp/autocollect/<id>/` (chunked zlib, `$$$$` line split, regex coordinates) reproduced the samples for shards `000000001`, `073500001`, `114500001` and `165000001` byte for byte.
- **Byte scan of all 40 samples** (`array('d')` / `struct`):
  - no non-finite values;
  - no off-lattice values: every distinct value sits on the 1e-4 lattice;
  - binary64 exponent fields concentrated at 1023–1027 (values 1–32);
  - 40 distinct sample heads;
  - 2,747 values recur in at least 35 of the 40 samples. This is the ring-motif structure, not duplication.
- **Material sanity**:
  - Duplicate records: 1–8% of records repeat an earlier record's x sequence, a natural effect of stereo and isotope siblings sharing one 2-D layout.
  - Single export: every record's OEChem timestamp falls on 2026-12-20.
  - Maximum: 703.446 comes from one 982-atom record (CID 165001400) laid out as a long chain, inside the documented |x| < 1000 rule.
- **Rights**: I read both downloaded READMEs and confirmed the disclaimer sentence. No credentials in any script; no personal data.
- **Novelty**:
  - `--terms` finds CURRENT-Full, depiction and molfile only in this staging recipe; OEChem also matches the 3-D conformer family.
  - `--type`, `--instrument` and `--archive` each return 0.
  - `--url` crashes on another recipe's malformed URL, the known tooling bug. A manual grep of the manifests finds CURRENT-Full only here.
  - I relabelled novelty from the card's `new_modality` to `new_quantity`.
- **Open notes**:
  - Re-pinning: the PubChem README says CURRENT-Full is "updated daily" for changed shards, so the pins will go stale. `download.sh` then stops with a re-pin hint. After `discover.sh`, a changed live-shard count can shift which 40 shards are picked. The accepted PubChem3D and mass recipes carry the same re-pin risk.
  - Prefix checksums: no prefix SHA-256 is pinned in `shards.tsv` (the optional 5th column is empty). Integrity rests on the whole-shard MD5, size and Last-Modified identity plus If-Range.
  - Overstated wording: the README says y is a sibling clone of x, but y is centred near 0 while x starts near 2.0. y is not emitted, so the output is unaffected.
