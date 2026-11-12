# Changelog

## Unreleased — autonomous draft controller and Worker recovery

- Add `scripts/run_autonomous.py` as the explicit dual-account draft-only entry point with per-account pipeline run IDs, resume discovery, process lease, event journal, account state files, logs and final report.
- Separate verified Worker artifact readiness from remote Job completion using staged writes, ready markers, SHA-256 receipts and bounded Job reconciliation.
- Index pending Worker receipts globally so Translator artifacts outside the daily pipeline directory remain discoverable.
- Tighten translation numeric validation to exact token multiplicity.
- Wire native collection assignment to the confirmed UI sequence: Next → More Settings → Collection picker → exact existing option → confirm → save/reopen/read-back.
- Use exact-text defaults for the confirmed Chinese Next and More Settings labels, with uniqueness checks and local overrides.
- Keep ambiguous UI operations fail-closed and save local diagnostics.
- Enforce a draft-only autonomous contract: no public publication, scheduled publication, fan mass-send or external scheduling.
