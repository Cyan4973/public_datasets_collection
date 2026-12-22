# mdCATH MD trajectories: per-frame, per-residue DSSP codes (uint8)

This recipe collects the native one-byte DSSP secondary-structure codes of
all-atom protein molecular-dynamics trajectories from mdCATH (Mirarchi,
Giorgino and De Fabritiis, *Sci Data* 11, 1299, 2024). Each sample is the
complete `dssp` dataset of one trajectory: a `(numFrames, numResidues)`
matrix with one frame per ns, stored frame-major. Each cell holds one of
`' ' S T H G I E B`, kept unchanged as an ASCII byte.

| | |
|---|---|
| Source | <https://huggingface.co/datasets/compsciencelab/mdCATH> @ `5e3ed8aec62b689e01751db16275fdcdbc39e47f` |
| License | CC BY 4.0 (HF card `license: cc-by-4.0`; see License below) |
| Scope | 80 CATH domains × all 25 trajectories (320/348/379/413/450 K × replicas 0-4) |
| Samples | 2,000 trajectories, 75,426,558 codes = 75.4 MB uint8 |
| Sample size | 6,500-66,500 codes, median 38,500; 108-504 frames × 50-133 residues |
| Download | ~3.2 GB of HTTP byte ranges out of 32.2 GB of source files (never whole files) |

## Material

mdCATH ran ACEMD with the CHARMM22* force field and TIP3P water: NVT
production with a Langevin thermostat at five temperatures, five independent
replicas each, saving frames every 1 ns. The authors then computed the
8-state DSSP assignment of every protein residue in every frame. Their code,
`generator/builder/molAnalyzer.py` in github.com/compsciencelab/mdCATH, calls
`MetricSecondaryStructure(sel="protein", simplified=False)`. They stored the
result as a variable-length-string HDF5 dataset
`/<domain>/<T>/<replica>/dssp`.

Each sample is therefore a time-resolved symbol matrix. A frame differs from
the previous frame (lag = numResidues) in a fraction of its cells, and that
fraction grows with temperature. In an authoring probe of domain 1a02F00 at
450 K, about 48% of the cells changed between consecutive frames and 52% were
loop. Helices and strands fray, melt and re-form. The five temperatures are
run conditions of the same generation process: same force field, engine,
cadence and alphabet, with no change of unit or lattice. The build records
`temperature_K` and `replica` per sample, and `verify.sh` prints the loop
share and the frame-to-frame change fraction per temperature.

Nearest local family: `pdbredo_dssp_xray_large_protein_secondary_structure_codes_u8`.
It uses the same alphabet, but each of its samples is one static crystal
structure in chain order. Here each sample is a trajectory of an MD
simulation through time. The coordinates and forces in the same files are
not downloaded and not emitted.

## Selection

`discover.sh`, run at authoring time and using metadata only, lists `data/`
at the pinned revision (5,398 files). It keeps the 2,700 smallest files
(size ≤ 564,420,972 B, the median) and picks 80 evenly spaced, centred IDs:
index `floor((2i+1)·2700/160)`, i = 0..79, of the sorted IDs. The smaller
half is used so the ~3 GB range budget covers more distinct proteins. This
gives domains of 50-133 residues, 82 at the median. All 80 have every
temperature and replica group, and all 25 trajectories of each domain are
taken. `download.sh` re-derives the selection from the live tree listing and
checks each file's size, LFS sha256 and xet hash.

## How it is collected

HDF5 path walked: superblock v3 → root group → `/<domain>` (dense links:
fractal heap + v2 B-tree) → 5 temperature groups → 5 replica groups → the
`dssp` dataset header (dataspace, datatype, layout). The dssp storage is
contiguous: `frames × residues` references of 16 bytes each (u32 length,
u64 global-heap collection address, u32 object index). Each reference points
to a 1-byte object in a `GCOL` global heap collection.

1. `discover.sh` walks the metadata of each picked file over 16 KiB range
   GETs and verifies every lookup3 checksum. It pins the bytes it read as
   1,623 SHA-256-checked ranges in `meta_ranges.tsv` (2.46 MB), and the 25
   dssp extents per domain in `trajectories.tsv`.
2. `download.sh` re-validates the repo: revision, public and ungated, card
   license and tag. It re-lists the tree and checks that the selection rule
   reproduces `sources.tsv`. It then runs re-planned passes of range jobs, 6
   at a time through `scripts/fetch_job.sh`:
   - the pinned metadata ranges, sha256-checked;
   - the 2,000 reference extents, where every vlen length must be 1 and any
     other length stops the download;
   - the global-heap collections the references point to. Each unseen
     collection is first requested as `[addr, addr + 64 KiB)` minus bytes
     already held. Once its header is local, any remainder of its declared
     size is requested.

   Every response must be HTTP 206 with the exact `Content-Range` and length.
   The HF resolver redirect must carry the pinned `x-repo-commit` and the
   file's LFS sha256 as `x-linked-etag`. Finally every domain is re-walked
   from the local pieces only, and every trajectory is fully decoded.
