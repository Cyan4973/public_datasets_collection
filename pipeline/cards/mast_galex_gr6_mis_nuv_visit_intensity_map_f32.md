# GALEX GR6 Medium Imaging Survey (MAST stpubdata, CC0): NUV Single-Visit Photon-Counting Intensity Maps (-nd-int.fits, Counts per Second per Pixel = Integer Photon Counts / High-Resolution Relative Response, 1.5-arcsec Pixels, Exact Zeros for Empty Pixels and Outside the 1.2-Degree Circular Field), One 3840x3840 Visit Image per Sample, Native Float32

- Candidate id: `mast_galex_gr6_mis_nuv_visit_intensity_map_f32`
- Width: float32
- Quantity: GALEX microchannel-plate photon-counting detector near-UV intensity (count rate per pixel). Each pixel value is k/rrhr(x,y): an integer photon count k divided by the per-pixel effective exposure from the high-resolution relative-response map. That gives a sparse, rational-lattice float field with exact zeros, not a generic noisy float.
- Source: https://stpubdata.s3.amazonaws.com/galex/GR6/pipe/
- Resources: https://stpubdata.s3.amazonaws.com/?list-type=2&prefix=galex/GR6/pipe/01-vsn/&delimiter=/, https://stpubdata.s3.amazonaws.com/galex/GR6/pipe/01-vsn/03000-MISDR1_24278_0266/d/00-visits/0001-img/07-try/MISDR1_24278_0266_0001-nd-int.fits.gz, https://stpubdata.s3.amazonaws.com/galex/GR6/pipe/01-vsn/03000-MISDR1_24278_0266/d/00-visits/0001-img/07-try/MISDR1_24278_0266_0001-fd-int.fits.gz, https://archive.stsci.edu/publishing/data-use
- License: CC0 1.0 / public domain (NASA mission data at MAST)
- License evidence: https://archive.stsci.edu/publishing/data-use
- License quote: MAST Data Use Policy: Most data hosted at MAST are in the public domain. Per NASA policy, they are licensed under CC0 and therefore do not have restrictions on use.
- Natural record: One GALEX GR6 MIS tile visit NUV intensity image (<tile>_<visit>-nd-int.fits.gz, primary HDU 3840x3840 float32). The sample is the complete image. Take one visit per distinct MIS tile, spread over the sky (different galactic latitudes).
- Estimated samples: 15
- Estimated primary values: 221,184,000
- Estimated download bytes: 245,000,000
- Estimated primary bytes: 884,736,000
- Decode path: curl the gzipped FITS, a single ~16 MB object per visit. Decompress with Python gzip and parse 2880-byte FITS header cards. Check BITPIX=-32, NAXIS1=NAXIS2=3840 and BZERO 0 / BSCALE 1. Read 14,745,600 big-endian float32 with struct and emit little-endian f32 unchanged, keeping exact zeros. Pure stdlib.
- Novelty kind: new_source
- Measurement type: calibrated_sky_image
- Instrument line: galex_nuv_mcp_photon_counting
- Archive collection: stpubdata.s3.amazonaws.com/galex
- Novelty evidence: novelty.py --terms galex finds nothing in the local recipes, staging, registry, ledger or downstream. The nearest 32-bit sky-image family is irsa_spherex_qr3_l2_spectral_image_f32 (calibrated_sky_image, dense noisy CCD-like floats). GALEX is a photon-counting MCP instrument whose maps are sparse count/exposure rational lattices: a structured float regime of the kind the campaign prioritizes over generic ~1.2x noisy floats. No registry history for GALEX.
- Homogeneity: One mission (GALEX), one band (NUV), one survey depth (MIS, ~1,500 s visits), one pipeline release (GR6), one product type (single-visit -nd-int). FUV is excluded: its probed map was 79.1% zeros, close to the fill-warning line and a different sparsity regime. AIS/DIS depths and coadds are excluded too. The NUV probe of central rows 1890-2490 shows 27.4% zeros (mostly outside the circular field) and 30,718 distinct values in 600 rows. The probed FUV map of the same visit had 18,310 distinct values over the full image, with nonzero values on per-pixel k/rrhr lattices (e.g. 0.000630, 0.000629, ...).
- Risks: (1) Strict v2 might pair this with other 'integer count x per-pixel factor' families, notably the pending EMPIAR-10428 K2 gain-normalized counting frames (count x gain factor, ~50% zeros); the GALEX divisor is an exposure map rather than a gain map, and its sparsity is lower, but bytes decide. (2) Because of the 1 GB cap only about 15 natural 59 MB samples fit. That is below the soft 20, although the source offers thousands of visits; the alternative is accepting fewer but complete records. (3) The zeros outside the circular FOV (~21% of the square) are a constant region. They are native data, not fill. (4) The GR6 vs GR7 directory trees overlap; pin GR6 keys with size and ETag.
- Probe evidence: S3 listing walked galex/GR6/pipe/01-vsn/<tile>/d/00-visits/0001-img/07-try/ and lists -nd-int.fits.gz (16,220,764 B), -fd-int.fits.gz (10,806,373 B), cnt, rrhr and other files. Full FUV -fd-int download (10.8 MB) showed BITPIX -32, 3840x3840, EXPTIME 1677.05, 79.1% zeros, 18,310 distinct values. A 12 MB gzip-prefix range read of -nd-int decoded 2,490 rows; central rows had 27.4% zeros and 30,718 distinct values. The MAST data-use page quotes CC0.

Proposed by the autocollect scout on 2026-12-21 (transcript `.data/pipeline/logs/scout_32bit/scout.20261221_071601_305208.jsonl`).
