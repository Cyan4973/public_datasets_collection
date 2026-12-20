# NIST SRM 2135c STEM-EDX spectrum-image counts uint8 development

## Outcome

Accepted `nist_mds2_3631_srm2135c_stem_edx_spectrum_image_counts_u8` from NIST Public Data Repository record mds2-3631 (Herzing 2024, doi:10.18434/mds2-3631, v1.0.0).

The source is an energy-dispersive X-ray (EDX) hyperspectral tomography tilt series. It was recorded by STEM on a FIB needle cut from NIST SRM 2135c, which has alternating Ni/Cr layers on Si. Acquisition settings: 300 kV, 0.5 nA, 3 nm pixels, 200 ms dwell, 4000 channels at 10 eV. It is the first EDX spectrum-image family in the corpus. The nearest local spectral families differ:
- `stembank26_eels_highloss_spectrum_images_f32` is electron energy-loss spectroscopy in float32.
- `nasa_pds_m2020_pixl_xrf_histograms_u16` is X-ray-excited energy-dispersive histograms at 16 bits.

The novelty is therefore labeled `new_source`, not `new_modality`.

## Source and rights

- Source: https://data.nist.gov/od/ds/mds2-3631/NIST_SRM_2135c_EDX_Tomography.zip
- Bytes: 133,237,554
- SHA-256: `cb82fdd62c52b40065d1709e0218b0b8720b2a6899fba017068b336b1709b9f9`, equal to the component checksum published in the NIST record.
- README: `3631_README.txt`, 2,001 B, SHA-256 `26bb9d2f…a0f3`, also pinned.
- License: the record's `license` field is https://www.nist.gov/open/license and `accessLevel` is `public`.
  - NIST-employee works outside the Standard Reference Data Act are generally not subject to US copyright (17 U.S.C. §105).
  - Modification and redistribution are permitted with acknowledgment.
  - SRM 2135c is a Standard Reference *Material* (a physical specimen). The dataset is an author-produced measurement, not an SRD product.
  - The README states the data is "publicly available according to the NIST statements of copyright, fair use and licensing".

## Shape and conversion

The zip holds 37 HyperSpy/rsciio `.hspy` HDF5 members `EDX_SI_<k>.hdf5`, one per specimen tilt k−90 deg. Each member's `Experiments/EDS Spectrum Image/data` is stored as:
- uint16 little-endian, shape (162, 128, 4000);
- chunked (11, 11, 4000) in a v1 B-tree;
- shuffle + deflate filters;
- padded edge chunks.

A pure-stdlib reader inflates and unshuffles each chunk, crops the padding (4,176,000 elements per cube, all zero), and assembles native C order `[scan row][scan column][energy channel]`.

The native uint16 counts never exceed 92, so they are narrowed losslessly to uint8. The build fails on any non-zero high byte, and verify re-checks the high-byte lane of every chunk. A 16-bit series would carry a constant-zero high byte, which this repository calls a hollow width.

There is no rescaling, binning, or spatial or energy cropping. Every fourth tilt is kept (k = 0, 20, …, 180, i.e. −90…+90 deg), because 37 cubes would be 3.07 GB, over the 1 GB cap.

## Accepted output

- Primary series: `edx_counts_u8` (uint8, little-endian, native_numeric)
- Samples: 10, one complete cube per tilt
- Values and bytes: 829,440,000
- Sample size: 82,944,000 values each (median 82,944,000)
- Per-cube max: 78–92
- Distinct values per cube: 79–87
- Zero fraction: 0.963172–0.964824
- Count sums: 10,476,678–11,012,279
- Cr Kα window share: 18.6–19.1%; Ni Kα window share: 16.8–17.4%
- Strict v2: OK. Nearest family `local:household_power_uci:power_kitchen` at fdist 0.309; top op `zl.sparse_num`, best_bf 36.2, gap 4.55%. No redundant series, no sibling clones, no interleave warnings. One fill warning (zeros 96.9% by the driver's measure), which is genuine low-count EDX sparsity.

## Judge checks

- **Gate:** `gate.py` passed with no warnings.
- **verify.sh:** I re-ran it and it passed. All 10 cubes have 180 chunks with 82,944,000 values compared, and the manifest scope matches.
- **Physics on the bytes:** summed spectra of tilts −90, −10 and +90 peak at channels 83–88 (0.85 keV, Ni Lα), 537–546 (5.41 keV, Cr Kα) and 744–752 (7.47 keV, Ni Kα).
  - The column profile has 0-count vacuum at both edges and about 1150 counts/pixel at the needle centre.
  - The row profile shows the multilayer modulation.
  - 3994 of 4000 channels are populated.
- **Independent decode check:** scanning raw zlib streams in members k=0 and k=120 found 180 chunks each.
  - The high-byte lane is all zero, so the narrowing is lossless.
  - Low-lane sums equal sample sums exactly (10,683,816 and 10,538,972).
  - Zero counts differ by exactly the 4,176,000 padding elements.
  - The card's probe figure of 97.7% zeros was a probe miscount; the realized figure is 96.47%.
- **Near-duplicates:** adjacent tilts agree at only 8.2% of nonzero positions, so they are independent Poisson acquisitions. All 10 SHA-256 values are distinct.
- **Rights:** I fetched the NIST RMM record JSON (license field, accessLevel, checksums) and the NIST license page myself.
- **Width:** lossless narrowing of small integer counts matches accepted precedents (dandi_001201 threshold crossings, vitaldb etco2, nyu_dublin2015 RIEGL waveforms).
- **Novelty:** `novelty.py --url` crashes on a malformed URL elsewhere in the corpus, so I grepped for `data.nist.gov/mds2` by hand; it matches only this recipe. The `--terms`, `--vocabulary` and type/instrument/archive checks, plus downstream family names, show no EDX spectrum-image family at any width.
- **Volume:** the 1 GB cap is what binds the sample count. Each sample is a whole natural acquisition, and sharding is out of scope for this repository.
