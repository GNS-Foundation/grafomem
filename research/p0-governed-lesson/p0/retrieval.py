"""Arm A1: strong static retrieval (SPEC §4). Top-k from a manual corpus through GRAFOMEM's
`vector_only` backend with its pinned embedder (BGE-small-en-v1.5, exact cosine).

The corpus holds every lesson verbatim, an API doc for each of the 12 API families, and general
notes. K is set so that the lesson is retrieved for every held-out task that has one: A1 is meant to
be a strong baseline (SPEC §11 Amendment 3). The query is the full task prompt. Retrieval is deterministic, so it is done once
and frozen in retrieval/a1.json: what A1 will see is fixed and reviewable before any run, and a run
needs no embedding model. Loading fails if the corpus or a prompt changed since.

  python -m p0.retrieval --check   compare a fresh retrieval with the frozen file
  python -m p0.retrieval --build   rewrite the frozen file
Both need numpy and either sentence-transformers or --onnx DIR (model.onnx and tokenizer.json
from the same model repository, read with onnxruntime and tokenizers<1).
"""

from __future__ import annotations

import argparse
import hashlib
import json
import sys
from pathlib import Path

from . import lessons
from .prompts import _api_doc, render
from .spec import TaskSpec, generate

FROZEN = Path(__file__).resolve().parent.parent / "retrieval" / "a1.json"
MODEL = "BAAI/bge-small-en-v1.5"
K = 5

GENERAL_NOTES = [
    "Use `urllib.request.Request` with an explicit `method` when a call is not a plain GET.",
    "Set a timeout on every HTTP call so that a stalled server cannot hang the whole job.",
    "Join a base URL and a path with care: strip a trailing slash from the base before adding the path.",
    "Percent-encode query values with `urllib.parse.urlencode` instead of building the string by hand.",
    "Keep client functions free of global state so that two calls cannot affect each other.",
    "Raise an exception with the status code and the response body when a request fails for good.",
    "Decode JSON as UTF-8. Do not rely on the platform's default encoding.",
    "Write small helper functions for sending requests, and keep parsing separate from transport.",
    "Compare numbers as numbers: ids that look numeric may still be strings in the JSON body.",
    "Type hints on public functions make a client easier to read and to check.",
    "Prefer returning plain dicts and lists over custom classes in small scripts.",
    "Log the URL and the status of each request while developing, and remove the logging afterwards.",
]


class RetrievalError(RuntimeError):
    pass


def corpus() -> list[tuple[str, str]]:
    docs = [(f"lesson:{x.lesson_id}", x.statement) for x in lessons.load()]
    seen = set()
    for t in generate():
        if t.role in ("formation", "oos") and t.family not in seen:
            seen.add(t.family)
            docs.append((f"api:{t.family}", f"{t.family.title()} API\n\n{_api_doc(t)}"))
    return docs + [(f"note:{i:02d}", n) for i, n in enumerate(GENERAL_NOTES, 1)]


def _sha(text: str) -> str:
    return hashlib.sha256(text.encode()).hexdigest()


def corpus_sha256() -> str:
    return _sha(json.dumps(corpus(), ensure_ascii=False))


def build(embed_fn) -> dict:
    from .store import _aml
    _, interface, _ = _aml()
    from aml.backends.vector_only import REFERENCE_MODEL, VectorOnlyBackend
    assert REFERENCE_MODEL == MODEL
    b, ids = VectorOnlyBackend(embed_fn=embed_fn), {}
    for doc_id, text in corpus():
        ids[b.write(text, interface.WriteOptions())] = doc_id
    rows = {}
    for t in generate():
        q = render(t)
        hits = b.retrieve(q, interface.RetrieveOptions())[:K]
        rows[t.task_id] = {"query_sha256": _sha(q), "docs": [ids[m.ref] for m in hits]}
    return {"model": MODEL, "backend": "vector_only", "k": K, "corpus_sha256": corpus_sha256(), "tasks": rows}


def frozen(path: Path | None = None) -> dict:
    d = json.loads(Path(path or FROZEN).read_text(encoding="utf-8"))
    if (d["model"], d["k"], d["corpus_sha256"]) != (MODEL, K, corpus_sha256()):
        raise RetrievalError("retrieval/a1.json was built from another corpus, model or k; rebuild it")
    return d


def retrieved(spec: TaskSpec, path: Path | None = None) -> tuple[str, dict]:
    d = frozen(path)
    row = d["tasks"][spec.task_id]
    if row["query_sha256"] != _sha(render(spec)):
        raise RetrievalError(f"{spec.task_id}: the prompt changed since retrieval/a1.json was built")
    docs = dict(corpus())
    text = "\n\n".join(docs[i] for i in row["docs"])
    return text, {"supplied": "retrieval", "docs": row["docs"], "supplied_sha256": _sha(text),
                  "reason": f"top {K} by cosine, {MODEL}", "corpus_sha256": d["corpus_sha256"]}


def onnx_embedder(folder: Path):
    """BGE-small as its model card defines it: first-position pooling, then L2-normalised."""
    import numpy as np
    import onnxruntime
    from tokenizers import Tokenizer
    tok = Tokenizer.from_file(str(folder / "tokenizer.json"))
    tok.enable_truncation(512)
    sess = onnxruntime.InferenceSession(str(folder / "model.onnx"), providers=["CPUExecutionProvider"])

    def embed(texts):
        out = []
        for t in texts:
            e = tok.encode(t)
            feed = {"input_ids": [e.ids], "attention_mask": [e.attention_mask], "token_type_ids": [e.type_ids]}
            v = sess.run(None, {k: np.asarray(x, dtype=np.int64) for k, x in feed.items()})[0][0, 0]
            out.append(v / np.linalg.norm(v))
        return np.asarray(out, dtype=np.float32)
    return embed


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(prog="python -m p0.retrieval")
    g = ap.add_mutually_exclusive_group(required=True)
    g.add_argument("--build", action="store_true")
    g.add_argument("--check", action="store_true")
    ap.add_argument("--onnx", type=Path)
    a = ap.parse_args(argv)
    d = build(onnx_embedder(a.onnx) if a.onnx else None)
    if a.build:
        FROZEN.parent.mkdir(exist_ok=True)
        FROZEN.write_text(json.dumps(d, indent=1) + "\n")
        print(f"wrote {FROZEN}")
        return 0
    same = d == frozen()
    print("same as the frozen file" if same else "DIFFERS from the frozen file")
    return 0 if same else 1


if __name__ == "__main__":
    sys.exit(main())
