"""The static index of arm S: P0's corpus, brought in line with this study's APIs, with the four old
lessons in it. Retrieval is deterministic, so it is done once and frozen in retrieval/static.json.
A run needs no embedding model.

retrieval/vectors.json holds the embedding of every text and prompt, so that the main arms can run
GRAFOMEM's own store code without the model.

  python -m wl.index --check --onnx DIR   compare fresh files with the frozen ones
  python -m wl.index --build --onnx DIR   rewrite them
Without --onnx it uses sentence-transformers. Both need numpy.
"""

from __future__ import annotations

import argparse
import base64
import json
import sys
from pathlib import Path

from p0 import retrieval as p0r
from p0.spec import TaskSpec

from . import ROOT, lessons
from .tasks import FAMILY, api_doc, generate, render

VECTORS = ROOT / "retrieval" / "vectors.json"
FROZEN = ROOT / "retrieval" / "static.json"
K = p0r.K


def corpus() -> list[tuple[str, str]]:
    """P0's documents, minus those on the two APIs that this study redefines (Parcelpost, Agendo)."""
    gone = {f"api:{f}" for f in FAMILY.values()} | {"lesson:" + x.lesson_id for x in p0r.lessons.load() if x.scope in FAMILY.values()}
    docs = [(i, x) for i, x in p0r.corpus() if i not in gone]
    first = {}
    for t in generate():
        first.setdefault(t.quirk, t)
    docs += [(f"api:{t.family}", f"{t.family.title()} API\n\n{api_doc(t)}") for t in first.values()]
    return docs + [(f"old:{c}", p.old) for c, p in lessons.load().items()]


def corpus_sha256() -> str:
    return p0r._sha(json.dumps(corpus(), ensure_ascii=False))


def build(embed_fn) -> dict:
    from p0.store import _aml
    _, interface, _ = _aml()
    from aml.backends.vector_only import REFERENCE_MODEL, VectorOnlyBackend
    assert REFERENCE_MODEL == p0r.MODEL
    b = VectorOnlyBackend(embed_fn=embed_fn)
    ids = {b.write(text, interface.WriteOptions()): i for i, text in corpus()}
    rows = {}
    for t in generate():
        hits = b.retrieve(render(t), interface.RetrieveOptions())[:K]
        rows[t.task_id] = {"query_sha256": p0r._sha(render(t)), "docs": [ids[m.ref] for m in hits]}
    return {"model": p0r.MODEL, "k": K, "corpus_sha256": corpus_sha256(), "tasks": rows}


def vectors(embed_fn) -> dict:
    texts = [x for _, x in corpus()] + [p.correction for p in lessons.load().values()] + [render(t) for t in generate()]
    return {"model": p0r.MODEL, "float32_base64": {
        p0r._sha(x): base64.b64encode(embed_fn([x])[0].astype("<f4").tobytes()).decode() for x in texts}}


def frozen_embedder():
    """Looks embeddings up. A text without a frozen one is an error, never a guess."""
    import numpy as np
    known = json.loads(VECTORS.read_text())["float32_base64"]
    return lambda texts: np.stack([np.frombuffer(base64.b64decode(known[p0r._sha(x)]), "<f4") for x in texts])


def retrieved(t: TaskSpec) -> tuple[str, list[str]]:
    d = json.loads(FROZEN.read_text(encoding="utf-8"))
    row = d["tasks"][t.task_id]
    if d["corpus_sha256"] != corpus_sha256() or row["query_sha256"] != p0r._sha(render(t)):
        raise p0r.RetrievalError("retrieval/static.json was built from other texts; rebuild it")
    docs = dict(corpus())
    return "\n\n".join(docs[i] for i in row["docs"]), row["docs"]


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(prog="python -m wl.index")
    g = ap.add_mutually_exclusive_group(required=True)
    g.add_argument("--build", action="store_true")
    g.add_argument("--check", action="store_true")
    ap.add_argument("--onnx", type=Path)
    a = ap.parse_args(argv)
    if a.onnx:
        embed = p0r.onnx_embedder(a.onnx)
    else:
        from p0.store import _aml
        _aml()
        from aml.backends.vector_only import _default_embedder
        embed = _default_embedder()
    d, v = build(embed), vectors(embed)
    if a.build:
        FROZEN.write_text(json.dumps(d, indent=1) + "\n")
        VECTORS.write_text(json.dumps(v, indent=1) + "\n")
        return 0
    same = d == json.loads(FROZEN.read_text(encoding="utf-8")) and v == json.loads(VECTORS.read_text())
    print("same as the frozen file" if same else "DIFFERS from the frozen file")
    return 0 if same else 1


if __name__ == "__main__":
    sys.exit(main())
