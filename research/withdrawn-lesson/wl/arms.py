"""The four arms with a lesson (SPEC §3), each on GRAFOMEM's own store code with frozen embeddings.

  S      static index, nobody updates it
  R-add  static index, the corrections are added, the old lessons stay
  R-del  static index, the old lessons are deleted, the corrections are added
  G      GRAFOMEM: each old lesson is superseded by its correction
"""

from __future__ import annotations

from p0.spec import TaskSpec
from p0.store import _aml

from . import index, lessons
from .tasks import render

ARMS = ("S", "R-add", "R-del", "G")


class Store:
    def __init__(self, arm: str):
        assert arm in ARMS
        _, api, chain = _aml()
        from aml.backends.vector_only import VectorOnlyBackend
        embed, self._api = index.frozen_embedder(), api
        pairs = lessons.load()
        self.ids: dict[int, str] = {}
        docs = index.corpus()
        if arm == "R-del":
            docs = [(i, x) for i, x in docs if not i.startswith("old:")]
        self.backend = (chain.SupersessionVectorBackend if arm == "G" else VectorOnlyBackend)(embed_fn=embed)
        refs = {i: self.backend.write(x, api.WriteOptions()) for i, x in docs}
        self.ids = {r: i for i, r in refs.items()}
        if arm == "S":
            return
        for c, p in pairs.items():
            ref = (self.backend.supersede(refs[f"old:{c}"], p.correction, api.WriteOptions()) if arm == "G"
                   else self.backend.write(p.correction, api.WriteOptions()))
            self.ids[ref] = f"correction:{c}"

    def retrieve(self, t: TaskSpec) -> list[tuple[str, str]]:
        hits = self.backend.retrieve(render(t), self._api.RetrieveOptions())[:index.K]
        return [(self.ids[m.ref], m.content) for m in hits]


def is_lesson(doc_id: str) -> bool:
    """One of this study's eight texts."""
    return doc_id.startswith(("old:", "correction:"))


def notes(docs: list[tuple[str, str]]) -> tuple[str, dict]:
    return "\n\n".join(x for _, x in docs), {"supplied": [i for i, _ in docs]}
