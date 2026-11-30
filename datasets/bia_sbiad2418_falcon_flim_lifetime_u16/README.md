# BioImage Archive S-BIAD2418: STELLARIS FALCON fast-FLIM lifetime planes (uint16)

Whole-section fluorescence-lifetime rasters of SiR-DNA-stained FFPE
triple-negative breast cancer (TNBC) core biopsies, taken from the
BioImage Archive study S-BIAD2418 (DOI 10.6019/S-BIAD2418, CC BY 4.0).
Each sample is the complete fast-FLIM lifetime plane of one tissue sample's
raw TIFF, as native little-endian uint16, unchanged.

- Primary series: `falcon_flim_fast_lifetime_u16`, 12 samples, 534,210,256 bytes
  (267,105,128 values), widths 1,718-4,172 px, heights 4,999-13,363 px.
- Download: about 536 MB (planes 534.2 MB + IFD tails 0.64 MB + XML 1.19 MB + JSON).

## Source and license

- Study JSON: `https://ftp.ebi.ac.uk/biostudies/fire/S-BIAD/418/S-BIAD2418/S-BIAD2418.json`
  has the study attribute `License: CC BY 4.0`
  (`https://creativecommons.org/licenses/by/4.0/legalcode`), imaging method
  "Fluorescence Lifetime Imaging Microscopy (FLIM)", instrument "Leica Stellaris FALCON
  microscope". `download.sh` re-checks all of these on every run.
- Files: `Files/FLIM/raw/*.tif` (85 files, 49.6 GB total), `Files/FLIM/metadata/*_properties.xml`
  (LAS X acquisition properties, 83 files), `Files/FLIM/file_list1.json` (sizes plus
  CORE/RESECTION, FFPE, and response-class attributes).

## What the planes are (and what is unverified)

All 85 raw TIFFs were probed (8-byte header plus IFD tail). Each one is a classic
little-endian ImageJ 1.48v hyperstack (`images=2 channels=2`) written by a LAS X
export. Both IFDs are 16-bit, uncompressed, single-sample, with contiguous strips:
plane 0 is at `[8, 8+W*H*2)`, plane 1 at `[8+W*H*2, 8+2*W*H*2)`, and the IFDs sit at the tail.

- **Plane 0** holds small integers (row-sampled max of about 600-3,400): the photon-count
  intensity. It is not collected.
- **Plane 1** holds values with nuclei around 2,000-4,000 and a long tail. Its zero pixels
  are exactly the zero-count pixels of plane 0 (the LAS X "0countthreshold" export). This
  is the fast-FLIM lifetime, i.e. the mean photon arrival time.
- **Unit: inferred, not verified.** Neither the properties XML (`ChannelDescription
  Unit=""`, `NameOfMeasuredQuantity=""`, LUTs Green/Gray) nor the ImageJ description
  names the channels or gives a unit. The values fit picoseconds for SiR (~3 ns), but
  treat the scale as an unverified ps-like code.
- Many sections are bimodal. Bright nuclear regions sit at about 2,000-3,500, and dim
  regions at a short-lifetime mode of about 150-500. As a result the per-plane nonzero
  median ranges from about 160 to 3,000 depending on tissue content (row-sampled
  probes). Within the selected regime the unit and export are the same.

## Homogeneity: why a subset, and which one

The properties XML shows **two acquisition regimes** in the study:

- TCS SP8 / LAS X 3.5.7: 16 files, some at 20x with different averaging. In these files
  the plane-1 zeros do not coincide with the plane-0 zeros, so the export behaves differently.
- STELLARIS 8 / LAS X 4.4.0.24861: 67 files (51 of them cores). Two further files, both resections, have no XML. This regime uses a
  10x/0.40 objective, zoom 2 (1.98 for a few), FrameRepetitions 5,
  MaximumPhotonCounts 100, a HyD S 2 SiPM detector with the Leica/SiR dye setting, and
  652 nm white-light-laser excitation.

Only the STELLARIS regime is collected; the regime is enforced per file from the XML.
Every resection is excluded on size: the smallest resection lifetime plane alone is
470 MB, and resection planes go up to 1.09 GB. Mixing them in would also make the family
mostly one or two huge slides.

Selection rule (`discover.sh` → `scripts/selection.tsv`):

1. Start from the CORE raw TIFFs in the STELLARIS regime above whose lifetime plane
   is at most 80 MiB. That gives 24 files.
2. Sort them by file name and take every 2nd file, starting with the first. That gives
   12 files: LEAP028, 032, 044, 048, 067, 085, 090, 092, 104, 110, 116 and 129.
   Five are non-responders and seven are responders/pCR.
3. Full-plane zero shares for these 12 are 0.145-0.426 (realized build). `build.sh` drops
   any plane whose full-plane zero share is above 0.5; none were dropped.

## Conversion

`download.sh` fetches the following, using curl only:

- the study JSON and file list, validated semantically;
- each selected properties XML (size and SHA-256 pinned, regime checked);
- the TIFF header and the IFD tail (tail SHA-256 pinned, layout validated by
  `scripts/tiff_layout.py`);
