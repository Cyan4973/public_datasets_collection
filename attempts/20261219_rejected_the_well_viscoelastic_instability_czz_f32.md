# the_well_viscoelastic_instability_czz_f32

- Date: 2026-12-19
- Status: rejected
- Candidate dataset: The Well (Polymathic AI, CC BY 4.0) Viscoelastic Instability: 2-D FENE-P Polymer-Solution Channel Flow (Arrowhead, Chaotic Arrowhead, EIT and Transition Regimes), Out-of-Plane Polymer Conformation-Tensor Component c_zz per Saved Time Step (512x512), Native Float32
- Source: https://huggingface.co/datasets/polymathic-ai/viscoelastic_instability
- Why it looked promising: see `pipeline/cards/the_well_viscoelastic_instability_czz_f32.md`
- Failure class: autocollect driver limit
- What happened: byte-level breadth (Strict v2): every primary series is feature- and compression-equivalent to an existing family: viscoelastic_channel_czz_f32 ~ local:weatherbench2_era5_pressure_level_fields_f32:era5_temperature_pressure_levels_f32 (fdist 0.1263, d_bf 0.0101, c_top3 0.0475, gap -3.94% vs -2.77%)
- Evidence:
  - 2026-12-19T18:05:56 proposed: {"log": ".data/pipeline/logs/scout_32bit/scout.20261219_174528_744068.jsonl"}
  - 2026-12-19T18:09:02 screened: {"decision": "approve", "reason": "New quantity: FENE-P polymer conformation tensor c_zz. novelty.py finds no recipe, registry, ledger or downstream match, only sibling Well datasets on the same host. HF API at pinned sha cf278827760865b35ae89326f919bb85abc49372 shows cc-by-4.0, not gated. One-byte
  - 2026-12-19T18:24:49 builder: {"phase": "author", "status": "ready_for_download", "log": ".data/pipeline/logs/the_well_viscoelastic_instability_czz_f32/builder.20261219_180903_331442.jsonl", "cost": 4.0877704}
  - 2026-12-19T18:35:54 download: {"rc": 0, "reason": "", "bytes": 448887153, "log": ".data/pipeline/logs/the_well_viscoelastic_instability_czz_f32/download.20261219_182537.log"}
  - 2026-12-19T18:44:30 builder: {"phase": "build", "status": "ready_for_judge", "log": ".data/pipeline/logs/the_well_viscoelastic_instability_czz_f32/builder.20261219_183554_946979.jsonl", "cost": 0.3794838000000001}
  - 2026-12-19T18:47:41 rebuild: {"ok": true}
- Logs: `.data/pipeline/logs/the_well_viscoelastic_instability_czz_f32/`, `.data/logs/the_well_viscoelastic_instability_czz_f32/`
- Decision: rejected
- Retry conditions: Retry only with material whose bytes differ measurably under Strict v2 (NumericFeaturesV2 + depth-3 OpenZL codec profile) from all existing families.
