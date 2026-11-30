# Cassini CIRS FP1 far-infrared raw interferograms (full resolution, int16)

Raw, uncalibrated Fourier-transform interferograms from the far-infrared
focal plane (FP1, 10-600 cm-1 thermopile) of the Cassini Composite Infrared
Spectrometer, at the 0.5 cm-1 full spectral resolution, in native signed 16-bit
ADC counts. One sample per 4-hour CIRS IFGM table product; 158 products, one
from each Saturn-tour PDS volume `cocirs_0407` .. `cocirs_1709` (cocirs_0501
has no full-resolution-dominated product), 2004-07-03 to 2017-09-12.

- Source: NASA PDS Atmospheres Node, `https://atmos.nmsu.edu/PDS/data/cocirs_<yymm>/DATA/TSDR/UNCALIBR/IFGM<yymmddhh>.{LBL,DAT,VAR}`,
  data set `CO-S-CIRS-2/3/4-TSDR-V4.0`.
- Rights: NASA PDS public mission archive under the NASA SMD open
  scientific-data policy (same basis as the accepted Cassini VIMS, RPWS and ISS
  recipes); the volume README imposes no restriction.
- Primary output: 158 samples, 93,532,295 int16 values (187,064,590 bytes),
  33,425 interferograms, 100-288 per product.

## Format and selection

The `.DAT` index has 11-byte little-endian rows `(SCET u32, DET i8, NPTS i16,
pointer u32)`, sorted by `(SCET, DET)`. Each pointer addresses a VAX
variable-length record in the `.VAR` file: a u16 length word (= 2*NPTS), NPTS
little-endian int16 values, and a trailing u16 length word, so
`ptr[i+1] = ptr[i] + 4 + 2*NPTS[i]`. Every scan time has one FP1 row (DET 0),
five FP3 rows (DET 1-5 or 6-10) and five FP4 rows (DET 36-40 or 31-35).

Kept: DET 0 only, with 2700 <= NPTS <= 3000, the full-resolution cluster
(observed modes 2768-2799 and 2998-3000). FP3/FP4 have other amplitude
regimes and point counts. Low- and mid-resolution FP1 scans (NPTS about
100-700), aborted short scans and the rare scans above 3000 points are
dropped: 891 of 34,316 FP1 rows in the chosen products.

Product choice per volume (`discover.py`, run 2026-11-30): shortlist the
products whose listed VAR bytes per DAT row exceed 3800 (only full-resolution
scan sets reach about 4300 B/row), sort them by id, and take the one nearest the
median that passes the label, MD5, pointer-chain and VAR-size checks with at
least 100 kept rows. `sources.tsv` pins volume, product, START_TIME, label
target and mission phase, DAT/LBL size and MD5, VAR size and ETag, and the
kept row and value counts.

## Download (about 196 MB instead of 1.63 GB)

`download.sh` fetches each product's LBL and DAT (size and MD5 pinned; the
DAT MD5 also equals the label's `MD5 checksum of table`). It then requests
only the kept FP1 records from the VAR with multi-range GETs: adjacent records
are coalesced, and each request carries at most 80 ranges. Each response is
parsed strictly by `scripts/cirs.py`:

- HTTP 206 `multipart/byteranges`
- the boundary framing is checked
- every part's `Content-Range` must equal a requested range, with the total
  equal to the pinned VAR size
- every record's leading and trailing length words must equal 2*NPTS

Validated records are stored verbatim as `<product>.FP1VAR`, and their SHA-256
goes into `download_plan.tsv`. Re-runs skip finished products and finished
chunks. Three volume documents are fetched as size- and MD5-pinned evidence.
`cirs.py selftest` checks the parsers on synthetic data, including negative
cases, before any network access.

## Output

- `cirs_fp1_ifgm_i16` (primary): `samples/<id>/cirs_fp1_ifgm_i16/<product>.i16`.
  Each sample holds one product's kept interferograms in SCET order, with the
  int16 values copied unchanged.
- `cirs_fp1_ifgm_npts_i16` (auxiliary): the NPTS of each kept interferogram,
  which gives the boundaries inside the primary sample.
- `cirs_fp1_ifgm_scet_u32` (auxiliary): the SCET of each kept interferogram.

`verify.sh` re-implements the DAT walk, the filter and the VAX walk without
importing the build code. It byte-compares every sample and checks hashes,
index fields, degeneracy (at least 256 distinct values, no value in more than
half of a sample, no constant interferogram), floors, the cap and the manifest
totals.

## Caveats

- A sample is one product's set of scans, not a single scan. A single
  interferogram (about 2,780 values) also clears the 1,000-value median floor,
  so a per-interferogram layout is a possible alternative. With the auxiliary
  NPTS series it can be re-derived exactly.
- Centerburst amplitude depends on the observed scene (Saturn disk, limb,
  rings, moons, deep space and shutter references) and on the instrument gain
  state. Observed ranges: -18,361..5,841 for IFGM04070304,
  -10,718..3,467 for IFGM12101212 and -8,740..2,819 for the first scan of
  IFGM13110112. The ADC unit and generating process are the same throughout.
- The documented interference spikes (8 Hz, 1/2 Hz, 1 Hz, 8.3 Hz) are part of
  the raw signal and are not removed.
- Realized full build (2026-11-30): the range across all products is
  -32,523..32,149. Typical products stay within about -20,000..+6,000. Only 41
  values (in 5 of 33,425 interferograms, products IFGM05072612, IFGM11110800
  and IFGM17081704) go above +15,000 or below -25,000. These look like isolated
  transient spikes, such as particle hits, and are kept unchanged under the
  no-masking policy.
