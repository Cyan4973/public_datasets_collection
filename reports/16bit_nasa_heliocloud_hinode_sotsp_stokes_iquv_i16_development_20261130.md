# Hinode SOT/SP level-1 Stokes IQUV int16 development

## Outcome

Accepted `nasa_heliocloud_hinode_sotsp_stokes_iquv_i16`. Each sample is one whole slit exposure from the Hinode Solar Optical Telescope Spectro-Polarimeter (SP). It is the HAO CSAC level-1 calibrated full-Stokes spectrum of the photospheric Fe I 630.15/630.25 nm line pair, stored as a native int16 cube `[4 Stokes I,Q,U,V][384 slit pixels][112 wavelengths]`.

This is the corpus's first spectropolarimetric (Stokes-profile) family at any width. The nearest local material is `nasa_heliocloud_iris_l1_fuv_frames_i16`, which holds intensity-only far-UV spectrograph CCD frames. Here, three of the four planes are signed polarization signals centred on zero. On the bytes, zlsim measured the nearest existing family at 0.0821 (verdict OK); that family is an AIND 2-photon movie, not IRIS.

## Source and rights

- **Source:** anonymous NASA GSFC HelioCloud bucket `gov-nasa-hdrl-data1`, prefix `sdac/hinode/sot/level1hao/YYYY/MM/DD/SP3D/<map>/`. It mirrors the HAO CSAC level-1 archive (DOI 10.5065/D6T151QF).
- **Pins:** 1,496 objects in `sources.tsv`. Each pin has a size, an MD5 equal to the ETag, an S3 SHA-1, and SLITINDX/NSLITPOS/DATE_OBS. The inventory sha256 is `7146fb80…`. Download total: 547,176,960 bytes. Every file is 365,760 bytes.
- **Rights:** an open-data policy with attribution, not a named license. This is the same basis as the accepted `nasa_heliocloud_iris_l1_fuv_frames_i16`, `nasa_heasarc_nicer_pi_i16` and `nasa_heasarc_batse_cont_counts_i16`.
  - HAO CSAC "Hinode/SP data DOIs" page (sha256 `a8785233…`): it names "Level 1 Hinode/SP data: DOI: 10.5065/D6T151QF … Collection of the Level 1 calibrated Stokes spectra" and states "Hinode has an open data policy".
  - NAOJ "Instruction for Hinode data users" (sha256 `a53f720f…`): the only rules concern papers (acknowledgement, instrument-paper citations, a thesis-topic courtesy), "although there is no way of enforcing them". The page states no use, redistribution or commercial restriction.
  - NASA MSFC Hinode data page: "Hinode is a publically funded mission; therefore, it has an open data policy." The NASA HPD Data Policy v2.2 says partner-supplied data are restricted only as their agreements require. The judge found both; they are not pinned by the recipe.
  - The DataCite record has an empty rightsList.
- **Acknowledgement:** the standard Hinode acknowledgement, plus doi:10.5065/D6T151QF, Lites et al. 2013 (Sol. Phys. 283, 579), and Lites & Ichimoto 2013 (SP_PREP).

## Shape and conversion

- **Natural record:** one SP3D slit FITS file, i.e. one raster step of 1.6 s. Whole maps are taken, every slit position: files = NSLITPOS//2 (because SCN_SUM 2), SLITINDX running 0..n-1, step gaps of 3.78–5.28 s.
- **Regime, enforced on every header by download, build and the independent verify:**
  - geometry: BITPIX 16, NAXIS 112×384×4;
  - mode: SPNINT 2, EXPTIME 1.6, SCN_STEP 1, SCN_SUM 2, CAMSSUM 2, CAMPSUM 1, CAMGAIN 2, a fixed CCD window;
  - onboard processing: SPBSHFT 1, BITCOMP1/2 = 1/4, IMGCOMP 7/7, QTABLE 7/7;
  - quality: SAA = HLZ = OUT, PERCENTD 100;
  - BZERO, BSCALE and BLANK must be absent.
