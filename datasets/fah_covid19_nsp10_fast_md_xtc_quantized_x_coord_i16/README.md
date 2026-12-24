# Folding@home SARS-CoV-2 nsp10 FAST MD trajectories: XTC fixed-point X coordinates (int16)

Status: staging draft (autocollect builder).

## Source

- AWS Open Data: "Foldingathome COVID-19 Datasets", bucket
  `fah-public-data-covid19-cryptic-pockets` (us-east-2, anonymous HTTPS),
  prefix `SARS-CoV-2/nsp10/FAST_simulations/`.
- Exactly 60 objects `trj_gen{000..005}_kid{000..009}.xtc`, 857,137,680 bytes,
  LastModified 2020-10-09. Key, size and S3 ETag of each object are pinned in
  `sources.tsv`. The ETags are 2-part multipart MD5s with 8 MiB parts, and
  `download.sh` recomputes them locally.
- The Bowman lab (WUSTL) generated these with FAST adaptive sampling on
  Folding@home. The MolSSI COVID hub describes them as "SARS-CoV-2 nsp10 dataset:
  A 6.1 ms dataset ... in search of cryptic pockets". This prefix holds the
  FAST stage: 6 generations x 10 kids.

## License

The CC0 license is stated in the AWS Open Data Registry entry
(`awslabs/open-data-registry/datasets/foldingathome-covid19.yaml`,
`License: "[CC0](https://creativecommons.org/share-your-work/public-domain/cc0/)"`).
That entry lists `arn:aws:s3:::fah-public-data-covid19-cryptic-pockets` as
a resource. The bucket has no per-object license file.

## What is emitted

One primary series, `nsp10_fast_xtc_x_lattice_i16`, with one sample per
trajectory file (60 samples).

- Every file contains 2,001 frames: steps 0 to 10,000,000 in strides of 5,000,
  which is 20 ps per frame and 40 ns in total. Each frame has 1,866 atoms. XTC
  precision is 1000, so the lattice spacing is 0.001 nm.
- Each sample is int16 little-endian, frame-major, with atoms in native index
  order: 2,001 x 1,866 = 3,733,866 values (7,467,732 bytes).
- A value is the integer that XTC actually stores, `round(x_nm * 1000)`,
  rebuilt from `minint` plus the bit-packed offset or run-length delta. It is
  never divided by the precision.
  In the probe file `trj_gen000_kid000` the values span 2876..8383 with 5,065
  distinct values.
- Y and Z are the same quantity on the same lattice. As statistically
  equivalent siblings they are deliberately not emitted.
- Total output: 60 samples, 448,063,920 bytes, 224,031,960 values.

## Decoder

`scripts/xtc_decode.py` is a pure-stdlib port of the GROMACS/xdrfile
`xdrfile_decompress_coord_float` routine. It covers the magicints table,
sizeofint(s), the MSB-first receivebits, and receiveints with its mixed-radix
little-endian byte chunks. It also handles the run-length small deltas, the
first-pair interchange, the persistent `run` when the flag bit is 0, and the
adaptive smallidx.

`scripts/xtc_selftest.py` round-trips synthetic frames through an independent
Python port of the compressor. The frames cover runs, swaps, unchanged-run
flags, smallidx moving up and down, and the large-integer path where a range
exceeds 0xFFFFFF. It also checks that corruption is detected. Both `build.sh`
and `verify.sh` run it first.

Strict per-frame checks (all fatal):

- magic is 1995, natoms = lsize = 1866, and precision is 1000.0
- step = 5000·i and time = 20·i ps
- the payload consumes exactly the declared byte count, with zero padding bits
- every integer is within the frame's [minint, maxint]
- each file has exactly 2,001 frames
- every X value fits in int16, and values are never clamped

On real data, decoding takes about 4.5 s per file. Build and verify run 16
worker processes.

## Scripts

- `download.sh`: validates the live ListObjectsV2 against `sources.tsv`, then
  fetches each object with `curl -fL -C -` and stall limits. For each file it
  checks the size, the multipart ETag, the first frame header, and the final
  frame header (step 10,000,000, which must end exactly at EOF). It writes
  `downloads/<id>/sha256.tsv`.
- `build.sh`: runs the self-test, decodes all 60 files, and writes the samples,
  `index/<id>/samples.jsonl` and `filtered/<id>/ingest_stats.json`.
- `verify.sh`: runs the self-test, then checks:
  - every source is re-decoded and byte-compared against its sample, frame by
    frame, and the SHA-256s and index fields match
  - the manifest `sample_count` and `total_size_bytes` match the output
  - the median distance between consecutive atoms is 100-250 lattice units
  - no sample is constant, frozen across frames, or a duplicate

## Novelty / breadth

- No local or downstream family holds MD trajectory coordinates at 16 bits.
  The nearest typed relative is `figshare_rmd17_trajectories_f64`, which holds
  64-bit DFT-MD float coordinates of small molecules.
- An early Strict v2 probe used 4 partial samples of ~300 frames each and
  returned verdict OK, not redundant. The nearest family was the Ouster OS1
  ambient/NIR u16 family at fdist 0.22, with d_bf 0.14 and c_top3 0.15.
- The best depth-3 operation was `zl.delta_int`, with a ratio of about 1.79.

## Caveats

- This is one protein system and one simulation protocol, so the material is
  homogeneous by design rather than broad.
- The same bucket holds other proteins, which would be separate families if
  ever collected.
- Kids of the same FAST generation start from related seed structures. The
  trajectories are distinct simulations, not duplicates (verify checks that
  no two samples share a SHA-256).