3. `build.sh` runs both self-tests. It then re-walks the metadata strictly
   from the pinned ranges, checks the shapes against the `numFrames` and
   `numResidues` attributes, and decodes every reference. Length and object
   size must be 1, and the byte must be in `' HGIPEBTS'`. It writes
   `samples/<id>/mdcath_md_frame_residue_dssp_code_u8/<domain>_<T>K_r<rep>.u8`.
4. `verify.sh` re-derives every sample with its own heap decoder in
   `scripts/verify_samples.py`, sharing only the metadata walker and the pin
   loaders. It compares bytes and sha256, and checks the alphabet, index
   fields, duplicates, the pooled single-code share (< 0.8), the floors and
   the manifest totals.

The HDF5 reader `scripts/h5range.py` is pure standard library. It was taken
from the earlier mdCATH forces attempt, a port of the repo's `h5lite.py`
that reads through a sparse byte view. `scripts/selftest_h5range.py` covers
the HDF5 paths: OCHK continuation, dense links through direct and indirect
fractal-heap blocks with v2 B-trees, attributes, GCOL vlen strings, and
contiguous layout. `scripts/selftest_dssp.py` builds a synthetic file region
with a shared carry-over collection, a 2-D vlen dssp header, the references,
and an oversized collection. It checks byte-exact decoding, the range
planner (64 KiB first guess, remainder request, clipping at held bytes,
piece coalescing), and fatal rejection of length-2 strings, non-DSSP bytes,
missing objects, bad signatures and collections that are not local. During
authoring, the planner, the fetch worker and both decoders were also run
against two live trajectories of 1a02F00 (1.97 MB fetched, 42 bytes per
code). The two decoders agreed byte for byte.

## Realized build (2026-12-22)

- Download: 3,085,739,089 bytes of range pieces in 1,187 s.
- Build and verify: 2,000 samples, 0 excluded, 75,426,558 codes. The two
  independent decoders agree byte for byte.
- Pooled shares: loop ' ' 29.6%, H 20.3%, E 16.2%, T 14.7%, S 14.5%,
  G 3.4%, B 1.0%, I 0.3%. The mdCATH tool never emits P.
- Per temperature (loop share / mean frame-to-frame change fraction):

  | Temperature | Loop share | Frame change |
  |---|---|---|
  | 320 K | 0.236 | 0.171 |
  | 348 K | 0.247 | 0.201 |
  | 379 K | 0.275 | 0.248 |
  | 413 K | 0.320 | 0.319 |
  | 450 K | 0.402 | 0.421 |

  The per-sample loop share at 450 K is at most 0.539, so no fill warning
  applies.
- Largest single-code share in any sample: 0.744 (H, 4hwiB02 at 320 K). No
  sample is above 0.8.
- 133 trajectories have fewer than 440 frames (108-310) because mdCATH runs
  ended early. They are kept as stored.
- Breadth (`zlsim.py gate`): verdict STRONG, not redundant, no sibling,
  fill or interleave warnings. Nearest family is pdbredo DSSP (fdist 0.385,
  d_bf 0.115); fastq_phred_u8 is at fdist 0.558.

## Missing values

None. Every cell is one DSSP character, and `' '` is the genuine loop state.
Malformed references, heap objects or bytes are fatal everywhere.
Trajectories with fewer than 2 distinct codes would be excluded by build and
verify and listed in `filtered/<id>/build_stats.json`; none are expected.

## License

CC BY 4.0. The dataset card front matter at the pinned revision reads
`license: cc-by-4.0`, and the HF API reports `cardData.license` =
`cc-by-4.0` for a public, ungated repo. History: the card first said
`cc-by-nd-4.0` (July 2024). HF PR #1 (commit `751504fb`, 2024-08-22) was
opened by co-author T. Giorgino and merged by first author A. Mirarchi. It
changed the license to CC BY 4.0, which arXiv:2407.14794v2 also states. The
pinned revision (2024-11-30) is after that change.

## Citation

Mirarchi, A., Giorgino, T. and De Fabritiis, G. mdCATH: A Large-Scale MD
Dataset for Data-Driven Computational Biophysics. *Scientific Data* 11, 1299
(2024). <https://doi.org/10.1038/s41597-024-04140-z>. Dataset DOI
10.57967/hf/5055.
