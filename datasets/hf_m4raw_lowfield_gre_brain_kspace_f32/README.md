# M4Raw Brain v1.6: 0.3 T four-coil GRE raw k-space (complex64 as interleaved re/im float32)

Raw multicoil MRI k-space from the M4Raw low-field brain dataset (Lyu et al.,
*Scientific Data* 10:264, 2023). The source is the authors' Hugging Face
repository `mylyu/M4Raw_brain`, pinned at revision
`46cb84455c0d6653b3b4afe27d56b10fbd4cd424`. Its H5 files are byte-identical to
Zenodo record 8056074. The data is the complex receive-coil signal in the
spatial-frequency domain, before any image reconstruction.

- **Sample**: one GRE acquisition of one participant. It is the complete
  `kspace` dataset, `[18 slice, 4 coil, 256 FE, 256 PE]` complex64, written
  unchanged in C order as interleaved (re, im) little-endian IEEE binary32.
  That is 9,437,184 values, or 37,748,736 bytes, per sample.
- **Scope**: 24 samples, 905,969,664 bytes. The download is about 329.5 MB of
  H5 plus about 0.8 MB of metadata.
- **License**: CC BY 4.0. The dataset card declares `license: cc-by-4.0`, and
  `LICENSE` holds the full Attribution 4.0 legal code. Both are fetched at
  the pinned revision and checked by `download.sh`.

## Selection (`scripts/selection.py`, pinned in `sources.tsv`)

1. Sequence GRE, repetition 1. That gives 183 rows, one per participant
   (repetition 2 is a repeat scan of the same subject). GRE is the only
   contrast that acquires all 256 PE lines. T1w, T2w and FLAIR acquire only
   195-198 lines and leave zero-filled PE rows, so they are not used.
2. **Phase-corrected regime only** (`bytes > 12,800,000`). The upstream README
   states that the k-space was "corrected for image off-centering by phase
   modulation". Probes of 31 GRE01 files found two distinct byte regimes:
   - 85/183 files have a non-zero correction. Each PE line is multiplied by
     a phase, so the nonzero values are rotated, full-mantissa floats (about
     94% non-integral). These files are 13.07-14.24 MB.
   - 98/183 files have no correction. Every value is an exact small integer
     (scanner ADC counts, |x| ≤ ~4,000). That is a 16-bit quantity in a
     float container, with dead low mantissa bytes. These files are
     12.22-12.61 MB.

   The two regimes compress very differently, so only the first is
   collected. File size is just the pre-download proxy. `build.py` and
   `verify.py` check the regime on content (≥ 50% of nonzero values
   non-integral) and fail otherwise.
3. Take the first 24 in `acquisitions.tsv` order, staying under the 1 GB cap.

## Decode (`scripts/m4raw_h5.py`, pure standard library)

The reader handles this HDF5 structure:

- superblock v0 and a symbol-table root group (`ismrmrd_header`, `kspace`,
  `reconstruction_rss`)
- v1 object headers
- a compound datatype `{r: <f4 @0, i: <f4 @4}` of size 8
- a filter pipeline that is **deflate only** (level 4). Shuffle, fletcher32
  and every other filter are rejected. A probe confirmed that none of them
  is present.
- chunked layout v3: 256 column chunks `[18, 4, 256, 1]` (one PE line each),
  indexed by a v1 B-tree

Chunks are placed by their B-tree key offsets and the chunk grid must be
complete. `scripts/selftest.py`, run by `build.sh`, checks the reader against
a synthetic writer in 18 cases. These include shuffled chunk order, a
multi-level B-tree, compound v3, edge chunks and filter masks, and the
rejection of unsupported features.

## Policy

Build and verify apply the same policy. Nothing is filtered, rounded or
imputed. Zeros are native and kept: about 61 FE samples per readout are
stored as 0, for an exact-zero fraction of about 0.24, and signed `-0.0` is
kept bit-exactly. The following are fatal:

- NaN or Inf
- an exact-zero fraction above 0.40
- an all-zero PE line or (slice, coil) plane
- the integer regime
- fewer than 1,000 distinct values among the first 1,048,576
- any checksum or structure deviation

`reconstruction_rss` (a derived image) and `ismrmrd_header` (XML) are not
emitted.

## Scripts

- `download.sh` does the following:
  - fetches the sha256-pinned metadata, `LICENSE`, `README.md` and
    `H5_FORMAT.md`
  - checks the license statements
  - re-derives `sources.tsv`
  - fetches each H5 with `curl -C -` and stall detection, into a `.part` file
  - checks each file's exact size, its sha256 (from `file_inventory.tsv`),
    its Zenodo zip-member CRC-32 (from `acquisitions.tsv`) and a full
    `kspace` decode, then renames it into place
- `build.sh` runs the self-test, decodes each file, applies the policy and
  writes the outputs:
  - `samples/<id>/gre_kspace_complex64_reim_f32/<scan_id>_GRE01.bin`
  - `index/<id>/samples.jsonl`, with per-sample zero fraction, non-integral
    fraction, min/max, RMS and byte-lane entropies
  - `filtered/<id>/build_stats.json`
- `verify.sh` does the following:
  - re-derives the selection and re-checks the checksums
  - re-inflates every chunk itself and compares it lane by lane with the
    sample bytes at the key-implied PE column
  - recomputes statistics from the raw bit patterns (integrality from
    exponent and mantissa bits)
  - enforces the policy, the floors, the cap and the manifest scope

## Known characteristics and caveats

- The corrected values are integer ADC pairs rotated by a per-line phase. The
  mantissa bits are therefore deterministic given (integer pair, line phase).
  A model-aware codec could exploit this, but byte-wise the low lanes look
  close to full entropy. The per-line phase is linear in the PE index, with
  a step of 2πd/256 for the file's integer off-centre shift d. Depending on
  d, 4, 8 or 16 of the 256 PE lines have a phase that is a multiple of π/2
  and stay integral. Across the 24 samples, the integral share of nonzero
  values is 1.4-5.8% (non-integral fraction 0.942-0.986 per file).
- The k-space centre peak sits off-centre along PE (around PE 174-176 in the
  probes). Dynamic range is about 3-4 decades, from a noise floor of
  |x| ~ 1-20 up to a peak of a few thousand. Below that, rotation produces
  tiny values.
- Upstream deflate (level 4) compresses the `kspace` chunks of corrected files
  about 3.9-4.3:1. Two probe files gave 37.7 MB → 9.78 MB and 37.7 MB →
  8.87 MB; for comparison, an uncorrected integer file gives 4.6:1. Within
  one PE line, every value is a small integer pair rotated by a single
  phase, so the alphabet is small and values repeat. The zeros add to this.
  Expect a low-entropy float32 family, not white noise.
- Breadth risk: other complex-float32 families already exist (SAR SLC, IQ
  recordings, visibilities). The `zlsim` gate decides.
