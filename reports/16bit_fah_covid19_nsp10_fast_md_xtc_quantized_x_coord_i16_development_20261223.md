# Folding@home nsp10 FAST MD XTC fixed-point X coordinate int16 development

## Outcome

Accepted `fah_covid19_nsp10_fast_md_xtc_quantized_x_coord_i16`, which holds the per-atom X coordinates of every Folding@home SARS-CoV-2 nsp10 FAST adaptive-sampling MD trajectory. Each value is the integer that GROMACS XTC actually stores on its 0.001 nm compression lattice.

This is the first molecular-dynamics coordinate family at 16 bits, locally or downstream. The closest existing material is:
- `figshare_rmd17_coordinates_f64`: DFT-MD float64 coordinates of small molecules, at 64 bits.
- `wwpdb_mmcif_atom_coords_f32`: static structures.
- `hf_mdcath_md_trajectory_dssp_secondary_structure_codes_u8`: MD-derived categorical codes, not coordinates.

The novelty is new content in a known modality, from a new source and in a native fixed-point representation.

## Source and rights

- Source: the AWS Open Data bucket `fah-public-data-covid19-cryptic-pockets` (us-east-2, anonymous HTTPS, not requester-pays), prefix `SARS-CoV-2/nsp10/FAST_simulations/`.
- Objects: exactly 60 files, `trj_gen000..005_kid000..009.xtc`, totalling 857,137,680 bytes (14,256,508–14,307,736 each, LastModified 2020-10-09).
- Pinning: key, size and 2-part multipart S3 ETag of every object are pinned in `sources.tsv`. `download.sh` re-validates the live listing and recomputes each ETag locally.
- License: CC0. The AWS Open Data Registry entry `foldingathome-covid19.yaml` (ManagedBy: Folding@home) declares `License: CC0` and lists `arn:aws:s3:::fah-public-data-covid19-cryptic-pockets` among its resources. The bucket has no per-object license file.
- Producer: Bowman lab, WUSTL, as documented on the MolSSI COVID hub ("SARS-CoV-2 nsp10 dataset: a 6.1 ms dataset … in search of cryptic pockets").

## Shape and conversion

- **Natural record:** one FAST trajectory file, which is one continuous protein-only GROMACS run. It has 2,001 frames at a 20 ps stride (steps 0..10,000,000, 40 ns) and 1,866 atoms per frame.
- **Decoder:** a pure-stdlib port of `xdrfile_decompress_coord_float` that returns the integer lattice coordinates (minint plus mixed-radix offset, or run-length small deltas) and never divides by the precision. It covers the first-pair interchange, the persistent run and the adaptive smallidx.
- **Fatal checks, frame by frame:**
  - magic 1995, natoms = lsize = 1866, precision 1000.0
  - step and time strides
  - exact byte-count consumption with zero padding
  - every value inside [minint, maxint]
  - exactly 2,001 frames
  - int16 fit, with no clamping
- **Emitted:** component 0 (X) only, as int16 little-endian, frame-major, in native atom order. Y and Z are the same quantity on the same lattice and are dropped as symmetric siblings.
- **Not applied:** no re-centring, no re-wrapping, no tiling.

## Accepted output

- Source trajectories validated: 60 (all of the prefix)
- Primary series: `nsp10_fast_xtc_x_lattice_i16`
- Primary samples: 60
- Values per sample: 3,733,866 (2,001 × 1,866)
- Bytes per sample: 7,467,732
- Primary values: 224,031,960
- Primary bytes: 448,063,920
- Global value range: 2,456..8,811 (0.001 nm units)
- Distinct values per sample: about 5.0k–5.4k
- Aggregate decoded SHA-256 (samples concatenated in index order): `0a52714ff702da6107371be68d2fad129df177411542f9b33d08102e42660eed`
- Strict v2: OK. best_bf 1.79 (`zl.delta_int`), transformer gap 0.0%. The nearest family is local `nasa_pds_msl_chemcam_libs_edr_spectra_u16` at fdist 0.235, d_bf 0.24, c_top3 0.24. There are no redundant series, sibling clones, fill warnings or interleave warnings.

## Judge checks

- **Gate:** `gate.py` PASS with no warnings.
- **verify.sh:** I re-ran it and it succeeded in about 19 s. The self-test passed (30 synthetic frames covering 2,344 runs/swaps, smallidx up 751 and down 582, flag0 5,910, and 5 large-int frames). Every source was re-decoded and byte-compared to its sample. Source SHA-256s, index fields and manifest totals all matched.
- **Decoder review against the GROMACS reference:**
  - MSB-first `decodebits`, and `decodeints` byte chunks with strict `> 8`
  - output order of the first-pair swap (small atom, then large atom)
  - smallidx/smaller/smallnum update
- **Independent decoder check:** for all 2,001 frames of 3 files, the decoded per-frame min and max equal the stored `minint`/`maxint` exactly on x, y and z. The compressor sets those from the true extrema, so a desynchronised decoder could not pass.
- **Byte inspection with `struct`/`array`:**
  - Consecutive-frame deltas: IQR about −46..80, 1% tails about ±290, and no jumps over 1,000 (no PBC teleports).
  - Atom-to-atom deltas: IQR about ±77.
  - Consecutive-atom distances: median 177.5 lattice units, minimum about 92 (an X–H bond).
  - The top mode's share is 0.0004.
- **Near-duplicates:** the 10 gen000 kids share frame 0, and so do gen002_kid000 and gen003_kid000, which is expected FAST seeding. From frame 1 on they diverge (mean absolute difference 114–318 lattice units, under 0.3% identical values), and no seed frame reappears inside another trajectory. They are distinct simulations.
- **Rights:** I fetched the registry yaml myself and confirmed that CC0 and the exact bucket ARN are both in it. The scripts contain no credentials, and there is no personal data.
- **Novelty:**
  - `novelty.py --terms` and `--type/--instrument/--archive` found no matches.
  - `--url` crashes on an unrelated existing recipe URL (a tool bug), so I grepped all manifests, the registry and the ledger by hand: no other use of the fah bucket.
  - Downstream, `training_data/numeric_datasets/*bit` and `transformer/source_data` contain MD coordinates only at 64 bits (rMD17).
- **Volume:** the whole natural population (60 of 60) was taken, at 448 MB, under the 1 GB cap. The 857 MB download versus 448 MB kept is reasonable for a bit-packed format of which one of three components is kept.
- **Minor note:** the builder's summary quotes 857,178,983 source bytes. The pinned and downloaded total is 857,137,680, which matches the manifest.
