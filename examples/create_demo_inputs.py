"""Create a harmless mixed-language ZIP and workflow PDF for GITron smoke tests."""

from __future__ import annotations

import pathlib
import sys
import textwrap
import zipfile

sys.path.insert(0, str(pathlib.Path(__file__).resolve().parent.parent))
from gitron.core import simple_pdf


ROOT = pathlib.Path(__file__).resolve().parent

FILES = {
    ".env.example": "APP_PORT=3000\nINDEX_PATH=./index.json\n",
    ".gitignore": "__pycache__/\nnode_modules/\n.env\n",
    "README.md": "# Demo RAG\n\nSmall standard-library retrieval example for GITron testing.\n",
    "requirements.txt": "# Python standard library only\n",
    "rag_demo/__init__.py": '"""Demo retrieval package."""\n',
    "rag_demo/models.py": textwrap.dedent('''\
        from dataclasses import dataclass


        @dataclass(frozen=True)
        class Document:
            name: str
            body: str


        @dataclass(frozen=True)
        class Match:
            document: str
            excerpt: str
            score: float
    '''),
    "rag_demo/index.py": textwrap.dedent('''\
        """Deterministic toy retrieval engine with no external dependencies."""

        import math
        import re
        from collections import Counter

        from .models import Document, Match


        def tokenize(text: str) -> list[str]:
            """Turn text into lowercase search terms."""
            return re.findall(r"[a-z0-9]+", text.lower())


        def split_sentences(text: str) -> list[str]:
            """Keep sentence-like units for readable excerpts."""
            return [part.strip() for part in re.split(r"(?<=[.!?])\\s+", text) if part.strip()]


        def chunk_document(document: Document, maximum: int = 160) -> list[str]:
            """Make bounded chunks without discarding source text."""
            chunks: list[str] = []
            current = ""
            for sentence in split_sentences(document.body):
                if current and len(current) + len(sentence) + 1 > maximum:
                    chunks.append(current)
                    current = ""
                current = f"{current} {sentence}".strip()
            if current:
                chunks.append(current)
            return chunks


        def term_frequency(text: str) -> Counter[str]:
            """Count each term in one text span."""
            return Counter(tokenize(text))


        def vector_length(weights: Counter[str]) -> float:
            """Compute the Euclidean norm of a term vector."""
            return math.sqrt(sum(value * value for value in weights.values()))


        def cosine_similarity(left: Counter[str], right: Counter[str]) -> float:
            """Score overlap without any learned embeddings."""
            denominator = vector_length(left) * vector_length(right)
            if denominator == 0:
                return 0.0
            return sum(value * right.get(term, 0) for term, value in left.items()) / denominator


        def index_documents(documents: list[Document]) -> list[tuple[str, str, Counter[str]]]:
            """Precompute chunk vectors for the supplied documents."""
            records: list[tuple[str, str, Counter[str]]] = []
            for document in documents:
                for chunk in chunk_document(document):
                    records.append((document.name, chunk, term_frequency(chunk)))
            return records


        def rank_chunks(query: str, documents: list[Document]) -> list[Match]:
            """Return positive-scoring chunks in deterministic order."""
            query_vector = term_frequency(query)
            matches = [
                Match(name, chunk, cosine_similarity(query_vector, weights))
                for name, chunk, weights in index_documents(documents)
            ]
            return sorted(
                (match for match in matches if match.score > 0),
                key=lambda match: (-match.score, match.document, match.excerpt),
            )


        def search(query: str, documents: list[Document], limit: int = 3) -> list[Match]:
            """Give callers the best few snippets."""
            if limit < 1:
                return []
            return rank_chunks(query, documents)[:limit]


        def format_matches(matches: list[Match]) -> str:
            """Create a compact human-readable result."""
            if not matches:
                return "No matching documents."
            return "\\n".join(
                f"{match.document} ({match.score:.2f}): {match.excerpt}"
                for match in matches
            )
    '''),
    "rag_demo/cli.py": textwrap.dedent('''\
        from .index import format_matches, search
        from .models import Document


        def main() -> None:
            documents = [
                Document("guide", "A small retrieval index answers questions from documents."),
                Document("notes", "Python can tokenize text and rank matching chunks."),
            ]
            print(format_matches(search("python retrieval", documents)))


        if __name__ == "__main__":
            main()
    '''),
    "tests/test_index.py": textwrap.dedent('''\
        import unittest

        from rag_demo.index import search
        from rag_demo.models import Document


        class SearchTests(unittest.TestCase):
            def test_relevant_document_ranks_first(self) -> None:
                documents = [
                    Document("a", "Dogs bark."),
                    Document("b", "Python indexes documents."),
                ]
                self.assertEqual(search("python documents", documents)[0].document, "b")
    '''),
    "web/package.json": '{"name":"demo-rag-ui","private":true,"type":"module"}\n',
    "web/tsconfig.json": '{"compilerOptions":{"baseUrl":".","paths":{"@/*":["src/*"]}}}\n',
    "web/src/types.ts": "export interface Result { title: string; score: number }\n",
    "web/src/query.ts": textwrap.dedent('''\
        import type { Result } from "./types";

        export function sortResults(results: Result[]): Result[] {
          return [...results].sort((left, right) => right.score - left.score);
        }
    '''),
    "web/src/main.ts": textwrap.dedent('''\
        import {
          sortResults
        } from "@/query";

        const results = sortResults([{ title: "Demo", score: 0.8 }]);
        console.log(results[0]?.title);
    '''),
    "scripts/run.sh": "#!/bin/sh\nset -eu\npython3 -m rag_demo.cli\n",
}


def main() -> None:
    archive_path = ROOT / "demo_project.zip"
    with zipfile.ZipFile(archive_path, "w", compression=zipfile.ZIP_DEFLATED) as archive:
        for name, value in sorted(FILES.items()):
            entry = zipfile.ZipInfo(name, date_time=(2020, 1, 1, 0, 0, 0))
            entry.create_system = 3
            entry.external_attr = ((0o100755 if name == "scripts/run.sh" else 0o100644) << 16)
            entry.compress_type = zipfile.ZIP_DEFLATED
            archive.writestr(entry, value.encode("utf-8"))
    (ROOT / "demo_workflow.pdf").write_bytes(simple_pdf([
        "1. Project setup and configuration",
        "Create package manifests, environment template, and test runner.",
        "2. Document models and indexing",
        "Define document types, chunking, and deterministic ranking.",
        "3. Browser query integration",
        "Add TypeScript types, query sorting, and the browser entry point.",
        "4. Tests and documentation",
        "Verify retrieval behavior and document the finished example.",
    ]))
    print(archive_path)
    print(ROOT / "demo_workflow.pdf")


if __name__ == "__main__":
    main()
