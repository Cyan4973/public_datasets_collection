# DARPA Invisible Headlights Off-Road Dataset (Kitware, AWS Open Data ihdataset-01, CC BY 4.0), September 2020 Campaign: Native 8-bit Narrowband Mid-Wave-Infrared (NBMWIR) Camera Clips. ENVI BSQ .raw, data type 1, 320x240, 99-100 frames per step, all 29 NBMWIR step files (Paths 1-8, including the _7deg pointing variants), Frame-Major Row-Major as Stored, One Step Clip per Sample, UInt8

- Candidate id: `darpa_ih_nbmwir_narrowband_mwir_clip_frames_u8`
- Width: uint8
- Quantity: Native 8-bit counts of a narrowband MWIR thermal camera on an off-road vehicle sensor rig (night/low-light navigation research), as stored in the ENVI BSQ cube. Bands are consecutive video frames.
- Source: https://registry.opendata.aws/darpa-invisible-headlights/
- Resources: https://ihdataset-01.s3.amazonaws.com/IHTest_202009_DistStA/Path1_DistStA/Path1_Step1_DistStA/IHTest_202009_Path1_Step1_NBMWIR_DistStA.raw, https://ihdataset-01.s3.amazonaws.com/IHTest_202009_DistStA/Path3_DistStA/Path3_Step1_DistStA/IHTest_202009_Path3_Step1_NBMWIR_7deg_DistStA.hdr, https://ihdataset-01.s3.amazonaws.com/?list-type=2&prefix=IHTest_202009_DistStA/
- License: CC BY 4.0
- License evidence: https://raw.githubusercontent.com/awslabs/open-data-registry/main/datasets/darpa-invisible-headlights.yaml
- License quote: This work is licensed under CC BY 4.0. This dataset was developed with funding from the Defense Advanced Research Projects Agency (DARPA). Distribution Statement A: Approved for public release. Distribution is unlimited.
- Natural record: One step file: the complete NBMWIR clip of one path step (one ENVI .raw cube of 99 or 100 frames of 320x240).
- Estimated samples: 29
- Estimated primary values: 220,800,000
- Estimated download bytes: 220,800,000
- Estimated primary bytes: 220,800,000
- Decode path: List the IHTest_202009_DistStA prefix and select keys matching *_NBMWIR*_DistStA.raw with their .hdr. There are 29 files, 220,800,000 bytes in total. Parse each ENVI header in pure stdlib: assert samples=320, lines=240, data type=1, interleave=BSQ, header offset=0, and size = 76800*bands. Copy the bytes unchanged as uint8, frame-major. No container wrapping: ENVI .raw is headerless raw uint8. Pin ETags and sizes.
- Novelty kind: new_source
- Measurement type: mwir_camera_frame
- Instrument line: DARPA Invisible Headlights vehicle sensor rig, narrowband MWIR camera (320x240, 8-bit)
- Archive collection: aws_open_data_darpa_invisible_headlights
- Novelty evidence: The only recipe from this archive is darpa_ih_bbswir_ingaas_frames_u16. It is a different sensor, different files (April 2021 BBSWIR .bsq), a different width and a different quantity, so this is not a column slice of an ingested file. There is no MWIR camera family at any width. thermal_camera_image has only FLIR Vue u16 and the citrusfarm FLIR ADK LWIR AGC u8. Strict v2 probe (/tmp wrapper, 8 frames from 4 files spread over the campaign): verdict OK, nearest polar_vis_earth_camera_uv_image_counts_u8 at fdist 0.293 (d_bf 8.0%). Next were librequake lightmap at 0.321 and THEMIS FBK at 0.326. citrusfarm thermal did not appear among the nearest neighbours.
- Homogeneity: Every file comes from the same NBMWIR camera, 320x240 8-bit, one campaign (2020-09), and the same ENVI export. The 25 '_7deg' files differ only in the rig pointing angle named in the file name. The per-step brightness offset varies with scene (mode 12-71 across probes). This is real scene/illumination variation, not a different scale.
- Risks: Small population: 29 samples (the whole NBMWIR population; acceptable per the ~20 guidance). The sensor is undocumented beyond the headers ('sensor type = Unknown'). The narrowband MWIR identification rests on the file naming (NBMWIR) and the Kitware dataset description. Values reach 0 and 255 (saturation is kept as stored). One file has 100 bands and the rest 99, which is fine because the header is parsed per file. It is the same archive as an accepted u16 recipe, so the judge should confirm that a different sensor/file counts as a new family, not a slice.
- Probe evidence: Full bucket listing (109,858 keys) on 2026-12-25: 29 NBMWIR .raw files (28 x 7,603,200 B and 1 x 7,680,000 B), 220.8 MB in total. Headers: samples=320, lines=240, bands=99, data type=1, BSQ, byte order 0. Range-fetched frames 10 and 60 of 4 files (614 KB): 256 distinct values each, full 0..255 range, xz ratio 1.61-1.76. Strict v2 probe: OK, best_bf 1.727, top_op zl.delta_int, gap -0.43%, mode_share 0.03.

Proposed by the autocollect scout on 2026-12-25 (transcript `.data/pipeline/logs/scout_8bit/scout.20261225_022734_293542.jsonl`).
