# Illumina MiSeq RTA per-cycle BCL base-call bytes (uint8)

Draft recipe. It collects the per-cluster base-call bytes that Illumina
Real-Time Analysis (RTA) wrote for one MiSeq run, taken from the MIT-licensed
nf-core test fixture
`nf-core/test-datasets@demultiplex:testdata/MiSeq/220422_M11111_0222_000000000-K9H97.tar.gz`.

## Material

- One run (`220422_M11111_0222_000000000-K9H97`, instrument `M11111`), lane 1,
  tile 1101, one non-indexed read of 110 cycles (`RunInfo.xml`).
- Each cycle `C<n>.1/s_1_1101.bcl` holds a uint32 LE cluster count (673,257),
  then one byte per cluster: `(Phred quality << 2) | base`, where base 0..3 is
  A/C/G/T and byte 0 is a no-call.
- Output: 110 samples, one per cycle, in cycle order, each of 673,257 uint8
  values (74,058,270 bytes in total). The bytes are copied unchanged from
  `bytes[4:]` of each BCL.

## Scope, stated honestly

This is the whole published fixture. RunInfo declares `TileCount=19` on two
surfaces, but nf-core trimmed the run to its first tile, so only tile 1101
exists. The recipe does not claim more scope. Other instruments in the same
repository (NovaSeq CBCL, binned quality) are excluded to keep the family
homogeneous: one instrument, one RTA version, the unbinned MiSeq quality scale.

## Why the packed byte

The packed byte is the native, machine-facing representation: RTA writes it
and bcl2fastq/bcl-convert consume it. Splitting it into base and quality
streams, or remapping it, would make a local derivative. The byte's magnitude
ordering is dominated by quality (value = 4*Q + base). The material differs
from the FASTQ phred-ASCII family (`ena_fastq_quality_phred`) in three ways:
it is the pre-demultiplexing, per-cycle (column-wise across clusters) stream,
it interleaves the base call in the low bits, and no-calls appear as 0.

## Ignored members

`.filter`, `.locs`, `.control`, the per-cycle `.stats`, InterOp, the XML
configuration and the macOS AppleDouble `._*` entries inside the tarball.

## Pinning

All files come from immutable commit `309b5c50fc636fc634cab9ab05cc73825d63b960`.
The tarball is pinned by its exact size (42,674,625 bytes), gzip magic and
SHA-256 `8502d4dfae37b7b05f4c6e0f4f5905ea4745682dfcbea509476e4f9a19f2b8d7`
(recorded on the first download, 2026-12-16; GitHub's raw ETag is not the
content SHA-256). LICENSE and RunInfo.xml are pinned by SHA-256.

## Scripts

- `download.sh`: fetches LICENSE, RunInfo.xml and the tarball (resumable,
  stall-bounded). It validates them and requires exactly cycles 1..110 in the
  tar listing.
- `build.sh`: runs `scripts/selftest.py` (synthetic tar with decoys plus
  negative tests), then `scripts/bcl_build.py` (stdlib `tarfile`).
- `verify.sh`: `scripts/bcl_verify.py` re-derives every sample with a
  hand-written gzip-stream tar walker and compares bytes. It also checks the
  index and manifest totals, rejects constant, degenerate or duplicate cycles,
  and reports the no-call fraction and the base/quality distribution.
