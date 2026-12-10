"""Policy retrieval with a relevance floor and section-level citations."""

from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path

from procurement_agent.config import Settings, get_settings
from procurement_agent.llm import Embedder
from procurement_agent.rag import documents
from procurement_agent.rag.chunking import chunk_document
from procurement_agent.rag.sources import POLICY_SOURCES
from procurement_agent.rag.store import LocalVectorStore, VectorStore


@dataclass
class Passage:
    citation: str  # "Directive on the Management of Procurement — 4. Requirements > 4.1 ..."
    url: str
    text: str
    score: float

    def to_dict(self) -> dict:
        return {
            "cite_as": f"[Policy: {self.citation}]",
            "citation": self.citation,
            "url": self.url,
            "score": round(self.score, 3),
            "text": self.text,
        }


def citation_for(doc_title: str, section: str) -> str:
    """'Directive X — Directive X > Appendix A' reads badly; drop a top heading that repeats the title."""
    parts = section.split(" > ")
    first = parts[0].strip()
    if first and (doc_title.startswith(first) or first.startswith(doc_title)):
        parts = parts[1:]
    return f"{doc_title} — {' > '.join(parts)}" if parts else doc_title


class PolicyRetriever:
    def __init__(
        self,
        embedder: Embedder,
        store: VectorStore,
        top_k: int = 5,
        relevance_floor: float = 0.3,
        max_per_document: int = 2,
    ):
        self.embedder = embedder
        self.store = store
        self.top_k = top_k
        self.relevance_floor = relevance_floor
        # Stops one long document (e.g. an appendix full of similar tables) from filling every slot and
        # crowding out the one passage in another document that actually answers the question.
        self.max_per_document = max_per_document

    def retrieve(self, query: str) -> list[Passage]:
        qv = self.embedder.embed([query])[0]
        # Over-fetch children, then collapse to distinct parent sections, capped per document.
        hits = self.store.search(qv, self.top_k * 8)
        passages: list[Passage] = []
        seen: set[str] = set()
        per_doc: dict[str, int] = {}
        for child, score in hits:
            if score < self.relevance_floor or child.parent_id in seen:
                continue
            parent = self.store.get_parent(child.parent_id)
            if parent is None or per_doc.get(parent.doc_slug, 0) >= self.max_per_document:
                continue
            seen.add(child.parent_id)
            per_doc[parent.doc_slug] = per_doc.get(parent.doc_slug, 0) + 1
            passages.append(Passage(citation_for(parent.doc_title, parent.section), parent.url, parent.text, score))
            if len(passages) == self.top_k:
                break
        return passages


def build_index(embedder: Embedder, store: VectorStore, docs_dir: Path) -> tuple[int, int]:
    parents, children = [], []
    for path in sorted(Path(docs_dir).glob("*.md")):
        p, c = chunk_document(documents.load(path))
        parents.extend(p)
        children.extend(c)
    if not children:
        raise RuntimeError(f"No documents found in {docs_dir}. Run `procurement-agent ingest-docs` first.")
    vectors = embedder.embed([c.text for c in children])
    store.upsert(parents, children, vectors)
    return len(parents), len(children)


def fetch_all(docs_dir: Path) -> list[str]:
    fetched = []
    for src in POLICY_SOURCES:
        try:
            documents.fetch(src, docs_dir)
            fetched.append(src.title)
            print(f"  fetched {src.title}")
        except Exception as exc:  # one unreachable page should not stop the others
            print(f"  skipped {src.title}: {exc}")
    return fetched


def default_store(settings: Settings | None = None) -> VectorStore:
    s = settings or get_settings()
    if s.mode == "azure":
        from procurement_agent.rag.store import AzureSearchStore

        if not s.azure_search_endpoint:
            raise ValueError("PA_AZURE_SEARCH_ENDPOINT is required in azure mode")
        return AzureSearchStore(s.azure_search_endpoint, s.azure_search_index)
    return LocalVectorStore(s.index_dir)
