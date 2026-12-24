# Hinode SOT/BFI level-0 Ca II H frames int16 development

## Outcome

`nasa_heliocloud_hinode_sot_fg_bfi_caiih_l0_frames_i16` is accepted. It holds whole raw level-0 images of the solar lower chromosphere in the Ca II H line (396.85 nm), taken by the Hinode Solar Optical Telescope Broadband Filter Imager.

This family is distinct from the two accepted Hinode recipes:
- `nasa_heliocloud_hinode_sotsp_stokes_iquv_i16` holds Fe I 630 nm spectropolarimeter slit spectra from the level-1 HAO SP3D files.
- `nasa_heliocloud_hinode_eis_l0_fexii195_window_dn_i16` holds EUV spectrometer windows.

This recipe holds 2D filtergram images from a different instrument channel and a different product tree (`sot/level0/.../FG/`). No Hinode BFI or Ca II H imagery exists locally or in the downstream corpus. The 16-bit solar CCD-frame modality already has TRACE 171, IRIS FUV, HMI Dopplergrams and SOT/SP, so the honest label is `new_content_same_modality`.

## Source and rights

**Source**
- Anonymous NASA GSFC HelioCloud bucket, at `https://gov-nasa-hdrl-data1.s3.amazonaws.com/sdac/hinode/sot/level0/YYYY/MM/DD/FG/Hhh00/FG<date>_<time>.<n>.fits`.
- 141 objects are pinned in `sources.tsv` with key, size (4,216,320 bytes each), MD5 (equal to the single-part ETag), DATE_OBS, EXPTIME, BYTECNTI and pointing.
- Inventory SHA-256: `a9a4dea4cf6faddb2c109ca136ca9bb03d2e259dbce4da699f8f64d34a61ce8c`.
- Pinned download size: 594,501,120 bytes.

**Rights**
- Basis: the Hinode open data policy. Hinode Europe states: "All Hinode data became publicly available on May 27, 2007. There is no restriction on the use of the observations ... Papers based on Hinode data should include an appropriate acknowledgement."
- The pinned copy of that page has SHA-256 `9b03223c…769d`.
- The NAOJ "Instruction for Hinode data users" (SHA-256 `a53f720f…ea7d`, identical to the copy the SOT/SP recipe pinned) only sets rules for papers: acknowledgement, instrument papers and a thesis-list courtesy. It states "there is no way of enforcing them".
- The NASA SMD public-trust policy covers the hosting.
- This is the same rights basis as the two accepted Hinode recipes. It is an open-data policy with an acknowledgement request, not a named license.
- The Hinode acknowledgement is in the manifest citation.

## Shape and conversion

**Natural record and selection**
- Natural record: one SOT/FG level-0 FITS exposure.
- Calendar rule: on the 1st and 15th of each month from 2008-01 to 2016-03, take the first frame of the day that passes the header regime.

**Header regime** (enforced by download, build and an independent verify)
- INSTRUME `SOT/WB`, OBS_TYPE `FG (simple)`, WAVE `Ca II H line`, WAVEID 2, DARKFLAG 0, shuttered.
- Full 4096x2048 CCD field with 2x2 onboard summing (CAMSSUM = CAMPSUM = 2).
- EXPTIME 0.2048 s, CAMGAIN 2, CAMAMP 0.
- BITCOMP1 6, IMGCOMP1 7, QTABLE1 3, PERCENTD 100.
- No BZERO, BSCALE or BLANK; SAA and HLZ not `IN`.

**Conversion**
- Data start at offset 14,400, after 5 header blocks: 2,097,152 big-endian int16 pixels.
- They are byte-swapped to little-endian and written whole, row-major (shape [1024, 2048]).
- The trailing DUMP extension and the FITS padding are dropped.
- The stored integers are the archive's ground-decompressed values (after onboard bit compression and JPEG). That footprint is a single pinned regime.

**Data regime** (frames that fail are dropped)
- At least 256 distinct values, dominant value at most 5%, zeros at most 0.1%.
- No negative values, median at least 200 DN, no constant rows.
- One pinned frame was dropped: `FG20111015_103932.0`, a limb pointing with 18.6% of its pixels at the 190 DN off-limb pedestal.

## Accepted output

- Pinned source files: 141. Kept: 140. Dropped: 1, by the dominant-value rule.
- Primary samples: 140, each 2048 x 1024 int16 (4,194,304 bytes).
- Primary values: 293,601,280.
- Primary bytes: 587,202,560.
- Median sample: 2,097,152 values.
- Coverage: 140 days in 86 calendar months. Per year: 2008 11, 2009 9, 2010 21, 2011 20, 2012 18, 2013 19, 2014 22, 2015 17, 2016 3.
- Pointing: 139 frames at disk centre and 1 on-disk targeted frame (2011-10-01, XCEN 496).
- Per-frame statistics: 984-1,707 distinct values, medians 622-940 DN, maxima 1,719-4,087 DN, and a largest dominant-value fraction of 0.76%.
- Low minima: 52 frames have a few edge or readout-row pixels below 100 DN; 3 reach 0.
- BITSPPI ranges from 1.09 to 1.64 over the kept frames. (The manifest's 0.63 comes from the dropped frame.)

## Judge checks

**Mechanics and reproducibility**
- `gate.py` passed with no warnings.
- I re-ran `verify.sh` and it passed: 140 verified samples, 587,202,560 bytes, 9 years.
- `build.sh`, `build.py`, `verify.py`, `selftest.py` and `hinode_fg.py` make no network calls.

**Bytes**
- Independent decode: I decoded 7 samples (2008-03-01, 2010-01-01, 2011-03-15, 2012-08-01, 2013-11-01, 2015-01-01, 2016-02-15) with `struct.unpack('>2097152h')` straight from the FITS files. All were byte-identical to the stored samples.
- No widened codes: the 5-95 percentile core histogram is 100% filled.
- Real 2D image: entropy is about 8.0-8.8 bits on raw values and 6.0-6.8 bits on horizontal and vertical diffs, so the 2048-wide rows are correct.
- JPEG 8x8 block edges are barely visible (mean |dx| 22.7 vs 20.8 in block interiors).
- Every frame has the same dark readout rows 1021-1022 (about 200 DN). The low outliers sit only at edge columns 0 and 2047 and on those rows. This is native level-0 structure, not fill.
- No near-duplicates: adjacent frames correlate at 0.10-0.18 pixel-wise, and all 140 SHA-256s are unique.

**Manifest claims**
- I checked the manifest and README figures (counts, per-year totals, ranges, pointing) against the index; they match.

**Rights**
- I opened all three evidence files; their SHA-256s match the manifest pins.
- Neither the Hinode Europe text nor the NAOJ text restricts use or redistribution.

**Novelty**
- `novelty.py` crashes on a malformed URL elsewhere in the corpus. This is a tooling issue unrelated to this recipe. I ran it through a /tmp wrapper that skips bad URLs.
- URL matches: the SOT/SP recipe uses `sot/level1hao/SP3D` and the EIS recipe uses `eis/level0`. No recipe uses the FG level-0 files.
- Type, instrument and archive search: 20 `raw_space_frame` families, none with the same instrument line or archive collection.
- Downstream at 16 bits has `trace_171`, `iris_fuv`, `hmi_v_dopplergram` and `sotsp_l1_stokes`, but no BFI or Ca II H imagery.

**Breadth**
- The driver's Strict v2 verdict is OK: nearest family `darpa_ih_bbswir_ingaas_frames_u16` at fdist 0.157 with d_bf and c_top3 both 15.6%, gap -2.94%.
- The redundant, sibling, fill and interleave lists are all empty.
