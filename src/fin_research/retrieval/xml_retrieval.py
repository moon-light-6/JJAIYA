"""감사보고서 XML 청크를 위한 검색·평가 공통 기능.

PDF 검색기는 ``pdf_page``를 근거 위치로 사용한다. XML 검색기는 원본 XML 파일과
요소 XPath를 근거 위치로 사용하므로 PDF 전용 로더와 분리한다.
"""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

from langchain_core.documents import Document

from fin_research.retrieval.chroma_retriever import create_chroma


XML_CHUNK_FIELDS = {
    "chunk_id", "text", "company", "fiscal_year", "statement_scope",
    "document_type", "source_format", "source_file", "source_xpath",
    "source_element_index", "section", "title",
}


NUMERIC_DOCUMENT_TYPES = ("xml_financial_statement", "xml_note")
# 원인·전망·감사의견처럼 글로 된 설명을 묻는 질문. 주석은 조각 수가 많아 경영진 분석을 밀어내므로 넣지 않는다
# (이 두 종류가 없는 예전 색인은 결과가 비어 전체 검색으로 넘어간다)
NARRATIVE_DOCUMENT_TYPES = ("xml_management_analysis", "xml_audit_opinion")
_AMOUNT_WORDS = ("얼마", "금액")
# 감사의견·경영진 분석에 답이 있을 수 있는 표현 → 서술형 문서로 좁힌다
_NARRATIVE_WORDS = ("감사", "내부통제", "내부회계", "경영진", "원인", "이유", "배경", "왜", "전망")
# 서술형인지 금액인지 애매한 표현 → 전체 검색 ("재무 분석"처럼 흔히 쓰여 좁히지 않는다)
_BROAD_WORDS = ("분석",)


def route_document_types(question: str) -> tuple[str, ...] | None:
    """질문에 맞는 검색 문서 종류를 돌려준다. 서술형 → 경영진 분석·감사의견·주석,
    금액 → 재무제표·주석, 애매하면 None(전체 검색).
    좁힌 검색 결과가 없으면 호출하는 쪽이 전체 검색으로 다시 찾는다."""

    if any(word in question for word in _NARRATIVE_WORDS):
        return NARRATIVE_DOCUMENT_TYPES
    if any(word in question for word in _BROAD_WORDS):
        return None
    if any(word in question for word in _AMOUNT_WORDS):
        return NUMERIC_DOCUMENT_TYPES
    return None


def load_xml_chunk_documents(chunks_path: str | Path) -> list[Document]:
    """XML 청크 JSON을 LangChain Document 목록으로 바꾼다."""

    chunks_path = Path(chunks_path)
    chunks = json.loads(chunks_path.read_text(encoding="utf-8"))
    if not isinstance(chunks, list) or not chunks:
        raise ValueError("XML 청크 JSON은 비어 있지 않은 배열이어야 합니다.")

    documents: list[Document] = []
    seen_ids: set[str] = set()
    for index, chunk in enumerate(chunks, start=1):
        if not isinstance(chunk, dict):
            raise ValueError(f"{index}번째 XML 청크가 JSON 객체가 아닙니다.")
        missing = XML_CHUNK_FIELDS - chunk.keys()
        if missing:
            raise ValueError(f"{index}번째 XML 청크 필드 누락: {sorted(missing)}")
        if chunk.get("source_format") != "xml":
            raise ValueError(f"{index}번째 청크의 source_format은 xml이어야 합니다.")
        if not isinstance(chunk["text"], str) or not chunk["text"].strip():
            raise ValueError(f"빈 XML 청크: {chunk['chunk_id']}")
        chunk_id = str(chunk["chunk_id"])
        if chunk_id in seen_ids:
            raise ValueError(f"중복된 XML chunk_id: {chunk_id}")
        seen_ids.add(chunk_id)
        documents.append(
            Document(
                page_content=chunk["text"],
                metadata={key: value for key, value in chunk.items() if key != "text"},
            )
        )
    return documents


def result_from_document(
    document: Document,
    rank: int,
    *,
    distance: float | None = None,
) -> dict[str, Any]:
    """검색 결과를 XML 근거 위치가 보이는 공통 형식으로 만든다."""

    metadata = document.metadata
    result: dict[str, Any] = {
        "rank": rank,
        "chunk_id": str(metadata["chunk_id"]),
        "text": document.page_content,
        "source_file": metadata["source_file"],
        "source_xpath": metadata["source_xpath"],
        "source_element_index": metadata["source_element_index"],
        "title": metadata["title"],
        "metadata": metadata,
    }
    if distance is not None:
        result["distance"] = distance
    return result


def build_xml_chroma(
    chunks_path: str | Path,
    persist_directory: str | Path,
    collection_name: str,
) -> int:
    """XML 전용 청크를 별도 Chroma 컬렉션에 색인한다."""

    documents = load_xml_chunk_documents(chunks_path)
    ids = [str(document.metadata["chunk_id"]) for document in documents]
    if len(ids) != len(set(ids)):
        raise ValueError("중복된 XML chunk_id가 있습니다.")
    for document in documents:
        document.metadata = {
            key: value for key, value in document.metadata.items()
            if isinstance(value, (str, int, float, bool))
        }
    vectorstore = create_chroma(persist_directory, collection_name)
    existing_ids = set(vectorstore.get(include=[])["ids"])
    if existing_ids and existing_ids != set(ids):
        raise ValueError("기존 XML Chroma 컬렉션의 청크 ID가 입력과 다릅니다. --rebuild-index를 사용하세요.")
    if not existing_ids:
        vectorstore.add_documents(documents, ids=ids)
    return vectorstore._collection.count()


