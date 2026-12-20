# NIST SRM 2135c STEM-EDX tomography tilt series: photon counts, uint8

Source: NIST Public Data Repository record **mds2-3631** (Herzing 2024,
doi:10.18434/mds2-3631, version 1.0.0). It is an energy-dispersive X-ray (EDX)
hyperspectral tomography tilt series of a FIB needle cut from NIST SRM 2135c
(alternating Ni/Cr layers on Si). The acquisition settings were 300 kV,
0.5 nA, 3 nm pixels, 200 ms dwell and 10 eV/channel, with 37 tilts from -90
to +90 deg in 5 deg steps. All tilts were collected in one session
(2019-09-27).

## What is emitted

One primary series, `edx_counts_u8`, with one sample per tilt. A sample is the
complete spectrum-image cube of that tilt, stored as a raw uint8 C-order array
`[162 scan rows][128 scan columns][4000 energy channels]` (82,944,000 values,
82,944,000 bytes). The source holds it as `Experiments/EDS Spectrum
Image/data`, and the cube is written unchanged in its native BIP order.

| tilt index k | 0 | 20 | 40 | 60 | 80 | 100 | 120 | 140 | 160 | 180 |
|---|---|---|---|---|---|---|---|---|---|---|
| tilt (deg) | -90 | -70 | -50 | -30 | -10 | +10 | +30 | +50 | +70 | +90 |

Scope: 10 samples, 829,440,000 bytes. The selection takes every fourth
upstream tilt, so the subset is evenly spaced over the full 180 deg range. The
cap is purely size-driven: all 37 cubes would be 3.07 GB, and 12 cubes
(995 MB) would sit on the 1 GB limit. The download is the single 133 MB zip;
the other 27 members are present locally but not emitted. Cubes are never
tiled or sharded.

## Width: a documented lossless narrowing of native uint16

The HDF5 datatype is uint16. The values are low-count photon counts: probes
found a per-cube maximum of 80 at -90 deg and 91 at 0 deg. As 16-bit words,
every high byte would be a constant zero, which is a hollow width in this
repository's terms. The recipe therefore emits the low byte. This narrowing
is checked, not assumed:

* `build.py` fails if any high byte of any selected cube is non-zero (any
  count > 255).
* `verify.py` independently re-reads the high-byte lane of every chunk for
  every in-bounds element.

There is no rescaling, offset, clipping, rounding or binning.

## Sparsity (expected fill warning)

About 96-98% of the values are 0. These are genuine empty 10 eV bins in
200 ms single-pixel X-ray spectra. They are not padding: the HDF5 edge-chunk
padding (4,176,000 elements per cube, outside the dataspace) is cropped away
and never emitted. The non-zero counts form the actual signal:

* peaks at the characteristic lines (Cr Kα at channel ~541, Ni Kα at ~747,
  Ni L at ~85, plus Si, O and Ga/Cu from FIB preparation);
* a weak bremsstrahlung tail;
* a spatial needle profile across the 128-pixel scan width.

The gate's "one value >= 80%" fill warning is expected for this material.
The build also enforces a semantic check: the Cr Kα and Ni Kα windows must
each hold at least 1% of a cube's counts (about 19% and 17% for tilt -90).

## Dimensions vs. README

The upstream README says "128 pixels x 100 pixels". Every member probed
(tilt indices 0 and 90) is (162, 128, 4000). The recipe does not rely on
either statement: build and verify require exactly (162, 128, 4000), uint16
unsigned, chunk (11, 11, 4000), filters [shuffle, deflate] and a complete
15 x 12 chunk grid on every selected cube, and fail on any mismatch.

## Decode path (pure standard library)

1. `download.sh` fetches the README and the zip with curl (resumable
   `.part`). The README is sha256-pinned and must contain the NIST
   public-availability sentence. The zip must match its pinned size
   (133,237,554 B) and sha256 (`cb82fdd6...b9f9`, the checksum published in
   the NIST record). `scripts/check_zip.py` also checks:
   * the member list is exactly `EDX_SI_{0,5,...,180}.hdf5`;
   * every CRC-32 is valid;
   * each selected member starts with the HDF5 signature;
   * each selected member carries exactly one EDAX source label
     `<k-90>Tilt.spd` (the +10° member alone uses the
     alternate form `Tilt10.spd`; both forms are accepted, the angle must match).

   Any failure deletes the file and fails the script.
2. `scripts/edx_h5.py` is adapted from the repository's Hypersim/Bosch
   readers. It handles superblock v0, nested symbol-table groups, v1 object
   headers and integer datatypes. It walks the v1 chunk B-tree, inflates each
   chunk, unshuffles the two byte lanes, crops the padded edge chunks and
   assembles C order. It also returns the per-chunk sums of the kept region
   and of the padding. `build.py` requires the assembled sum to equal the
   kept per-chunk sum.
3. `scripts/selftest.py` runs before every build and uses synthetic HDF5
   files written in pure Python. They reproduce the structure: nested groups
   with spaces in their names, uint16, shuffle + deflate, and padded edge
   chunks filled with non-zero garbage. Variants cover multi-level B-trees,
   continuation messages and edges in all dimensions. The self-test checks
   that decodes are byte-exact and that the padding sums match. It also
   checks that each of these is rejected:
   * a float or big-endian datatype;
   * a missing chunk, a wrong group or a fletcher32 filter;
   * counts > 255 or a flipped sample byte;
   * wrong tilt labels;
   * a zip with the wrong size, hash or member list.
4. `verify.py` is independent of the build's assembly. It compares each
   inflated chunk's shuffled low-byte lane (the first half of a byte-shuffled
   uint16 chunk, with no unshuffle) pixel by pixel with the sample at the
   gathered offset. It then recomputes the statistics and checks the index,
   the policy, the floors, the cap and the manifest scope.

Realized build (all 10 selected cubes): the build decode and the verify
gather agree on all 82,944,000 values of every cube. Per-cube maxima range
78-92 (global max 92, so every high byte is zero). Distinct values per cube
range 79-87, zeros 96.3-96.5%, and sums 10.48-11.01 M counts. The Cr Kα
window holds 18.6-19.1% of each cube's counts and the Ni Kα window holds
16.8-17.4%. The edge-chunk padding sum is 0 in every cube.

## License

The NIST record lists `license = https://www.nist.gov/open/license`, which
covers US Government works under 17 U.S.C. §105 that are generally not
subject to copyright in the US. The README states: "This data is publicly
available according to the NIST statements of copyright, fair use and
licensing". Cite: Herzing, Andrew (2024), NIST SRM 2135c Hyperspectral
Tomography Tilt Series, Version 1.0.0, NIST, https://doi.org/10.18434/mds2-3631.

## Novelty

The nearest local family is `stembank26_eels_highloss_spectrum_images_f32`.
That is electron energy-loss spectroscopy (EELS): a different physical
process, dark-subtracted float32 values, 2048 channels at 0.25 eV. The X-ray
spectral family `nasa_pds_m2020_pixl_xrf_histograms_u16` holds 16-bit XRF
histograms from Mars. No recipe or registry entry references mds2-3631, and
no 8-bit EDX spectrum-image family exists.

## Running

```
bash download.sh   # ~133 MB
bash build.sh      # ~1 min; writes .data/samples/<id>/edx_counts_u8/*.u8
bash verify.sh
```
