# IMAGE RPI K0 plasmagram echo amplitude uint8 development

## Outcome

Accepted `spdf_image_rpi_k0_plasmagram_echo_amplitude_u8`. The samples are native 8-bit echo-amplitude rasters (sounding frequency × virtual range) from the Radio Plasma Imager on NASA's IMAGE satellite. RPI was an active 3 kHz–3 MHz sounder in a high-altitude polar orbit that probed the plasmasphere, the magnetopause and the polar cap. One sample is one sounding, i.e. one CDF record.

This family has the same modality as the accepted sounder echo-amplitude families: `spdf_isis2_topside_ionogram_amplitude_u8` (also the downstream OOD family `isis2_ula1974_ampl_u8`), `ncei_digisonde_au930_16c_channel_amplitude_u8` and `ncei_digisonde_bc840_mmm_ionogram_amplitude_u8`. It differs from them in instrument, orbit regime, code scale (3/4-dB nV/m log codes) and geometry (variable programs of 7–256 frequencies × 2–127 ranges). It is labelled `new_content_same_modality`. Strict v2 measures it as not a clone of any existing family (verdict OK).

## Source and rights

- Product: SPDF/CDAWeb `im_k0_rpi` v01 ("RPI Key Parameters: Plasmagram/Echomap"), doi:10.48322/0kry-rn33
- Access: anonymous ranged GETs from NASA's HDRL/HelioCloud S3 mirror `gov-nasa-hdrl-data1/spdf/cdaweb/data/image/rpi/rpi_k0/<year>/`
- Pinning: 33 keys in `sources.tsv`, each with size, S3 multipart ETag, LastModified (2025-03-22) and Amplitude record count. ETags are multipart, so integrity rests on size, ETag and record count plus the strict structural decode.
- Downloaded: 767,172,808 bytes of byte ranges (header, VXR trees and the VVRs of Epoch, NumFreqs, NumRanges, Frequency, Range and Amplitude). The 33 whole files would be 2,785,252,873 bytes.
- License: CC0-1.0. The DataCite record for this exact product gives `rightsIdentifier cc0-1.0` (SPDX). The SPASE record `spase://NASA/NumericalData/IMAGE/RPI/PT24H` gives AccessRights Open and RightsIdentifier CC0-1.0 inside every data AccessInformation block for IM_K0_RPI. The manifest citation keeps the acknowledgement of the PI (B. W. Reinisch) and SPDF.

## Shape and conversion

- Each `Amplitude` record is CDF_UINT1 [256][128], row-major, padded with FILLVAL 255. The sample is rows 0..NumFreqs−1 × columns 0..NumRanges−1, copied unchanged in frequency-major order. NumFreqs is CDF_INT2 and NumRanges is CDF_UINT1.
- Every byte outside the extent must be 255. This holds for all 20,735 decoded records, and a violation would be fatal.
- Inside the extent, 255 (FILLVAL, above VALIDMAX 254) is kept in place as the source's missing-value sentinel. It appears as whole frequency rows and is 1.37% of stored values.
- Code 0 (VALIDMIN) mostly appears as trailing far-range columns (7, 15 or 30 columns in about a third of soundings) on a valid Range axis. This is upstream content and is not trimmed.
- Keep rule: 1 ≤ NumFreqs ≤ 256 and 1 ≤ NumRanges ≤ 128; axes valid (3–3000 kHz, 0–100 Re); in-extent fill ≤ 50%; not constant. Dropped: 601 `mostly_fill` and 72 `axis_fill_or_invalid`.
- Auxiliary series (not counted): per-row Frequency (kHz) and per-column Range (Re), as little-endian float32.
- Day selection: for each year 2000–2005 and target dates Jan/Mar/May/Jul/Sep/Nov 10, the earliest file within 15 days of the target that is at least 20 MB. That gives 33 days; there is no qualifying 2005-03 file, and 2000 starts after launch.

## Accepted output

- Days: 33. Soundings decoded: 20,735. Kept: 20,062.
- Primary `rpi_k0_echo_amplitude_u8`: 20,062 samples, 139,809,953 values = bytes
- Sample size: min 490, 1% 1,224, 10% 2,856, median 7,102, 90% 10,123, max 14,259 values. 142 samples are under 1,000.
- Program shapes: 65. The most common are 191×53 (3,769), 96×53 (2,670), 134×53 (1,578) and 58×125 (1,345).
- Codes: all 256 occur. The modal code is 0 at 4.75% and fill (255) is 1.37%. There are no duplicate samples.
- Per year: 2000 2,159; 2001 4,807; 2002 3,802; 2003 3,076; 2004 3,385; 2005 2,833.
- Auxiliary: 9,358,612 bytes of frequency and 5,599,972 bytes of range.
- Aggregate SHA-256 of primary samples in index order: `36d3e82cef2b4b18b1ada6fbe50ace3becbc170abd34bf0313432ccf9b3a467e`
- Strict v2: OK. Nearest is tr_ood:fof2_0p1mhz_u8 (fdist 0.238, d_bf 0.043, c_top3 0.134). best_bf 1.430, top op `zl.sparse_num`, gap −1.13%, mode share 0.342. No redundant, sibling, fill or interleave warnings.

## Judge checks

- `gate.py staging/<id>`: PASS with no warnings.
- Ran `verify.sh` myself: exit 0 in 17.8 s. All 20,062 × 3 files were byte-compared against an independent column-wise re-derivation, and the totals match the manifest.
- Parsed the Amplitude/Frequency/Range/NumFreqs/NumRanges attributes from the 2001-01-10 header with my own ADR/AEDR walker. UNITS, VALIDMIN/VALIDMAX and FILLVAL match the manifest.
- Looked at 24 random samples across all years, plus pooled histograms over 2,000 samples. The distributions are plausible, rendered rasters show frequency-row structure, and the axes are monotone. The zero columns trail at far range and the fill rows are whole rows. Consecutive same-shape soundings share a median of only 2.3% identical bytes.
- Epochs increase strictly within every day (0 violations over 20,735 records), confirming the record order.
  - Quirk: four consecutive upstream files, 20030710 to 20040110, hold the following calendar day's soundings. This is a source labelling quirk, recorded correctly in the index `epoch` field, and it causes no duplication.
- Fetched DataCite 10.48322/0kry-rn33 and the SPASE PT24H.xml and confirmed CC0-1.0 for the IM_K0_RPI data objects. No credentials in the scripts, and no network use on the build side.
- `novelty.py` crashes ("Invalid IPv6 URL") on a malformed URL in an existing recipe. I re-ran it through a /tmp wrapper that skips unparsable corpus URLs. No RPI or plasmagram family exists anywhere. The same measurement type exists (ISIS-2, Digisonde), hence `new_content_same_modality`.
- Documentation nits, which do not affect the data:
  - The README "Day selection" paragraph describes 2000 programs as "255-256 frequencies x 26 ranges" and 2003–2005 as "x 44-97 ranges". The realized 2000 extents are 7–256 × 2–127 (40 shapes), and 2003 reaches 125 ranges.
  - The manifest says the SPASE record "lists the HelioCloud S3 AccessURL". It lists a HelioCloud catalog endpoint for the same objects.
  - Both are worth correcting in a later edit.