- **Conversion:** parse cards to END, align to 2880 bytes, read 172,032 big-endian int16 values, and write them little-endian in FITS order (wavelength fastest, then slit pixel, then Stokes). There is no scaling, widening, cropping or Stokes split. The trailing `XTENSION='DUMP'` onboard packet dump is dropped.
- **Upstream history:** onboard, I was halved, the spectra were 12-bit companded and JPEG-compressed (quality 65), and HAO SP_PREP calibrated them back to int16. One setting is pinned for all files, so this footprint is the same across the family. It is documented in the manifest and README.
- **Scope:** 10 maps on 10 distinct days:
  - 2009: 20091022, 20091025
  - 2015: 20150108, 20150113, 20151024
  - 2016: 20160428, 20160602, 20160610, 20160614
  - 2017: 20170502

  The maps hold 140 or 156 files each. Targets range from disk centre to about 700″. Limb maps were excluded so that I stays positive.

## Accepted output

- Primary series `sotsp_l1_stokes_iquv_i16`: 1,496 samples
- Values: 257,359,872 (172,032 per sample)
- Bytes: 514,719,744 (344,064 per sample)
- Files per map: 156 ×6, 140 ×4
- Stokes I: 1,130–20,995; per-sample medians 10,762–16,685
- Stokes Q: −5,207…5,247
- Stokes U: −5,222…4,665
- Stokes V: −7,359…7,104
- Global min/max: −7,359 / 20,995
- Hash of the sorted per-sample sha256 values: `c16b809229b0ee1a8bc1390506d0df45079fa7d89b6da4bf97667e1af5b5a947`

## Judge checks

- **Gate:** `tools/autocollect/gate.py` PASS, no warnings.
- **verify.sh:** I re-ran it; it passed (1,496 samples, 10 maps, 4 years). verify.py shares no code with the build and byte-compares every sample against a fresh decode of the pinned source. `selftest.py` also passes. build.sh reads only local files; there is no network code outside download.sh and the authoring-only discover.py.
- **Bytes**, checked with my own struct scripts on the middle slit of every map plus a stride sample:
  - I shows the two Fe I absorption dips (to 0.37 and 0.41 of continuum) and granulation along the slit. |V| peaks at both line cores.
  - Q, U and V medians are within ±3 of 0. Odd/even parity is 0.50 in every plane, so the lattice is full. The top value covers at most 0.89% of a sample, so there is no fill.
  - Adjacent slit samples are only 0.6% identical. There are no visible JPEG 8×8 block edges.
  - 1–6 leading slit rows per sample are exact duplicates (SP_PREP slit-registration padding, 0.65% of rows). This is intrinsic to the level-1 product and negligible.
- **Homogeneity across calibration versions:** the headers show sp_prep 1.04, 1.08 and 1.10 (calib_sbsp 1.05, 1.06, 1.07). The continuum polarization noise ratio sdQ/√I_cont is 0.31–0.36 in all 10 maps, so the Q/U/V scale relative to I is unchanged. The I continuum differences track throughput loss over the mission and limb distance.
- **Rights:** I opened all three evidence files, confirmed their sha256 values match the manifest (the NASA SMD page is dynamic and now hashes differently; it is context only), and read the full NAOJ text. Its announced "second set" of rules does not appear on the page, and no restriction exists. I also queried the DataCite DOI record (empty rightsList and fundingReferences). The NASA MSFC Hinode page and the HPD v2.2 policy add NASA-side support.
- **Novelty:** `novelty.py` URL and term checks found no Hinode, Stokes-profile or spectropolarimetry family locally or downstream. The type, instrument and archive keys have 0 members. I labelled it `new_quantity`, not `new_modality`, because slit-spectrograph int16 frames already exist (IRIS).
- **Volume:** 94% of the downloaded bytes are kept. The sample count is far above the 50+ guidance, and the total is bounded well under the 1 GB cap.
