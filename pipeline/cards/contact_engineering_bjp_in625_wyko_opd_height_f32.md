# contact.engineering BJP Inconel 625 Sintering Series: Bruker Contour GT-I White-Light Interferometric Surface Topography Height Maps (1280x960), Native Float32 Wyko OPD 'Raw' Block

- Candidate id: `contact_engineering_bjp_in625_wyko_opd_height_f32`
- Width: float32
- Quantity: Optical-path-difference surface height per pixel, measured by white-light/phase-shift interferometry (Bruker Contour GT-I, Wyko OPD format). The 'Raw' array is float32 in instrument units (scaled to µm by the Wavelength/height_scale metadata). Bad pixels use the OPD invalid sentinel (>1e37).
- Source: https://contact.engineering/go/publication/207/
- Resources: https://contact.engineering/manager/api/surface/?limit=100, https://contact.engineering/go/publication/207/, https://contact.engineering/go/publication/214/
- License: CC BY 4.0 (per publication; publications 207-214)
- License evidence: https://contact.engineering/go/publication/207/
- License quote: Publication JSON for 'BJP Inconel 625: Green Sample (Traditional Techniques)' (DOI 10.57703/ce-zrz5d): "license":"ccby-4.0". The same ccby-4.0 value was checked on publications 210 and 214.
- Natural record: One topography measurement (one .OPD file, a 1280x960 float32 height map) of a binder-jet-printed Inconel 625 surface at a given sintering state and objective.
- Estimated samples: 127
- Estimated primary values: 156,000,000
- Estimated download bytes: 785,000,000
- Estimated primary bytes: 624,000,000
- Decode path: Wyko OPD: a 2-byte header, then a directory of 24-byte entries <16s name, int16 type, int32 size, uint16 flags>. The first entry is 'Directory' with size = 24 × count, and blocks follow in directory order. Block 'Raw' (type 3) is int16 xsize, ysize, elemsize (4 → float32) followed by xsize×ysize '<f' values. Verified in pure stdlib on a real file. Discovery: page the contact.engineering REST API (manager/api/surface/?limit=100, 388 surfaces), keep topography_set entries with datafile_format=='opd' and instrument_name=='Bruker Contour GT-I' whose surface.publication is one of 207-214, and take datafile.file. That URL is a signed S3 link (s3.bwsfs.uni-freiburg.de, expiry ~1 year) regenerated on each API call, so download.sh must re-query the API for URLs and then curl the files.
- Novelty kind: new_modality
- Measurement type: surface_topography_height_map
- Instrument line: Bruker Contour GT-I white-light interferometric optical profiler (Wyko OPD)
- Archive collection: contact_engineering_topobank
- Novelty evidence: novelty.py --url contact.engineering --terms topography profilometer 'white light' interferometry: no URL matches; term hits are only planetary/terrestrial DEMs and lidar. The vocabulary has dem_elevation_raster (km-scale terrain, i16) and pbr_texture_map displacement (u16 artist textures), but no metrology surface topography. These are µm-scale engineering-surface roughness maps of sintered powder metal: rough, fractal, high-entropy (946,854 unique values in 1.23M pixels), unlike smooth DEMs.
- Homogeneity: One instrument (Bruker Contour GT-I), one file format and native dtype, one research series (8 linked CC BY publications on BJP Inconel 625 green/sintered samples, all 1280x960). Objectives differ (field sizes ~95 µm, ~472 µm and stitched ~2 mm) but the height quantity and units are the same. If the judge wants tighter homogeneity, restrict to one objective (the 44 or 37 maps at a single height_scale). Do not mix in the 'optical profilometer' patterned-surface set (pubs 115-119) or other instruments and formats on the platform.
- Risks: (1) Contour/height maps might be judged near an existing smooth raster family (ITS_LIVE and swissALTI3D were flagged). These maps are much rougher, so the risk is moderate. (2) Signed URLs must be regenerated at download time, so this is an API-dependent recipe. (3) 71 of 127 maps have some undefined pixels: keep the native sentinel and document it, or emit valid pixels only. (4) 43 maps report unit 'mm' versus 84 'µm' in metadata, a display-unit difference; the raw OPD values and wavelength scaling should be checked for consistency across sets.
- Probe evidence: API GET manager/api/surface/?limit=100 (paged) returned 388 surfaces with 4,385 topographies. Group (opd, Bruker Contour GT-I): 127 topographies on 8 surfaces, all 1280x960, publications 207-214. Fetched one datafile (25x_loc1_TgeiaTh.OPD, 6,171,015 B, HTTP 200). Directory parse: Raw type 3 size 4,915,206 = 6 + 1280×960×4; elemsize 4. Values -2832.28..-727.65, 1,228,780 of 1,228,800 valid, 946,854 unique. Wavelength block 72.10, Pixel_size 0.0015, Magnification 2.494.

Proposed by the autocollect scout on 2026-11-30 (transcript `.data/pipeline/logs/scout_32bit/scout.20261130_062913_212318.jsonl`).
