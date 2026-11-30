# Mars 2020 SHERLOC Raw Active-Frame Deep-UV Raman/Fluorescence Spectra (ERA EDR), native 16-bit counts as uint16

These are raw spectra measured on Mars by SHERLOC on the Perseverance rover.
SHERLOC is a deep-UV (248.6 nm NeCu laser) resonance Raman and fluorescence
spectrometer. The data come from the PDS4 bundle `urn:nasa:pds:mars2020_sherloc`,
collection `data_raw`, at the PDS Geosciences Node.

## Product type: why ERA

The SHERLOC User's Guide (`document/sherloc_user_guide.pdf`, product table)
defines the raw spectroscopy products as follows:

- `ERA`, `ERB`: active-frame and dark-frame science spectra
- `ECA`, `ECB`: the same pair in calibration mode
- `ERP`: onboard "Process Data" spectra (background subtraction, binning and
  similar steps done on the rover)
- `ESP`, `EPA`, `ECH`, `ESH`, `EXH`: scanner positions, laser photodiode, and
  state-of-health or engineering tables

ERA is therefore the unprocessed active (laser-on) CCD readout of a science
scan. It is not a processed product and it does not duplicate ERB: ERB is the
dark frame. This recipe uses only ERA. ERB, ERP, the calibration pair and the
engineering products are excluded. Six `ERA2` variant files (sols 739 and 935)
are excluded too.

## What a sample is

An ERA product is a multi-section CSV. State-of-health tables come first. Then
come three tables, `ACTIVE_SPECTRA_REGION_1:`, `_2:` and `_3:`. Each table has
one header line (`Rn_Channel_0..Rn_Channel_2147`) and one line of 2148 ASCII
integers per laser point of the scan.

The three regions are different CCD row bands. Each spans the full 2148
spectral columns. Their row binning is configured per scan
(`SRLCSPECGENERALSOH_CONFIG_CCD_REGIONS`; on sol 161 the sum rows were
24 / 212 / 212). As a result, their count levels differ greatly, so each region
is its own series:

| series | content |
|---|---|
| `sherloc_era_region1_counts_u16` | region 1, `[laser_point, 2148]` uint16 |
| `sherloc_era_region2_counts_u16` | region 2, `[laser_point, 2148]` uint16 |
| `sherloc_era_region3_counts_u16` | region 3, `[laser_point, 2148]` uint16 |

Each product gives one sample per region. Products are never merged. Values
are the stored integers, unchanged: dark frame not subtracted, no wavelength
or response calibration. Only the ASCII serialization is replaced by
little-endian uint16. The first few channels of each region read 0 (masked CCD
columns: 2, 4 and 6 leading zero channels in the two self-test products); they
are kept.

## Selection (`discover.sh`, metadata only)

1. Candidates are every `data_raw\sol_NNNNN\SS__*ERA__*.CSV` entry in the
   bundle MD5 manifest `urn-nasa-pds-mars2020_sherloc.md5` (2026-08-11,
   8,524,971 bytes): 696 products in 155 sols.
2. File sizes come from the 155 sol directory listings. Products above
   10,000,000 bytes are excluded: there are 103 of them, 10-38 MB each,
   3.35 GB in total. They are mostly 1296-point detail maps, so a few scans
   would otherwise dominate the family.
3. In each of the 153 sols that still have a candidate, the middle product
   (index `len // 2` in file-name order) is taken.
4. The 153 selected labels are fetched. `scripts/sherloc.py pin` checks them
   and pins each region's `records` and byte `offset` into `sources.tsv`,
   along with URL, size and bundle MD5 of each CSV and label.

Pinned scope: 153 products, one per sol, sols 11-1855. The three regions of a
product always have the same number of laser points. Points per product: 1
(10 products), 6 (3), 25 (18), 33-36 (8), 50 (41), 100 (72), 300 (1).
In total that is 10,305 laser points per region.

Expected output, if no sample is dropped: 3 x 153 samples, 3 x 44,270,280
bytes = 132,810,840 bytes. Download: 351,879,597 CSV bytes plus 23,616,627
label bytes = 375,496,224 bytes. Four early labels (sols 11-~30) are about
1.3 MB, because they list 2148 explicit fields per region.

## Validation

- `download.sh` checks the pinned plan, then fetches with resumable curl and
  checks every file against its size and the bundle MD5. Its label check
  requires the title `SHERLOC_SPEC ERA`, the CSV `file_name`, and three region
  tables with CRLF/Comma delimiters and 2148 `ASCII_Integer` values per
  record. Both label layouts are accepted: one repetition group, or 2148
  explicit fields. It then decodes every CSV fully.
- The decode requires the section title and channel header immediately before
  the label offset. Exactly `records` lines of 2148 unsigned decimal integers
  ≤ 65535 must follow, and no further spectrum line may come after them.
- Quality policy (build and verify): a region sample with zero records or
  fewer than 64 distinct values is dropped and listed in
  `filtered/<id>/build_summary.json`. Nothing is patched or clipped.
- `verify.sh` (`scripts/verify_sherloc.py`, which does not import
  `sherloc.py`) re-decodes every CSV by walking all of its lines rather than
  jumping to label offsets. It cross-checks records and offset against a
  regex scan of the label, re-applies the quality policy, and byte-compares
  every sample. It also checks the index fields, min/max, zero fraction,
  sha256, sample uniqueness, at least 20 samples per series, and the manifest
  totals.
- Build reports per series the value range, the zero fraction and the number
  of leading all-zero channels (median and max).

## Source and rights

- Bundle: <https://pds-geosciences.wustl.edu/m2020/urn-nasa-pds-mars2020_sherloc/>
  (archive page <https://pds-geosciences.wustl.edu/missions/mars2020/sherloc.htm>)
- Citation: Beegle, L. (2021), Mars 2020 SHERLOC Bundle, NASA PDS,
  doi:10.17189/1522643
- Rights: NASA SMD open scientific data policy
  (<https://science.nasa.gov/researchers/science-data/science-information-policy/>):
  "information produced from SMD-funded scientific research activities be
  made publicly available". The bundle has no explicit CC/PD licence file and
  no stated restriction. This is the same basis as the accepted NASA PDS
  recipes (`nasa_pds_msl_chemcam_libs_edr_spectra_u16`,
  `nasa_pds_m2020_supercam_libs_mic_audio_i16`).

## Nearest families

`nasa_pds_msl_chemcam_libs_edr_spectra_u16` is the nearest existing family:
raw CCD spectra stored as u16, from the same host. The physics differ, though.
ChemCam records sharp LIBS plasma emission lines on a 14-bit pedestal. SHERLOC
records broad deep-UV fluorescence backgrounds and Raman bands on a 16-bit ADC,
in rasters of many laser points. The `zlsim` gate decides redundancy.

## Files

- `discover.sh`: metadata-only resolution of `sources.tsv`
- `sources.tsv`: 153 pinned products (sha256 `a0311d54…262c6b`)
- `scripts/sherloc.py`: select / pin / check / build
- `scripts/verify_sherloc.py`: independent verifier
