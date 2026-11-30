# NOAA-20 CrIS FSR SDR radiance spectra float32 development

## Outcome

Accepted `noaa20_cris_fsr_sdr_radiance_spectra_f32`. The recipe takes calibrated Earth-scene infrared spectral radiance from the Cross-track Infrared Sounder (CrIS) on NOAA-20 (JPSS-1). CrIS is a Fourier-transform interferometer, and the product is the IDPS operational Full-Spectral-Resolution SDR (`SCRIF_j01_*_oeac_ops.h5`).

This is the corpus's first hyperspectral thermal-infrared sounder family. There is no CrIS, IASI or AIRS material locally, in the registry or downstream. Novelty is labelled `new_source`, not `new_modality`, because spectral cubes and satellite IR radiance rasters already exist at other widths:
- `zenodo_venere_nir_hsi_u16` (hyperspectral cube)
- downstream Cassini VIMS i16 (hyperspectral cube)
- `mpc_goes18_abi_cmi_c13_fulldisk_u16` (satellite IR radiance raster)
- `mpc_aster_l1t_tir_u16` (satellite IR radiance raster)

## Source and rights

- Bucket: NOAA NODD `noaa-nesdis-n20-pds`, prefix `CrIS-FS-SDR/2025/06/01/`, anonymous HTTPS.
- Selection (`discover.sh`): sort the day's 2,700 keys and keep sorted index `33 + 67*i` for i = 0..39. That is one 32-s granule about every 35.7 min, covering orbits 39039–39053.
- Pinning: the keys, sizes, MD5s (equal to the S3 ETags) and SHA-256s of all 40 granules are in `granules.tsv`. Download, build and verify all enforce them.
- Downloaded: 636,467,204 bytes.
- License: the AWS Open Data registry entry `noaa-jpss.yaml` lists `CrIS-FS-SDR` and `arn:aws:s3:::noaa-nesdis-n20-pds`. It states: "NOAA data disseminated through NODD are open to the public and can be used as desired." NOAA requests attribution and forbids implying endorsement. The data is also a U.S. Government work.
- `download.sh` re-fetches the YAML and fails if the product, the bucket ARN or the license sentence disappear.

## Shape and conversion

Each natural record is one granule and band: a `[4 scans, 30 fields of regard, 9 FOVs, nchan]` cube with the channel axis fastest.

| series | HDF5 field | channels | values / sample | realized range |
|---|---|---|---|---|
| `cris_n20_fsr_es_real_lw_radiance_f32` | `/All_Data/CrIS-FS-SDR_All/ES_RealLW` | 717 | 774,360 | 5.46 .. 196.9 |
| `cris_n20_fsr_es_real_mw_radiance_f32` | `/All_Data/CrIS-FS-SDR_All/ES_RealMW` | 869 | 938,520 | -0.19 .. 103.6 |
| `cris_n20_fsr_es_real_sw_radiance_f32` | `/All_Data/CrIS-FS-SDR_All/ES_RealSW` | 637 | 687,960 | -0.045 .. 11.04 |

**Decoding**
- The reader is pure stdlib (`scripts/h5v1.py`): superblock v0 behind a 1024-byte user block, v1 object headers, symbol-table groups and a v1 chunk B-tree.
- Each dataset must be:
  - little-endian IEEE float32
  - a single chunk with the filter pipeline exactly [shuffle(4), deflate(5)]
  - inflated to exactly 4·30·9·nchan·4 bytes
- After un-shuffling, the stored words are written unchanged. There is no apodization, scaling, reordering or channel selection, and the IDPS guard channels are kept.
- The bands differ by about 200x in magnitude and are separate series, never pooled.

**Missing values**
- IDPS sentinels (≤ -999) would be kept in place and counted per sample.
- NaN, Inf, or any other value outside [-100, 500] is fatal.
- A granule with more than 50% fill in any band is dropped from all three bands.
- The realized build has zero fill and no drops.

**Excluded**
- `ES_Imaginary*`, NEdN, the QF/DS/ICT arrays and the attributes.
- The separate geolocation product, which is not downloaded.

## Accepted output

- Granules: 40 of 40 kept, 0 dropped.
- Primary samples: 120 (40 per band).
- Primary values: 96,033,600.
- Primary bytes: 384,134,400.
  - LW: 123,897,600 bytes
  - MW: 150,163,200 bytes
  - SW: 110,073,600 bytes
- Sample size: minimum 687,960 values (SW), median 774,360 (LW), maximum 938,520 (MW).
- Fill values: 0 in all 120 samples.
- Per-granule maxima: LW 60.2–196.9, MW 13.2–103.6, SW 0.25–11.0. That fits day and night, polar and hot-desert/sunglint scenes.
- Measured breadth (zlsim): OK.
  - LW nearest: `wmap_uu_weight_f32` at 0.046.
  - MW nearest: `zenodo_rat_fus_image_sequence_f32` at 0.029, with loss 7.1%, so not compression-equivalent.
  - SW nearest: `dandi_001076` suite2p at 0.053.

**Known limitation:** all granules come from one UTC day near the June solstice, so seasonal diversity is limited. Spatial coverage is global (day and night, both hemispheres).

## Judge checks

- **Gate:** `gate.py` PASS with no warnings.
- **Verify:** I reran `verify.sh` myself (about 62 s). It runs the synthetic HDF5 self-test with 7 negative cases, then re-decodes all 40 granules, byte-compares all 120 samples, and re-checks the index fields, the drop set and the manifest totals. All passed.
- **Download log:** the driver's full run validated every granule (size, MD5, SHA-256, user-block identity, full decode).
- **Independent decode:** I scanned granule `t1622429` for complete zlib streams with no HDF5 metadata and found 23.
  - For each band size, exactly one stream un-shuffles to radiance-valued data, and it byte-equals the emitted sample.
  - The other same-size streams are near-zero (imaginary) or small positive (NEdN).
  - So the emitted field is the real calibrated spectrum.
- **Byte inspection** (4 samples per band, stdlib `array`/`struct`):
  - Exponent fields match IEEE float32 for the claimed values.
  - Low-byte entropy is 8.000 bits, so the full mantissa is used and nothing is widened or quantized.
  - Distinct-value ratio is 0.96–0.99. The 4 scans differ within each cube and all 120 SHA-256s are unique.
  - The mean spectra are physical: the LW argmax is near 758 cm⁻¹; the LW minima fall in the O3 band or at the 1096 cm⁻¹ edge; MW peaks at the 1210 cm⁻¹ edge; SW shows small negative noise on night scenes.
- **Rights:** I read the fetched `noaa-jpss.yaml` (lines 11, 46–49, 52); it covers this exact bucket and product. No scripts contain credentials, and `build.sh` is local-only.
- **Novelty:** `novelty.py` checks by URL, terms, vocabulary and type/instrument/archive found no comparable sounder family. The 'airs' hits are substrings of 'pairs' and the 'cris' hit is CRISM.
- **Verify independence:** verify shares h5v1's metadata walk with the build, but uses its own inflate, un-shuffle and classification. The raw-stream check above closes the remaining gap.