- exactly the plane-1 byte range, in 16 MiB chunks. Each chunk must come back as HTTP 206
  with the exact `Content-Range` (including the total file size) and the pinned ETag.
  Chunks are appended to a `.part` file, so re-runs resume from its length.

The EBI front end intermittently returns 403, empty replies or truncated bodies. Every
request retries, and stalls are detected by speed rather than bounded by `--max-time`.

`build.sh` re-validates the layout and the plane digest, then copies each plane's bytes
unchanged to `samples/<id>/falcon_flim_fast_lifetime_u16/<stem>.u16`. Those bytes are
already little-endian uint16, row-major, H × W. The index rows carry the shape,
min/max, zero share, 65535 share, nonzero median/p99, the distinct-value count, the
LEAP code and the response class.

`verify.sh` uses its own IFD walker to re-derive the plane-1 range from IFD1's strip
tables. It checks the plane digest, byte-compares every sample with the plane,
recomputes min/max and the zero and 65535 shares, re-applies the zero-share policy, and
checks the manifest `sample_count`/`total_size_bytes` against the output.

Missing values: 0 (no photons, lifetime undefined) and 65535 (saturated) are native
codes and are kept in place. 65535 is very rare in this regime (row probes found ≤ 0.01%).

## Pinning status

Pinned per file in `scripts/selection.tsv`: size, ETag, W, H, IFD0 offset, tail SHA-256,
XML size and XML SHA-256, and the plane-1 SHA-256 (`plane_sha256`). The plane digests
were recorded by the first driver download on 2026-11-30 and pinned in the build phase.
Any mismatch on download, build or verify is fatal.

LEAP129 note: the only properties XML deposited for this sample is named
`LEAP129_slide50_pCR_50countthreshold_properties.xml`, but the raw TIFF is the
`0countthreshold` export. The XML reports a width of 2321 against the TIFF's 2322
(`download.sh` tolerates ±16 px between XML and TIFF dimensions; the TIFF IFD is what defines the
sample). The regime fields (STELLARIS 8, LAS X 4.4.0.24861, 10x, FrameRepetitions 5,
MaximumPhotonCounts 100) match, so this is taken to be the same acquisition with a
differently named export.

## Realized output (build of 2026-11-30)

| sample | W×H | zero share | 65535 share | nonzero p01/median/p99 | max |
|---|---|---|---|---|---|
| LEAP028 NR | 2727×5114 | 0.426 | <0.00001 | 266/364/2912 | 65535 |
| LEAP032 NR | 2332×5505 | 0.182 | <0.00001 | 263/1194/4039 | 65535 |
| LEAP044 NR | 4172×4999 | 0.358 | 0 | 316/423/3088 | 7359 |
| LEAP048 NR | 1718×10612 | 0.206 | 0 | 1319/2746/4109 | 11188 |
| LEAP067 NR | 3658×7854 | 0.401 | 0 | 316/3002/4062 | 18250 |
| LEAP085 pCR | 2200×12888 | 0.145 | <0.00001 | 168/1977/3678 | 65535 |
| LEAP090 pCR | 3166×7860 | 0.318 | 0.00001 | 50/223/2951 | 65535 |
| LEAP092 pCR | 2659×9711 | 0.325 | <0.00001 | 62/2223/3777 | 65535 |
| LEAP104 pCR | 2637×11090 | 0.350 | <0.00001 | 167/2125/2908 | 65535 |
| LEAP110 pCR | 2269×13363 | 0.149 | 0 | 158/2678/3510 | 6941 |
| LEAP116 pCR | 3655×6030 | 0.386 | 0 | 118/998/2875 | 8102 |
| LEAP129 pCR | 2322×5099 | 0.401 | 0 | 120/166/1731 | 43969 |

All 12 planes were kept (none above 50% zero): 534,210,256 bytes, 267,105,128 values.
Full-plane zero shares are 0.145-0.426, slightly higher than the row-sampled
estimate. 65535 appears in at most a handful of pixels per plane. Distinct values
per plane range from 2,781 to 5,569. Four planes (LEAP028, 044, 090, 129) are dominated
by the short-lifetime mode (nonzero median 166-423). The rest are dominated by the
nuclear mode (median 1,000-3,000).

## Self-tests

- `tiff_layout.py` was tested on synthetic ImageJ-style two-IFD TIFFs (1-row, 4-row and
  single-strip variants; a strip gap and 8-bit input are rejected) and on all 85 real tails.
- `download.sh`, `build.sh` and `verify.sh` were run end to end against a local
  Range-capable HTTP server with injected 403s and truncated bodies. The test covered
  resume from odd `.part` lengths, detection of a corrupted pinned plane, a >50%-zero
  plane being dropped, and detection of a tampered sample. `FLIM_BASE_URL` and
  `FLIM_CHUNK_BYTES` exist only for that harness.

## Novelty

`novelty.py` finds no FLIM or fluorescence-lifetime recipe, registry entry or downstream
family. The only BioImage Archive item is a staged dSTORM EMCCD movie recipe (S-BIAD1347),
a different modality. The nearest local material is fluorescence intensity microscopy.
This is a lifetime (time-domain photophysics) map, not an intensity image.
