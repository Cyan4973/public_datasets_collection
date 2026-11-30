# Safecast bGeigie Nano Mobile Radiation Survey Logs: Native 60-s Geiger Counts-Per-Minute (LND7317 pancake tube) per Drive Log, UInt8

- Candidate id: `safecast_bgeigie_nano_cpm_u8`
- Width: uint8
- Quantity: Ionizing-radiation count rate: the device-reported counts per minute (CPM, a sliding 60 s window on the LND7317 Geiger-Mueller tube), logged every 5 s along a vehicle or walking survey track.
- Source: https://safecast.org/data/
- Resources: https://api.safecast.org/bgeigie_imports.json?page=1&per_page=25&status=done, https://safecastapi-imports-production-us-west-2.s3.amazonaws.com/uploads/bgeigie_import/source/13053/21000706.LOG
- License: CC0 1.0 (public domain designation)
- License evidence: https://safecast.org/data/
- License quote: Safecast data is published under a CC0 designation This is a public domain designation and means the data is free and open for anyone to use under any circumstance.
- Natural record: One bGeigie Nano drive or survey log (one approved bGeigie import): the CPM field (4th comma-separated field) of every $BNRDD line, in file order. A log is retained when it has >=1000 $BNRDD lines and every CPM is an integer 0..255. Logs with any CPM >255 are excluded rather than clamped (SNOTEL precedent).
- Estimated samples: 1,500
- Estimated primary values: 9,000,000
- Estimated download bytes: 900,000,000
- Estimated primary bytes: 9,000,000
- Decode path: Paginate api.safecast.org/bgeigie_imports.json (status=done, approved; 25 per page, >15,000 imports) with curl to get source.url, md5sum and lines_count. curl each .LOG from the public S3 bucket and check its md5. Python reads lines starting with '$BNRDD', splits on ',' and takes int(field[3]) as CPM; firmware header lines ('# ...') are skipped. Checked on 3 logs (4,305 / 7,078 / 19,658 lines; CPM medians 27-34, max 63).
- Novelty kind: new_modality
- Measurement type: ionizing_radiation_count_rate
- Instrument line: safecast_bgeigie_nano_lnd7317
- Archive collection: api.safecast.org
- Novelty evidence: novelty.py --vocabulary has no ionizing-radiation dose or count-rate type. novelty.py --url api.safecast.org --terms safecast bgeigie radiation: no URL, recipe, registry, ledger or downstream match; the only hits are generic 'radiation' matches on solar-flux and FPAR recipes. Read-only zlsim feature probe on the CPM series of 3 logs: nearest local ooi_ce02shbp vel3d_beam_amplitude_u8 0.083, material_roughness_u8 0.084, statlog landsat green 0.087. All are above 0.05, so OK is expected. The raw 5-second count field was also probed and is redundant (0.029 to nicer_rawy_u8), so it is deliberately excluded.
- Homogeneity: Restrict to the bGeigie Nano ($BNRDD sentence, LND7317 tube, same conversion of ~334 CPM per uSv/h). Exclude the bGeigie Mini ($BMRDD) and other devices so the family is one detector and firmware regime: one quantity (CPM), one cadence (5 s log interval), CPM <=255 (background to moderate levels).
- Risks: CPM is a 60 s sliding sum computed on the device. It is the instrument's primary logged output, not a local transform, but the judge may ask whether it counts as derived. Excluding logs with CPM >255 biases the family toward background areas, which must be documented. The API returns only 25 imports per page, so the recipe needs hundreds of cheap metadata calls. Logs contain volunteer GPS tracks; only CPM is kept, and no coordinates or names are emitted. Some logs may be re-uploads, so dedupe by md5sum.
- Probe evidence: API pages 1, 100, 300 and 600 (per_page=25) all returned imports with S3 source URLs; ids reach ~30,805 by 2017. Three small logs (0.37-1.8 MB) were downloaded to /tmp: firmware 1.3.9 headers, $BMRDD and $BNRDD sentences parsed. License quote fetched from safecast.org/data/.

Proposed by the autocollect scout on 2026-11-29 (transcript `.data/pipeline/logs/scout_8bit/scout.20261129_222904_792847.jsonl`).
