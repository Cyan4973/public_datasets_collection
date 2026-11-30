# CIRAD Dataverse MK2ZRG Cocoa Agroforestry Drone Survey (Divo, Côte d'Ivoire, 2022): DJI Phantom 4 Multispectral Raw NIR-Band Frames (1600x1300, 12-bit MSB-Aligned), Native UInt16, Plot B03

- Candidate id: `cirad_cocoa_p4m_nir_raw_frames_u16`
- Width: uint16
- Quantity: Raw at-sensor digital numbers of the DJI P4 Multispectral near-infrared (840 nm) monochrome CMOS camera over cocoa agroforestry canopy: 12-bit data left-aligned in 16-bit, low nibble always 0 (same convention as the accepted TUM VI frames)
- Source: https://dataverse.cirad.fr/dataset.xhtml?persistentId=doi:10.18167/DVN1/MK2ZRG
- Resources: https://dataverse.cirad.fr/api/datasets/:persistentId/?persistentId=doi:10.18167/DVN1/MK2ZRG, https://dataverse.cirad.fr/api/access/datafile/24397
- License: CC BY 4.0
- License evidence: https://dataverse.cirad.fr/api/datasets/:persistentId/?persistentId=doi:10.18167/DVN1/MK2ZRG
- License quote: Dataverse latestVersion license: {'name': 'CC BY 4.0', 'uri': 'http://creativecommons.org/licenses/by/4.0'}. Description: 'This dataset contains all the raw multispectral and RGB drone-collected images from ten biodiverse cocoa agroforestry plots in Côte d'Ivoire.'
- Natural record: One raw single-band TIFF frame (one capture of the NIR camera, 1600x1300 = 2,080,000 uint16 pixels), file 'plot_B03/Image multi/DJI_xxx5.TIF'
- Estimated samples: 45
- Estimated primary values: 93,600,000
- Estimated download bytes: 671,944,778
- Estimated primary bytes: 187,200,000
- Decode path: Download plot_B03.tar.gz (pinned 671,944,778 bytes, md5 82fe490a46876f6533072e0efc5a5479). Stream it with the stdlib tarfile/gzip. Select 'Image multi/*.TIF' whose 4-digit index ends in 5 (the DJI P4M NIR band; builder must confirm band from the XMP BandName in each TIFF). Each TIFF is baseline, little-endian, uncompressed (Compression=1), 1600x1300, BitsPerSample=16, one strip at offset 8, so the strip can be copied as LE uint16 after validating the tags. Verify the low 4 bits are 0 and the frame is not saturated or constant.
- Novelty kind: new_source
- Measurement type: uav_multispectral_raw_frame
- Instrument line: DJI Phantom 4 Multispectral (5x 1/2.9in CMOS mono cameras), NIR band
- Archive collection: cirad_dataverse
- Novelty evidence: novelty.py --url (CIRAD MK2ZRG) --terms cocoa multispectral phantom: no URL, recipe, registry, ledger or downstream matches. --type uav_multispectral_raw_frame --archive cirad_dataverse: 0 / 0. The registry has only an orbital Landsat-8 multispectral attempt (needs_tooling) and Landsat MSS u8. No UAV/drone agricultural multispectral camera family exists at any width. The closest existing material is sat_radiance_raster (orbital, radiometrically processed) and terrestrial_camera_frame (TUM VI indoor/outdoor grayscale).
- Homogeneity: One plot, one flight (May 2022), one camera unit, one band (NIR), fixed 80 m altitude, identical 12-bit MSB-aligned raw encoding. RGB JPEGs and the other four bands are excluded. A follow-up family per band would be a slice of the same source and should not be proposed.
- Risks: (1) zlsim: 12-bit MSB-aligned grayscale camera frames could be compression- and feature-close to tumvi_euroc_1024_cam_frames_u16 (same low-nibble-zero lane structure), although the scene statistics (bright vegetation NIR with canopy texture) differ. A WEAK verdict is plausible. (2) The exact number of NIR captures in B03 is unknown until download (estimate 40-55 from archive size). If too few, add plot_B10 (707,913,048 bytes). (3) The band suffix to NIR mapping must be confirmed from XMP metadata, not assumed. (4) Saturated pixels (max 65344 seen) and possible black-level offsets.
- Probe evidence: Dataset JSON 200: 10 plot tar.gz files, 17.19 GB total, per-file MD5s listed. HEAD on datafile 24397 (plot_B03) returned 200, content-length 671,944,778. Range GET 0-4 MiB returned 206 and inflated to 6.99 MB of tar. First member 'plot_B03/Image multi/DJI_0011.TIF' (4,177,249 B): TIFF tags 256=1600, 257=1300, 258=16, 259=1 (uncompressed), 262=1, 273=8 (single strip), 277=1, 279=4,160,000. Pixel stats: min 6656, max 65344, mean 21582, and all sampled values have low 4 bits = 0.

Proposed by the autocollect scout on 2026-11-30 (transcript `.data/pipeline/logs/scout_16bit/scout.20261130_021256_682690.jsonl`).
