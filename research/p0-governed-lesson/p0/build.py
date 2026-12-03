"""Write the frozen corpus files: corpus/manifest.json and corpus/prompts/<display_id>.md.

`python -m p0.build` regenerates them; CI checks the committed files equal a fresh build.
The manifest is for the runner and evaluator; only a prompt file is ever shown to the model.
"""

from __future__ import annotations

import json
import sys
from pathlib import Path

from . import CORPUS_VERSION
from .prompts import display_id, render
from .spec import corpus_digest, generate

ROOT = Path(__file__).resolve().parent.parent / "corpus"


def build(root: Path = ROOT) -> dict:
    tasks = generate()
    (root / "prompts").mkdir(parents=True, exist_ok=True)
    rows = []
    for t in tasks:
        did = display_id(t)
        (root / "prompts" / f"{did}.md").write_text(render(t))
        rows.append({"display_id": did, **t.to_json()})
    manifest = {"corpus_version": CORPUS_VERSION, "corpus_digest": corpus_digest(tasks),
                "master_seed": 20261203, "tasks": rows}
    (root / "manifest.json").write_text(json.dumps(manifest, indent=2, sort_keys=True) + "\n")
    return manifest


if __name__ == "__main__":
    m = build(Path(sys.argv[1]) if len(sys.argv) > 1 else ROOT)
    print(f"{len(m['tasks'])} tasks, digest {m['corpus_digest']}")