# Chroma 반영 상태
CHROMA_STATUS_LABELS = {
    "indexed": "반영됨",
    "partial": "일부만 반영",
    "outdated": "이전 내용이 남아 있음",
    "missing": "미반영",
    "no_chunks": "대상 청크 없음",
}


def check_chroma_coverage(
    chunks: list[dict[str, Any]],
    persist_directory: str | Path,
    collection_name: str,
    kinds: Any,
) -> dict[str, dict[str, Any]]:
    """범위(document_type)별로 현재 청크가 Chroma에 그대로 들어 있는지 확인한다 (읽기 전용).

    ID와 본문이 모두 같아야 반영된 것으로 본다. 저장소나 컬렉션이 없으면 새로 만들지 않는다.
    """

    stored: dict[str, tuple[str, str]] = {}  # chunk_id -> (document_type, 본문)
    if (Path(persist_directory) / "chroma.sqlite3").is_file():
        import chromadb

        client = chromadb.PersistentClient(path=str(persist_directory))
        names = {c if isinstance(c, str) else c.name for c in client.list_collections()}
        if collection_name in names:
            data = client.get_collection(collection_name, embedding_function=None).get(
                include=["documents", "metadatas"]
            )
            for chunk_id, text, meta in zip(data["ids"], data["documents"], data["metadatas"]):
                stored[chunk_id] = ((meta or {}).get("document_type", ""), text)

    result: dict[str, dict[str, Any]] = {}
    for kind in kinds:
        expected = {str(c["chunk_id"]): c["text"] for c in chunks if c["document_type"] == kind}
        saved = {chunk_id: text for chunk_id, (saved_kind, text) in stored.items() if saved_kind == kind}
        matched = sum(saved.get(chunk_id) == text for chunk_id, text in expected.items())
        # 지금 청크에 없거나 본문이 달라진 저장분
        outdated = sum(expected.get(chunk_id) != text for chunk_id, text in saved.items())
        if outdated:
            status = "outdated"
        elif not expected:
            status = "no_chunks"
        elif matched == len(expected):
            status = "indexed"
        else:
            status = "partial" if matched else "missing"
        result[kind] = {"status": status, "expected": len(expected), "indexed": matched, "outdated": outdated}
    return result


def load_xml_eval_dataset(dataset_path: str | Path) -> list[dict[str, Any]]:
    """검증 완료된 XML 평가셋을 읽고 source_xpath 근거 형식을 검사한다."""

    dataset_path = Path(dataset_path)
    dataset = json.loads(dataset_path.read_text(encoding="utf-8"))
    if not isinstance(dataset, list) or not dataset:
        raise ValueError("XML 평가셋은 비어 있지 않은 JSON 배열이어야 합니다.")

    questions: list[dict[str, Any]] = []
    seen_ids: set[str] = set()
    for item in dataset:
        if not isinstance(item, dict):
            raise ValueError("XML 평가 질문은 JSON 객체여야 합니다.")
        if item.get("annotation_status") != "verified":
            continue
        question_id = item.get("id")
        question = item.get("question")
        gold_sources = item.get("gold_sources")
        if not isinstance(question_id, str) or not question_id.strip():
            raise ValueError("XML 평가 질문 ID가 올바르지 않습니다.")
        if question_id in seen_ids:
            raise ValueError(f"중복된 XML 평가 질문 ID: {question_id}")
        if not isinstance(question, str) or not question.strip():
            raise ValueError(f"{question_id}: 질문이 비어 있습니다.")
        if not isinstance(gold_sources, list) or not gold_sources:
            raise ValueError(f"{question_id}: XML Gold source가 없습니다.")
        for source in gold_sources:
            if (
                not isinstance(source, dict)
                or not isinstance(source.get("source_file"), str)
                or not source["source_file"].strip()
                or not isinstance(source.get("source_xpath"), str)
                or not source["source_xpath"].strip()
            ):
                raise ValueError(
                    f"{question_id}: XML 출처는 source_file과 source_xpath를 가져야 합니다."
                )
        seen_ids.add(question_id)
        questions.append(item)
    if not questions:
        raise ValueError("검증 완료된 XML 평가 질문이 없습니다.")
    return questions


def is_xml_hit(results: list[dict[str, Any]], gold_sources: list[dict[str, Any]], k: int) -> bool:
    """상위 k개 검색 결과에 XML 파일·XPath가 모두 일치하는 근거가 있는지 검사한다."""

    if k <= 0:
        raise ValueError("k는 1 이상이어야 합니다.")
    gold_keys = {(source["source_file"], source["source_xpath"]) for source in gold_sources}
    return any(
        (result["source_file"], result["source_xpath"]) in gold_keys
        for result in results[:k]
    )


def is_xml_source_value_hit(
    results: list[dict[str, Any]],
    gold_sources: list[dict[str, Any]],
    expected_value: Any,
    k: int,
    contains_value,
) -> bool:
    """정답 XML 근거 위치와 정답 값이 같은 청크에 함께 있는지 검사한다."""

    if k <= 0:
        raise ValueError("k는 1 이상이어야 합니다.")
    gold_keys = {(source["source_file"], source["source_xpath"]) for source in gold_sources}
    return any(
        (result["source_file"], result["source_xpath"]) in gold_keys
        and contains_value(expected_value, result.get("text", ""))
        for result in results[:k]
    )

