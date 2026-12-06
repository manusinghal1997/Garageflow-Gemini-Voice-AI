import json
import os
from pathlib import Path
from typing import Any, Dict, List
import numpy as np
from google import genai

DATA_DIR = Path(__file__).parent / "data"
TSB_PATH = DATA_DIR / "oem_tsb.json"
CACHE_PATH = DATA_DIR / "tsb_embeddings_cache.json"


class OemWarrantyRAG:
    def __init__(self) -> None:
        with open(TSB_PATH, "r", encoding="utf-8") as f:
            self.docs: List[Dict[str, Any]] = json.load(f)
        self.embeddings: List[List[float]] = []
        self.embed_model = os.getenv("GEMINI_EMBED_MODEL", "gemini-embedding-001")

    def _doc_text(self, d: Dict[str, Any]) -> str:
        return (
            f"{d['tsb_id']} | {d['oem']} {d['model']} | {d['component']} | "
            f"Page {d['page']} | {d['policy_summary']}"
        )

    def _ensure_embeddings(self) -> bool:
        if self.embeddings:
            return True
        if CACHE_PATH.exists():
            try:
                with open(CACHE_PATH, "r", encoding="utf-8") as f:
                    cached = json.load(f)
                if len(cached) == len(self.docs):
                    self.embeddings = cached
                    return True
            except Exception:
                pass

        api_key = os.getenv("GEMINI_API_KEY")
        if not api_key:
            return False

        try:
            client = genai.Client(api_key=api_key)
            texts = [self._doc_text(d) for d in self.docs]
            res = client.models.embed_content(model=self.embed_model, contents=texts)
            self.embeddings = [e.values for e in res.embeddings]
            with open(CACHE_PATH, "w", encoding="utf-8") as f:
                json.dump(self.embeddings, f)
            return True
        except Exception as e:
            print(f"[RAG] Embedding init fallback to keyword search: {e}")
            return False

    def search(self, query: str, top_k: int = 2) -> List[Dict[str, Any]]:
        api_key = os.getenv("GEMINI_API_KEY")
        if api_key and self._ensure_embeddings():
            try:
                client = genai.Client(api_key=api_key)
                q_res = client.models.embed_content(model=self.embed_model, contents=query)
                q_vec = np.array(q_res.embeddings[0].values, dtype=np.float32)
                q_norm = np.linalg.norm(q_vec) + 1e-9
                scored = []
                for idx, doc in enumerate(self.docs):
                    d_vec = np.array(self.embeddings[idx], dtype=np.float32)
                    sim = float(np.dot(q_vec, d_vec) / (q_norm * (np.linalg.norm(d_vec) + 1e-9)))
                    scored.append((sim, doc))
                scored.sort(key=lambda x: x[0], reverse=True)
                return [
                    {**doc, "similarity": round(sim, 4)}
                    for sim, doc in scored[:top_k]
                ]
            except Exception as e:
                print(f"[RAG] Query embedding fallback: {e}")

        # Keyword fallback
        tokens = [t.lower() for t in query.split() if len(t) > 2]
        scored = []
        for doc in self.docs:
            text = self._doc_text(doc).lower()
            score = sum(1 for t in tokens if t in text)
            scored.append((score, doc))
        scored.sort(key=lambda x: x[0], reverse=True)
        return [{**doc, "similarity": float(score)} for score, doc in scored[:top_k]]


rag_engine = OemWarrantyRAG()
