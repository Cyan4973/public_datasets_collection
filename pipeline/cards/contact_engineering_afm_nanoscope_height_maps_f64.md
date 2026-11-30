# contact.engineering Published Surface Topographies: Bruker/Veeco Nanoscope AFM 2-D Height Maps (plane-detrended 'squeezed' NetCDF heights), CC BY 4.0 / CC0, Native Float64

- Candidate id: `contact_engineering_afm_nanoscope_height_maps_f64`
- Width: float64
- Quantity: Surface height z(x,y) measured by atomic force microscopy (contact-based scanning probe) on engineering and material surfaces, after the uploader-declared plane ('height') detrend. Stored as NetCDF NC_DOUBLE 'heights' (unit attribute per file: nm/um/m).
- Source: https://contact.engineering/
- Resources: https://contact.engineering/manager/api/surface/?limit=400, https://contact.engineering/go/publication/470/, https://contact.engineering/manager/api/topography/42155/
- License: Per-publication CC BY 4.0 (145 maps) or CC0 1.0 (16 maps). The recipe should keep only those two licenses and exclude CC BY-SA.
- License evidence: https://contact.engineering/go/publication/470/
- License quote: Each publication JSON carries a license field, e.g. publication 470: "license": "cc0-1.0". Across the 388 published surfaces the counts are {'ccby-4.0': 289, 'cc0-1.0': 68, 'ccbysa-4.0': 31}.
- Natural record: One AFM topography, i.e. one measured 2-D height map (mostly 512x512, some 1024x1024 or 256x256), from that topography's squeezed NetCDF.
- Estimated samples: 161
- Estimated primary values: 42,205,184
- Estimated download bytes: 345,000,000
- Estimated primary bytes: 337,641,472
- Decode path: Anonymous JSON API: GET /manager/api/surface/?limit=400 lists published surfaces with topography_set entries. Each entry gives datafile_format, instrument_type, detrend_mode, has_undefined_data, resolution_x/y, unit and a squeezed_datafile.file signed S3 URL (s3.bwsfs.uni-freiburg.de). Those URLs expire, so download.sh must re-query the API on every run. Publication JSON (surface.publication URL) gives the license. The squeezed file is NetCDF classic 64-bit-offset ('CDF\x02'), and a stdlib struct parser reads it: big-endian header, var 'heights' of type 6 (NC_DOUBLE), dims (x,y), contiguous at a header offset, attributes unit and _FillValue 999999. Byte-swap BE to LE. Filter: datafile_format=='di' AND instrument_type=='contact-based' AND detrend_mode=='height' AND has_undefined_data==False AND license in {ccby-4.0, cc0-1.0}. That gives 161 maps on 20 surfaces. Keep x/y coordinate vectors as auxiliary only.
- Novelty kind: new_modality
- Measurement type: surface_topography_height_map
- Instrument line: Bruker/Veeco Nanoscope atomic force microscopes (contact-based scanning probe)
- Archive collection: contact.engineering (TopoBank, Univ. Freiburg / Pastewka lab)
- Novelty evidence: novelty.py --url https://contact.engineering/ --terms topography afm roughness profilometer: no local, ledger or registry match for the source. The term hits are unrelated: an 8-bit Poly Haven material_roughness texture, MOLA planetary topography i16, and a lidar Y coordinate. --type surface_topography_height_map --archive contact.engineering: 0 / 0. The vocabulary has no scanning-probe or surface-metrology type; closest are pbr_texture_map (synthetic u16 texture displacement) and dem_elevation_raster (planetary/terrestrial DEM i16).
- Homogeneity: One instrument class: Bruker/Veeco Nanoscope (.di) AFMs such as Dimension V, Icon, Bioscope and Multimode 8. One acquisition modality (contact-based scanning probe) and one pipeline step (plane 'height' detrend), with no fill. Excluded: curvature-detrended, harmonic-filled, optical interferometers (opd/opdx/datx/vk) and 1-D stylus line scans, since those are other regimes. The unit attribute varies between files (nm vs um). The builder should record it per sample, and either keep one unit group or split it into a second series instead of rescaling.
- Risks: (1) The squeezed heights are the platform's derived artifact: raw instrument integer codes x scale, then plane detrend. They are a stable machine-facing representation (the platform's canonical analysis file), not a local remap. A second-difference test on a .di squeezed sample showed no integer lattice (19,055 distinct d2 values in 20,440), so the f64 mantissa is genuinely populated, but a judge may still debate width honesty. (2) Signed URLs expire, so download.sh must fetch fresh URLs through the API, pin topography ids and checksum the files. (3) 20 surfaces from a few research groups. Images on one surface are correlated but are distinct measurements. (4) The license must be re-checked per publication at download time.
- Probe evidence: API returned count=388 surfaces and 4,385 topographies anonymously (HTTP 200). I fetched all 388 publication JSONs for licenses. I range-read the first 256 KB of the squeezed files for formats di, ibw, gwy, datx, opdx and vk. All start with 'CDF\x02' and have a 'heights' var of type 6 (double). The .di sample (Bruker Dimension, 1024x1024, unit nm) had 20,000/20,000 distinct values and no zero low-bytes, e.g. 13.923092510181704, 13.20454627793869.

Proposed by the autocollect scout on 2026-11-30 (transcript `.data/pipeline/logs/scout_64bit/scout.20261130_044106_430245.jsonl`).
