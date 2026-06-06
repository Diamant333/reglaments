import os
import logging
from typing import List, Dict, Optional
import chromadb
from chromadb.config import Settings

logger = logging.getLogger(__name__)

_client = None
_collection = None
_embed_model = None
_embed_model_name = None


def _get_client(chroma_path: str):
    global _client
    if _client is None:
        os.makedirs(chroma_path, exist_ok=True)
        _client = chromadb.PersistentClient(
            path=chroma_path,
            settings=Settings(anonymized_telemetry=False),
        )
    return _client


def _get_collection(chroma_path: str):
    global _collection
    if _collection is None:
        client = _get_client(chroma_path)
        _collection = client.get_or_create_collection(
            name="documents",
            metadata={"hnsw:space": "cosine"},
        )
    return _collection


def _get_embed_model(model_name: str):
    global _embed_model, _embed_model_name
    if _embed_model is None or _embed_model_name != model_name:
        from sentence_transformers import SentenceTransformer
        logger.info(f"Loading embedding model: {model_name}")
        _embed_model = SentenceTransformer(model_name)
        _embed_model_name = model_name
    return _embed_model


def _embed(texts: List[str], model_name: str) -> List[List[float]]:
    model = _get_embed_model(model_name)
    embeddings = model.encode(texts, show_progress_bar=False, normalize_embeddings=True)
    return embeddings.tolist()


def add_chunks(chunks: List[Dict], chroma_path: str, embed_model: str = "all-MiniLM-L6-v2"):
    """Add document chunks to the vector store."""
    if not chunks:
        return

    collection = _get_collection(chroma_path)
    texts = [c["text"] for c in chunks]
    metadatas = [c["metadata"] for c in chunks]

    doc_id = chunks[0]["metadata"]["doc_id"]
    ids = [f"doc{doc_id}_chunk{c['metadata']['chunk_index']}" for c in chunks]

    embeddings = _embed(texts, embed_model)

    # Upsert in batches of 100
    batch = 100
    for i in range(0, len(ids), batch):
        collection.upsert(
            ids=ids[i:i+batch],
            documents=texts[i:i+batch],
            metadatas=metadatas[i:i+batch],
            embeddings=embeddings[i:i+batch],
        )
    logger.info(f"Added {len(chunks)} chunks for doc_id={doc_id}")


def delete_document_chunks(doc_id: str, chroma_path: str):
    """Remove all chunks for a document."""
    collection = _get_collection(chroma_path)
    collection.delete(where={"doc_id": doc_id})
    logger.info(f"Deleted chunks for doc_id={doc_id}")


def search(query: str, chroma_path: str, embed_model: str = "all-MiniLM-L6-v2",
           top_k: int = 5, doc_ids: Optional[List[str]] = None) -> List[Dict]:
    """Search for relevant chunks."""
    collection = _get_collection(chroma_path)

    if collection.count() == 0:
        return []

    query_embedding = _embed([query], embed_model)[0]

    where = None
    if doc_ids:
        where = {"doc_id": {"$in": doc_ids}}

    results = collection.query(
        query_embeddings=[query_embedding],
        n_results=min(top_k, collection.count()),
        where=where,
        include=["documents", "metadatas", "distances"],
    )

    hits = []
    if results and results["documents"] and results["documents"][0]:
        for text, meta, dist in zip(
            results["documents"][0],
            results["metadatas"][0],
            results["distances"][0],
        ):
            hits.append({
                "text": text,
                "metadata": meta,
                "score": round(1 - dist, 4),  # cosine similarity
            })

    return hits


def get_collection_count(chroma_path: str) -> int:
    try:
        return _get_collection(chroma_path).count()
    except Exception:
        return 0


def reset_collection(chroma_path: str):
    global _collection
    client = _get_client(chroma_path)
    client.delete_collection("documents")
    _collection = None
