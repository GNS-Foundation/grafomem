# Note on sources cited by these artifacts

`phase1_article10_dossier.json`, `phase1_gcrumbs_chain.json` and `phase2_composition.json` cite
`grafomem-cloud-whitepaper-v1.3.md` as one of the documents ingested in the May 2026 runs.

That whitepaper is internal Ulissy product material (ADR-0005, ADR-0012). It was removed from this
repository and now lives in a private Ulissy repository.

The artifacts are left unchanged on purpose:

- `phase1_gcrumbs_chain.json` is a signed hash chain. The filename is part of signed payloads, and
  `tests/test_gcrumbs_b0.py` recomputes every hash, link and signature. Editing it would break the
  record and the test.
- The artifacts hold only the filename and a content hash of the document, never its text.

Re-running `run_phase1.py` / `run_phase2.py` today produces a new record, signed with a fresh key,
over the current `docs/` folder. It does not reproduce these artifacts.
