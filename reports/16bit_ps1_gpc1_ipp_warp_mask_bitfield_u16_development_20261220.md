# Pan-STARRS1 GPC1 IPP r-band warp-mask bitfield uint16 development

## Outcome

Accepted `ps1_gpc1_ipp_warp_mask_bitfield_u16`: native 16-bit per-pixel data-quality mask words that the Pan-STARRS1 Image Processing Pipeline (IPP) attaches to single-epoch r-band warps. A warp is one GPC1 exposure resampled onto one `rings.v3` skycell.

This is the first astronomical detector/pipeline pixel-mask family in the corpus at any width. It is labelled `new_source`, not `new_modality`, because a native u16 QA-bitfield raster already exists locally: `mpc_modis_mod09a1_sur_refl_state_500m_u16`, an Earth-observation retrieval QA word.

Strict v2 measured **STRONG**:
- Nearest family: `tr_ood:dwd_radolan_rw_precip_words_u16`.
- fdist 0.496, d_bf 0.47, c_top3 0.48.
- Best depth-3 ratio 79.5x (`zl.delta_int`).
- Production gap −0.96%.
- No redundant, sibling-clone, fill or interleave flags.

## Source and rights

**Source**
- MAST Pan-STARRS1 image server: `https://ps1images.stsci.edu/rings.v3.skycell/`.
- PS1 DR2 rings.v3 warps, IPP tag `ipp-pv3-20140717`; pswarp ran 2014-09 to 2015-02.
- 12 whole FITS files, 43,179,840 bytes. Each file's URL, Content-Length, sha256, ZNAXIS1/2, MJD-OBS, EXPTIME and decoded sha256 are pinned in `sources.tsv`.

**Rights**
- The MAST Data Use Policy (`https://archive.stsci.edu/publishing/data-use`) says: "Most data hosted at MAST are in the public domain. Per NASA policy, they are licensed under CC0 and therefore do not have restrictions on use."
- Its listed exceptions are exclusive-access data, HLSPs (CC BY 4.0) and GSC/DSS (CC BY-NC-SA). PS1 survey images are not among them.
- The PS1 documentation space (`outerspace.stsci.edu/display/PANSTARRS`) links its "Data Use" footer to that same policy page.
- The README carries the required PS1 acknowledgement paragraph and the Chambers, Magnier, Waters and Flewelling (2016) citations.

## Shape and conversion

**Natural record.** Each sample is one complete warp-mask FITS file, decoded to a row-major little-endian uint16 image of 6240–6365 px per axis.

**FITS layout.** Each file has:
- an empty primary HDU;
- a tile-compressed BINTABLE: `ZCMPTYPE='GZIP_1'`, `ZBITPIX=16`, `ZTILE=ZNAXIS1×1`, one `COMPRESSED_DATA` column with `1PB` descriptors;
- `BZERO=32768`, `BSCALE=1`.

**Decode steps.**
1. Gunzip each row tile (wbits=31) into ZNAXIS1 big-endian int16 values.
2. Add 32768, the standard FITS unsigned-16 convention.
3. Write little-endian uint16.

**Mask table.** The 18-entry MSKNAM/MSKVAL table is pinned and checked in every file: DETECTOR=1 … STARCORE=4096, CONV.BAD=8192, CONV.POOR=16384, MARK.VALUE=32768.

**Fatal conditions.** Quantization keywords, non-gzip tiles, wrong tile lengths, trailing bytes and table changes all stop the build.

**Selection.** At each of 16 fixed sky positions, the rule takes the first skycell and screens up to 6 r-band warps spread over the MJD list. It keeps the warp with the highest good-pixel (0) fraction while both the 0 and the 8192 fractions stay below 0.70, the same modal-share rule as the MODIS/OLCI precedents. 12 of the 16 positions fit under the 1 GB cap.

## Accepted output

- Primary series: `ps1_warp_mask_r_u16` (uint16, little-endian, native_numeric)
- Samples: 12 (12 distinct skycells, 12 distinct exposures, MJD 55201–56616)
- Primary values: 472,722,558
- Primary bytes: 945,445,116
- Sample size: 39,037,468–40,417,750 values (median 39,306,348)
- Distinct codes per sample: 74–276
- Fraction of value 0: 0.297–0.698
- Fraction of value 8192 alone: 0.086–0.575
- Largest single-value share: 0.698
- Pixels with CONV.BAD set: 22–70%
- Pixels with CONV.POOR set: 0.29–1.03%
- MARK.VALUE (bit 15): never set
- Download: 43,179,840 bytes

## Judge checks

- **Gate:** `gate.py` passed with no warnings.
- **verify.sh:** I re-ran it myself. It succeeded, re-decoding all 12 files and byte-comparing them against the samples.
- **Independent decode:** verify's decoder shares the header parser and gunzip step with build, so I wrote a separate stdlib decoder (own header parse, `gzip.decompress`, `struct '>h'` + BZERO, then `'<H'`). It matched the samples from skycells 1868.020, 2549.044 and 0993.026 byte for byte.
- **Bytes:**
  - Value sets fit the bit table; for example, maximum 22144 = CONV.POOR|STARCORE|GHOST|SPIKE|SUSPECT.
  - Galactic-plane fields carry more GHOST (up to 6.7%), more STARCORE and more distinct codes than polar fields.
  - ASCII thumbnails show the OTA cell-gap grid, chip gaps, footprint edges and a rotated field at Dec +70.
  - The material is real, non-degenerate and native width.
- **Homogeneity:** I tabulated all 12 raw headers. All are GPC1, `r.00000`, OBS.MODE `3PI`, pswarp/psLib 37083, BURNTOOL.APPLIED=F, with an identical 18-entry mask table. One 31 s early-SVS visit is disclosed; it went through the same warp processing and uses the same table.
- **Selection:** I replayed the documented screening sets for three positions (NGP, anticenter, UMa) against the live `ps1filenames.py` listing, and each pinned warp is in its set. The builder's `discover.log` shows the f0/f8192 < 0.70 rule choosing each pinned warp.
- **Rights:** I read the MAST data-use page myself (CC0 statement, exceptions list without PS1) and confirmed that the PS1 wiki's "Data Use" link points to it. No credentials appear in any script.
- **Novelty:**
  - Term search, type/instrument/archive and a manual grep find no PS1 or GPC1 in datasets/, staging/, the registry, the ledger or downstream.
  - `novelty.py --url` with a full URL crashes on a malformed corpus URL (a known tool bug); the bare host finds no match.
  - Flag material versus protocol rule 5: this is the source-native, machine-facing IPP uint16 mask plane. `pipeline/priorities.md` asks for mask/quality/flag regimes, and the accepted MOD09A1 state QA u16, OLCI LQSF u32, HMI SHARP masks u8 and MRMS PrecipFlag u8 families are direct precedent.
- **Volume:** 12 samples is under the soft ~20 target. Each whole record is about 79 MB, so the 1 GB cap binds and tiling is out under collect-not-prepare. This matches the accepted 12-sample OLCI precedent.
- **Minor nit, not blocking:** the manifest `version` note says "files last modified 2014", but the pswarp HISTORY dates run to 2015-02.
