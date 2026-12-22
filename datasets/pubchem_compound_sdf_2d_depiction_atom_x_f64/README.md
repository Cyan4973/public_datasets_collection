# PubChem Compound SDF 2-D depiction atom x coordinate (float64)

This recipe collects the **x coordinate of every atom** in PubChem's canonical **2-D structure
depiction**. These are the coordinates written in the V2000 molfile atom block of each
record in `Compound/CURRENT-Full/SDF`. Atoms are kept in CID order, then atom order. Each
sample comes from one of 40 evenly spaced 500,000-CID shards. It holds the complete records
in a pinned leading 8 MiB byte range of that shard's gzip file. The output is one
little-endian float64 sample per shard.

## Source

- Directory: `https://ftp.ncbi.nlm.nih.gov/pubchem/Compound/CURRENT-Full/SDF/`
  - 359 shards `Compound_<lo>_<hi>.sdf.gz` (CID ranges of 500,000), from 25.7 MB to 1.3 GB.
  - Each shard has a published `<shard>.md5`.
  - Records follow the MDL SD format. Line 1 is the CID. Line 2 is the program line
    `  -OEChem-MMDDYYHHmm2D`. Then come the V2000 counts line, the atom block
    (`%10.4f` x, y, z, element, ...), the bond block, `M  END`, the PubChem data items and `$$$$`.
- License: the Fair Use Disclaimer in `Compound/README` and `README-Compound-SDF` says:
  "NCBI itself places no restrictions on the use or distribution of the data
  contained therein." The caveat about submitter rights covers deposited data. The 2-D
  layout is computed by PubChem (OEChem) for the standardized compound; depositors do not
  supply it. `download.sh` re-checks the sentence in both READMEs.

**CURRENT-Full is a running dump.** PubChem rewrites a shard in place whenever one of its
records changes. All 359 shards were rewritten on 2026-12-20, and that is the state pinned
here. The `Monthly/` and `Weekly/` directories hold only small incremental subsets (a few
KB to tens of MB per shard). They are not a stable full-record alternative.
`shards.tsv` pins each shard's exact Content-Length, Last-Modified and published MD5.
`download.sh` checks this identity before and after each fetch, and every range request
carries `If-Range: <Last-Modified>`. A changed object therefore yields HTTP 200, which is
rejected, instead of a mixed-version prefix. If the identity no longer matches:

```bash
bash staging/pubchem_compound_sdf_2d_depiction_atom_x_f64/discover.sh   # re-pins shards.tsv
rm -f .data/downloads/pubchem_compound_sdf_2d_depiction_atom_x_f64/*.prefix.gz*
bash staging/pubchem_compound_sdf_2d_depiction_atom_x_f64/download.sh
```

`discover.sh` documents how the shard set was resolved. It reads the listing (359 shards),
takes the shards at index `round(i*358/39)` for i = 0..39, and reads only HEAD and `.md5`
metadata for each one.

## Scope and sample boundary

- **Shards:** 40 of the 359, spread evenly from `Compound_000000001_000500000` to
  `Compound_179000001_179500000`. Shards are ordered by CID and so by deposition era
  (2004 to 2026), so even spacing covers the whole history of the database.
- **Prefix:** bytes 0..8,388,607 of each gzip shard, 335.5 MB of download in total. A full
  shard would yield about 25M values (about 200 MB), so the 1 GB cap would allow only
  about 4 shards. A fixed leading range instead gives many shards of a size that clears
  the floor.
- **The prefix is deterministic, not cherry-picked.** It holds the first records of the
  shard in CID order. The build drops the partial record after the last `$$$$`, so every
  emitted atom block is complete.
- **Natural record kind:** a single compound has only about 30 to 190 atoms, below the
  1,000-value median floor. The sample is therefore the leading complete records of one
  published 500,000-CID shard, the same per-published-shard boundary accepted for
  `alexandria_pbe_crystal_fractional_coordinates_f64` (one sample per database shard) and
  `pubchem_cid_monoisotopic_mass_f64` (one sample per 500,000-CID block of a leading byte
  range).
- **Expected size,** from 128 KiB probes of all 40 shards: about 0.55M values per sample,
  in total about 22M values and about 175 MB. Large-molecule shards (160.5M, 165M, 179M)
  contribute about 2,400 records each and older shards about 10,000.

## Conversion

1. `zlib.decompressobj(31)` on the truncated gzip, latin-1 decode, cut after the last
   `\n$$$$\n`.
2. For each record, check that the title CID matches the `PUBCHEM_COMPOUND_CID` item and
   that CIDs strictly increase inside the shard range. Require the OEChem `2D` header and
   a `V2000` counts line. Read `atoms = int(counts[0:3])` and
   `bonds = int(counts[3:6])`. Counts above 99 run the two fields together, as in
   `108113`, which is why fields are taken by fixed column.
