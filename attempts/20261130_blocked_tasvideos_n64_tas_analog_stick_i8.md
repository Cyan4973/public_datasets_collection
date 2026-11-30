# tasvideos_n64_tas_analog_stick_i8

- Date: 2026-11-30
- Status: blocked
- Candidate dataset: TASVideos published Nintendo 64 TAS movies, controller-1 analog stick X/Y as interleaved int8, one sample per movie
- Source: https://tasvideos.org/api/v1/publications?systems=N64 and https://tasvideos.org/<id>M?handler=Download
- Why it looked promising: new modality (frame-locked game controller input). The data is native signed 8-bit. The content license is CC BY 2.0 (https://tasvideos.org/SiteLicense: "All content on the site is under the Creative Commons Attribution 2.0 license."). About 102 parseable movies, 17.7M frames, roughly 35 MB of int8, from a download of only a few MB.
- Failure class: access policy / operator refusal of automated and AI-training collection
- What happened: the license check during the author phase found two problems. (1) robots.txt applies `Disallow: /*?handler=Download` and `Crawl-delay: 60` to all user agents. That handler is the only way to get the movie files. (2) A separate robots group of about 170 AI and data crawlers gets `Disallow: /`. It includes anthropic-ai, ClaudeBot, Claude-Code, CCBot, AI2Bot-Dolma and Applebot-Extended. (3) https://tasvideos.org/AIPolicy (linked from SiteRules, the site's Terms link) says "TASVideos does not support generative AI and LLM usage" and cites "the ethical concerns of data-scraping for model training". Its definition of AI covers "any form of deep learning". CC BY 2.0 legally allows reuse, but a scripted bulk download of these files to train a Transformer goes directly against the operator's stated access policy. I wrote no recipe.
- Evidence: robots.txt, SiteLicense, SiteRules and AIPolicy were all fetched live on 2026-11-30. Scratch copies are in /tmp/autocollect/tasvideos_n64_tas_analog_stick_i8/.
- Technical notes, for any retry:
  - The API lists 105 current N64 publications (62 bk2, 40 m64, 2 bkm, 1 gzm); page 3 is empty.
  - Download zips are byte-identical on repeat requests, and the Range header is ignored.
  - m64 (all version 3 in the sample): controller data starts at 0x400. The u32 at 0x18 is the number of 4-byte input words across all present controllers (frames = value / controller count). Files often carry leftover re-record data past that count; 2518 has 325,248 extra words. The `(file_len - 0x400) % stride` check is therefore invalid; use the 0x18 count.
  - bk2: the LogKey layout varies (the Ares64 core omits the A-direction keys) and some files have an `[Input]` line first. Axis fields are comma-terminated and buttons take one character each, so parse by key name.
  - m64 records one row per controller poll; bk2 records one row per emulated frame, including lag frames.
- Logs: none (no download.sh was run)
- Decision: abandon as blocked, so as not to override robots.txt and the operator's explicit stance against AI training.
- Retry conditions: TASVideos (or a mirror it authorizes) publishes a bulk dump of publication movie files that robots.txt or a terms page explicitly allows for automated download, and the site's policy no longer objects to use for ML training.
