# AURA Darwin-Berrimah AU63 dealiased radial velocity (VRADDH) uint16 development

## Outcome

Accepted `nci_aura_darwin_berrimah_vraddh_dealiased_velocity_u16`. The recipe collects native 16-bit dealiased Doppler radial velocity (`VRADDH`) codes from the Bureau of Meteorology Darwin-Berrimah (AU63) C-band Doppler weather radar. The source is the Australian Unified Radar Archive (AURA), NCI project `rq0`, Level 1 ODIM_H5 polar volumes.

How it differs from existing families:
- `fmi_radar_ppi_vrad_u8` is the only other `weather_radar_velocity` family. It is 8-bit, holds FMI Cartesian GeoTIFF PPI products, and comes from a different source.
- The other 16-bit radar families carry different quantities: `fmi_opendata_fikor_pvol_phidp_u16` (differential phase), `unidata_nexrad_level2_khgx_beryl_zdr_u16` (differential reflectivity), MRMS echo tops and NAM REFC.
- The uint16 codes are the producer's native ODIM storage of velocity at about 8-bit effective resolution: the rapic 160-level velocity re-expressed on the 0.1 m/s grid, plus a dealiasing mask and unfolded gates. The README and manifest disclose this.

This acceptance follows one repair cycle. The first judge found the source, rights and breadth sound but asked for three fixes:
- The build mixed two ODIM writer variants (floor and round re-encoding of the velocity, with and without the root `how/monitoring_*` attributes).
- It kept three 10-75-minute cross-midnight pairs.
- The documentation overstated what the 16-bit field adds.

All three are fixed.

## Source and rights

- Source: NCI THREDDS collection `rq0` ("Level 1: Radar Volumes"), daily zips `rq0/63/<year>/vol/63_<YYYYMMDD>.pvol.zip`, each 0.7-2.0 GB with 288 deflate ODIM_H5 members.
- Objects: 39 pinned members, from `63_20231213_063000.pvol.h5` to `63_20240331_122000.pvol.h5`.
  - Each member is fetched by explicit byte range: local header plus deflate stream.
  - Each zip is pinned by content-length and Last-Modified.
  - Each member is pinned by offset, sizes and CRC32 from the central directory.
- Downloaded bytes: 258,951,245 (sum of the member ranges). The full daily zips are never fetched.
- Licence: CC BY 4.0.
  - The rq0 catalog summary states "Data usage is under a CCBY 4.0 licence."
  - Its rights link `/thredds/fileServer/licenses/rq0_level1_license-cc4.pdf` is the full CC BY 4.0 International text.
  - Attribution follows `rq0_level1_readme.pdf`: Soderholm, Protat and Jakob (2019), doi:10.25914/5cb686a8d9450, plus Monash University, NCI and the Bureau of Meteorology.

## Shape and conversion

One natural record is one ODIM_H5 PVOL volume scan. A sample is the `VRADDH` moment of all 13 sweeps, concatenated in `dataset1..13` order. Each sweep is 360 rays × nbins gates in stored row-major order.

The pinned signature (elevation / gates, all sweeps 360 rays at 250 m) is:

```
32.0/596 23.0/596 17.0/596 13.0/596 10.0/596 7.8/596 6.0/596 4.7/596 3.5/596
2.4/796 1.4/996 0.8/1284 0.5/1284
```

Conversion and regime:
- The moment is selected by `what/quantity == 'VRADDH'` (data7 in every file), never by index.
- Its coding must be gain 0.1, offset −300, nodata 0, undetect 1, deflate-chunked uint16 LE.
- A pure-stdlib HDF5 reader decodes the data. It is the FMI PHIDP recipe's reader, with array-valued attributes skipped. Codes are written unchanged.
- Undetect (1) and nodata (0) are kept as stored.
- The writer-variant pin requires root `how/monitoring_calibration` and requires every dataset1..9 code in 2734..3266 to lie on the round lattice {round(10·(0.334306·c − 26.744502)) + 3000}. Build and verify each enforce it with their own code.

Selection:
1. `discover.py` walks the days of the pinned era (2023-12-07 02:45 UTC to 2024-03-31). Each day it picks the largest 13-tilt volume ≥ 6000 KB that starts at least 3 h after the previous pick; this gives 39 candidates.
2. Build drops, in chronological order: regime mismatches, undetect share > 0.70 ('fill'), fewer than 200 distinct codes, and volumes less than 3 h after the previous kept one.
3. Verify re-applies the same rule.

