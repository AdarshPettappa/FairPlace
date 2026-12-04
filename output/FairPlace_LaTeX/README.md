# FairPlace final report — Overleaf package

Upload the ZIP with **New Project → Upload Project** in Overleaf. Set `main.tex`
as the main document. Select **XeLaTeX** under Menu → Compiler, then Recompile.
It uses standard packages and BibTeX. The supplied PDF was compiled locally with
Tectonic/XeTeX; changing fonts, compiler, or layout may change the page count.

The verified compiled report is **11 pages including references** (10-point, two-column format).

The paper is a generic two-column conference-style submission, not a claim of
acceptance at a named venue. The bibliography is `references.bib`; figures and
generated table rows use relative paths. No shell escape or API key is required.

Contents:

* `main.tex`: editable manuscript.
* `references.bib`: research papers and primary-source documentation.
* `figures/`: publication-sized 300-dpi plots, maps, and an architecture diagram.
* `tables/`: numeric rows generated from saved research measurements.
* `evidence/`: result CSVs, curated measurements and dated engineering diagnostics.
* `main.pdf`: compiled reference copy.

The measurements are the corrected Dearborn study. The original walking penalty
is described as a diagnosed and corrected artifact, not as a real four-hour trip.
The current test audit was refreshed for this report; older live-system and
provider measurements retain their original dates. A local production restart/
proxy test passed. A Docker build and public deployment have not been verified
in the development environment and are explicitly identified as pending.

The research artifact is in `fairplace/data/studies/dearborn` in the project
workspace; `scripts/build_paper_assets.py` regenerates figures and table rows.
The package excludes API credentials, environment files, runtime databases,
dependency folders, private household records, and unrelated project material.
