# The Well (Polymathic AI) Active Matter: Continuum Simulations of Rod-Like Active Particles in Stokes Flow, Particle Concentration Field Snapshots (256x256 periodic, 45 activity/alignment parameter sets), Native Float32

- Candidate id: `the_well_active_matter_concentration_f32`
- Width: float32
- Quantity: Non-dimensional number concentration c(x,t) of active rod-like swimmers (Saintillan-Shelley continuum kinetic theory: concentration, orientation tensor D and Stokes velocity, solved pseudo-spectrally in double precision, stored float32). The field starts at exactly 1 and develops small active-turbulence fluctuations (about 1e-4 to 2e-2 around 1), so values straddle the 1.0 exponent boundary.
- Source: https://huggingface.co/datasets/polymathic-ai/active_matter
- Resources: https://huggingface.co/datasets/polymathic-ai/active_matter/resolve/dc3e9135a75b4e5a0d979086219fc97fe668f7a3/data/train/active_matter_L_10.0_zeta_1.0_alpha_-1.0.hdf5, https://huggingface.co/api/datasets/polymathic-ai/active_matter/tree/main/data/train, https://huggingface.co/datasets/polymathic-ai/active_matter/raw/main/README.md
- License: CC-BY-4.0
- License evidence: https://huggingface.co/datasets/polymathic-ai/active_matter/raw/main/README.md
- License quote: Dataset card YAML front matter: 'license: cc-by-4.0'. The HF API tags include 'license:cc-by-4.0'. Same The Well licensing as the three accepted Well recipes.
- Natural record: One saved concentration snapshot /t0_fields/concentration[traj, t]: 256x256 = 65,536 float32 values (262,144 B). Suggested selection: trajectory 0 of each of the 45 train parameter files (zeta in {1,3,...,17} x alpha in {-1..-5}, L=10) at 8 time indices from t=10 to t=80, giving 360 frames. Skip t<10, where c is still ~1 exactly.
- Estimated samples: 360
- Estimated primary values: 23,592,960
- Estimated download bytes: 95,000,000
- Estimated primary bytes: 94,371,840
- Decode path: Same Well HDF5 writer. Range-GET the 256 KB head and parse it with well_h5.py (pure stdlib). Probed on two files: /t0_fields/concentration shape (ntraj,81,256,256), contiguous, no filters, address 16,777,216. ntraj varies per file (3 at 738 MB, 4 at 973 MB, 5 at 1,199 MB, 1-2 for the small ones), so re-derive it per file. Frame offset = 16777216 + (traj*81 + t)*262144. Range-GET 262,144 B per frame; the bytes are LE float32.
- Novelty kind: new_quantity
- Measurement type: sim_active_matter_field
- Instrument line: saintillan_shelley_active_suspension
- Archive collection: huggingface.co/polymathic-ai
- Novelty evidence: novelty.py --terms 'active matter': no hits in recipes, registry, ledger or downstream. No active-matter or biological-swimmer continuum simulation exists in the vocabulary (sim_fluid_field, sim_reaction_diffusion_field and sim_acoustic_wavefield are different physics). Byte probes: zeta1/alpha-1 t60 has range 0.99925-1.00072, 15,165 distinct values, lzma 0.331, lanes [8.0,5.69,1.0,0.0]. zeta17/alpha-5 t70 has range 0.99969-1.00042, lzma 0.313. zeta17/alpha-5 t5 has range 0.982-1.021, lzma 0.53, lanes [8.0,7.99,2.52,0.0]. The near-unity narrow-band float straddling an exponent boundary has distinctive lane statistics.
- Homogeneity: One solver and model (Saintillan-Shelley active suspension, L=10 box, periodic, 256^2, dt 3.9e-4 s), one field (concentration), one unit (number density normalised to mean 1). Parameters zeta (alignment) and alpha (active dipole strength) change fluctuation amplitude but not the quantity or lattice. If the judge wants a tighter regime, restrict to one zeta row (5 alpha files, more frames per file).
- Risks: (1) Gate risk against the new RT candidate if both are built, since both have near-1 plateaus. They are mutually distinct (bimodal 0.6/1.0 3-D vs unimodal 1±1e-3 2-D), but the gate runs sequentially. (2) Low-amplitude frames carry about 15-17 effective bits. They are genuine double-to-float32 values, not codes, but a judge may question width honesty. (3) The Well archive is already used by 3 recipes. (4) The D/E tensor and velocity fields are excluded; D has a duplicated off-diagonal.
- Probe evidence: HF API 2026-11-30: active_matter sha dc3e9135a75b4e5a0d979086219fc97fe668f7a3, license tag cc-by-4.0, not gated. 45 train files (276-1,199 MB), 16 valid and 21 test files. well_h5 parses of zeta1/alpha-1 (738,197,504 B) and zeta17/alpha-5 (1,199,570,944 B) gave concentration (3,81,256,256) and (5,81,256,256) at address 16,777,216, layout class 1, no filters. Three 262,144 B frames were range-fetched and decoded (stats in novelty_evidence).

Proposed by the autocollect scout on 2026-11-30 (transcript `.data/pipeline/logs/scout_32bit/scout.20261130_214040_155098.jsonl`).
