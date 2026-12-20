# massive_msv000087941_autoflex_linear_fid_counts_i32

- Date: 2026-12-20
- Status: blocked
- Candidate dataset: MassIVE MSV000087941. Raw Bruker Autoflex Speed linear-mode MALDI-TOF fid files (`1SLin/fid`), each 168,616 bytes = 42,154 int32 values stored little-endian. The plan was to emit each fid whole, as one int32 sample per spot.
- Source: the MassIVE ProteoSAFe DownloadResultFile servlet (massive.ucsd.edu). The license is CC0 1.0 Universal, as stated on the dataset page.
- Why it looked promising: an int32 TOF detector count trace with a permissive license, 2,294 eligible files across 10 date folders, and peaks up to about 270k counts, so the int32 width is real.
- Failure class: source access / rate limiting (Apache mod_qos returns HTTP 429).
- What happened: in the driver's 6 h window, download.sh fetched 12 of 400 pinned fids and 1 of 10 acqus files, 2,124,875 bytes in total. Requests started 35 s apart, and each 429 widened the spacing by 5 s, up to 75 s. Even at 75 s spacing, most fids needed 3 to 12 back-offs of 150 to 900 s each. One fid (2017_07_26__0_H6__1) was still blocked after 12 attempts spread over 2.25 h. At about 2 fids per hour, the planned 400 would take about 200 h. There are no alternative routes: massive-ftp.ucsd.edu does not resolve without the proxy and gets a 503 through it (re-probed 2026-12-20), and the GNPS2 dashboard resolves to the same servlet. In addition, 5 of the 12 fids fetched (maxima 32,801 / 56,306 / 44,279 / 37,740 / 18,511) would fail the int32 rule (maximum must exceed 65,535), so the yield after exclusion is about 60%.
- Evidence: `.data/pipeline/logs/massive_msv000087941_autoflex_linear_fid_counts_i32/download.20261220_021530.log` (the run ended with rc=-15 when it hit the time limit); the recipe is in `staging/massive_msv000087941_autoflex_linear_fid_counts_i32/`.
- Logs: `.data/pipeline/logs/massive_msv000087941_autoflex_linear_fid_counts_i32/`, `.data/logs/massive_msv000087941_autoflex_linear_fid_counts_i32/`
- Decision: abandon as blocked. Reducing the scope to what the throttle allows (a few dozen 168 KB spectra, about a third of which fail the int32 rule) would be too thin, and Strict v2 similarity to the previously rejected Bruker flex MSI attempt is an added risk.
- Retry conditions: MassIVE offers an unthrottled bulk route that is reachable anonymously from this environment (FTP or HTTPS mirror, a zip or tar of the dataset, or a raised mod_qos limit), or the same Autoflex linear fid data shows up on another open host (Zenodo, PRIDE, Figshare).