## Accepted output

- Pinned candidates: 39. Dropped: 5 for fill (undetect 0.704-0.736), none for regime, degeneracy or spacing.
- Primary samples: 34
- Primary values: 119,021,760
- Primary bytes: 238,043,520
- Values per sample: 3,500,640 (minimum, median and maximum)
- Coverage: Dec 2023 3, Jan 2024 15, Feb 2024 5, Mar 2024 11. The volumes cover 17 of the 24 UTC hours; the minimum spacing is 3 h 45 min.
- Undetect share per sample: 0.484-0.696; nodata share: 1.0-6.1%
- Distinct codes: 414-750 per volume and 63-429 valid codes per sweep. Valid code range 2031-4396 (−96.9 to +139.6 m/s).
- zlib-6 ratio per sample: 5.70-9.42
- Aggregate SHA-256 of the samples in index order: `bc25dcfb944bda1109e1aef1e2eebf3eed2412423fa325d6f137be795db13582`
- Strict v2: STRONG.
  - The nearest family is `local:umich_nclt_hokuyo_utm30lx_range_scans_u16` (fdist 0.454, d_bf 0.08, c_top3 0.094).
  - best_bf is 6.51 and gap_pct is 2.59.
  - The redundant, sibling, fill and interleave lists are empty.

## Judge checks

- `gate.py`: PASS, no warnings.
- `verify.sh`: I ran it myself and it passed.
  - The self-test passed.
  - All 39 members were re-derived through verify's independent inflate, chunk-placement and lattice path, and the selection was re-applied.
  - Bytes, index statistics and manifest totals match: `verified pinned=39 samples=34 total_bytes=238043520`.
- **Repair applied:**
  - Only round-era files are kept; every kept file has `monitoring_calibration` and 100% round-lattice codes.
  - Kept volumes are at least 3 h 45 min apart, and none of the earlier 10-75-minute pairs remains.
  - The README and manifest now state the about 8-bit effective resolution, the writer change and the dealiasing effect.
- **Bytes:**
  - Per-sweep medians are near 0 m/s, with p1/p99 about ±10-20 m/s.
  - The code stride is 3/4 codes in dataset1-10 and 13, 5 in dataset11 and 4 in dataset12, as the per-sweep VRADH gains predict.
  - The median gate-to-gate |Δ| is 3-5 codes and the ray-to-ray |Δ| is 4-7 codes, so the fields are spatially coherent.
  - All 34 sha256 values are unique.
- **Documentation claims recomputed on all 34 volumes,** including the two not covered by the builder's 32-volume measurement:
  - VRADDH vs re-encoded VRADH: changed at 0.00-2.05% of valid gates, nodata at 2.47-16.13% of valid gates (0.98-5.85% of all gates), VRADH-0 to nodata 0.07-0.74%.
  - Per-sweep distinct valid codes: 63-429.
  - Months, UTC hours and the 258,951,245-byte resource size all match.
  - The rapic Laplacian dealias settings, VIDRES 160, NI values and the 2:3 / 3:4 unfolding ratios were confirmed from file attributes.
- **Rights:** I fetched the rq0 catalog XML, the licence PDF (full CC BY 4.0 text) and the readme PDF myself. The scripts contain no credentials.
- **Novelty:** `novelty.py --url` crashes on a malformed URL stored in another recipe. I ran it through a /tmp wrapper that tolerates parse errors.
  - The THREDDS host matches only the unrelated `nci_ga_wa_radiometric_line_eu_k_f32` (collection iv65).
  - VRADDH, rq0, Berrimah and AURA match nothing else.
  - The same measurement type has only `fmi_radar_ppi_vrad_u8` (8-bit); the instrument line and archive have no matches.
  - No radar-velocity family exists downstream at 16 bits.
- **Errata for the next touch (they do not affect the emitted bytes):**
  - The README "Width" bullet and the manifest `representation_notes` say VRADDH is the only uint16 moment. In fact `DBZH_CLEAN` is also uint16 (gain 0.1, offset −32, nodata 0, undetect 1); it is a different quantity and correctly not emitted.
  - The `vraddh.py` module docstring still dates the writer change to `63_20231213_063000`. The pinned start is 2023-12-07 02:45 UTC, which the code and README use.
  - The README caveat that the dealiasing figures were measured on 32 volumes can be widened to all 34.