3. For each atom line, check the three `%10.4f` fields, then `x = float(line[0:10])`.
   **z must be 0.0000**, and z is asserted rather than emitted. y is not emitted. It is the
   same layout process on the other axis, so emitting it would only add a sibling clone.
4. Concatenate the x values and write them as `<d` to
   `samples/<id>/pubchem_2d_depiction_atom_x_f64/<shard stem>.bin`.

Records with a V3000 counts line or zero atoms are skipped and counted (at most 1% per
sample). None appeared in the probes. Records with a failed 2-D layout are also skipped
whole, never partially emitted. A failed layout is any atom with |x| >= 1000 or
|y| >= 1000. The first download hit one in shard 160500001: CID 160500559, a Zr
phosphonate salt. Its fragments were flung to x ~ 70444, and one atom carries the
`%10.4f` overflow sentinel 99999.9999. In that line the x and y columns run together
(`4.501012333.4004`), which is why verify splits atom lines on the four-decimal
pattern rather than on whitespace. Legitimate layouts in the probes stay below x = 153.
Any other irregularity is fatal.

## Material character

- Drawing units with a bond length of about 1. Ring geometry repeats offsets of 0.5 and
  0.866, so motif values recur within and across compounds: 4.5981, 2.866, 3.732,
  5.4641, 2.0 and 6.3301 are each about 2 to 3% of all values (realized over the
  whole build: 4.5981 3.29%, 2.866 3.08%, 3.732 3.02%, 2.0 2.77%, 5.4641 2.58%,
  6.3301 1.85%; 336,565 distinct values in 21,258,418). The largest single-value share
  in any built sample is 6.8% (3.732 in Compound_114500001), far below the 80% fill
  warning.
- The origin convention holds per shard (check-prefix requires at least 90% of records
  with minimum x in [0, 2.6]; heavy atoms start at 2.0 or 2.5369, explicit H go down to
  about 1.38). A few layouts do reach slightly negative x: 244 of 21,258,418 values
  (0.0011%), global minimum -4.949 (Compound_073500001). Global maximum is 703.446
  (Compound_165000001, a very large structure); most samples top out between 12 and 90.
- Newer CIDs depart from the clean hexagonal lattice more often (more distinct values
  per shard), but the engine, unit and 1e-4 tick are the same throughout.
- Width note: the text has at most about 7 significant digits. Float32 would also
  round-trip the 4-decimal text, so float64 here is the standard parse type of molfile
  readers, not extra source precision.

## Validation

- `download.sh` checks the license sentences and the listing, then for each shard: the
  identity before and after the fetch, HTTP 206 under If-Range, the exact prefix size,
  and `check-prefix`. That last step is the full build parser plus floors: at least
  1,000 records and 100k values, the origin convention, the negative share, the distinct
  count and the top share. It then writes `SHA256SUMS`. A 5th column in `shards.tsv`
  (prefix SHA-256) is enforced when present.
- `build.sh` runs a synthetic self-test (truncated gzip SDF, counts above 99) of both
  parsers, re-hashes the prefixes, and writes the samples, `samples.jsonl` and
  `ingest_stats.json`.
- `verify.sh` re-derives every sample independently: a gzip-module `read1` loop,
  a four-decimal pattern split of each atom line (tolerates run-together columns), the same failed-layout rule, and a check that no extra atom line follows the declared count. It
  byte-compares the result with the sample and rejects constant, duplicate, low-cardinality
  (< 1,000 distinct) or top-share > 50% samples. It also checks the index rows against the
  stored doubles and the manifest `sample_count` / `total_size_bytes`.

## Relation to other families

- `pubchem_cid_monoisotopic_mass_f64` uses the same database but a different file
  (Extras/CID-Mass) and a different quantity, a computed mass per compound.
- `pubchem3d_omega_conformer_atom_x_f64` (accepted) takes 3-D OMEGA conformer geometry
  from `Compound_3D`. That is a different process, with irregular, centred Å values,
  against the 1e-4 hexagonal-lattice motif values here. Strict v2 (build of 2026-12-22):
  it is not among this series' 10 nearest neighbours (nearest fdist 0.357, wine
  citric acid; clone threshold 0.15), and its depth-3 best bruteforce ratio is 3.29
  against 12.81 here (d_bf ~ 1.36 against a 0.05 threshold).
- `alexandria_pbe_crystal_fractional_coordinates_f64` (unit-cell fractions),
  `kicad_packages3d_step_cartesian_point_x_f64`, `nyu_abc_cad_step_cartesian_point_xyz_f64`,
  `wwpdb_mmcif_atom_coords_f32` (32-bit, Å), and the game/CAD vertex families are all
  coordinate material from other generation processes. None of them is among the 10
  nearest Strict v2 neighbours either. Strict v2 verdict: OK, with no fill warning
  (sampled mode share 0.048) and no interleave warning.
