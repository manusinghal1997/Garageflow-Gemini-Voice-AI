import json
import os
from pathlib import Path
from typing import Any, Dict, List
import numpy as np
from google import genai
from google.genai import types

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

    def ingest_pdf_bytes(self, pdf_bytes: bytes, filename: str) -> List[Dict[str, Any]]:
        api_key = os.getenv("GEMINI_API_KEY")
        if not api_key:
            raise RuntimeError("GEMINI_API_KEY is not configured.")

        client = genai.Client(api_key=api_key)
        prompt = (
            "Extract all warranty rules, Technical Service Bulletins (TSBs), or service repair policies "
            f"from this automotive PDF ({filename}). Return a JSON array of objects, each with keys: "
            "tsb_id (string), oem (string), model (string), component (string), page (integer), "
            "covered (boolean), borderline (boolean), standard_labour_hours (number), "
            "estimated_cost_inr (integer), policy_summary (string, concise 2-3 sentences). "
            "Return at least 1 and at most 8 entries."
        )
        resp = client.models.generate_content(
            model=os.getenv("GEMINI_PDF_MODEL", "gemini-3.5-flash-lite"),
            contents=[
                types.Part.from_bytes(data=pdf_bytes, mime_type="application/pdf"),
                prompt,
            ],
            config=types.GenerateContentConfig(response_mime_type="application/json"),
        )
        extracted = json.loads(resp.text)
        if isinstance(extracted, dict):
            extracted = [extracted]
        if not isinstance(extracted, list) or not extracted:
            raise ValueError("No warranty/TSB rules could be extracted from the PDF.")

        # Ensure embeddings are initialized before appending new vectors
        has_emb = self._ensure_embeddings()
        new_docs: List[Dict[str, Any]] = []
        for item in extracted:
            doc = {
                "tsb_id": str(item.get("tsb_id") or f"TSB-PDF-{len(self.docs)+1}"),
                "oem": str(item.get("oem") or "OEM Manual"),
                "model": str(item.get("model") or "All Models"),
                "component": str(item.get("component") or filename),
                "page": int(item.get("page") or 1),
                "covered": bool(item.get("covered", False)),
                "borderline": bool(item.get("borderline", False)),
                "standard_labour_hours": float(item.get("standard_labour_hours") or 1.0),
                "estimated_cost_inr": int(item.get("estimated_cost_inr") or 2500),
                "policy_summary": str(item.get("policy_summary") or ""),
            }
            new_docs.append(doc)

        if has_emb:
            try:
                texts = [self._doc_text(d) for d in new_docs]
                emb_res = client.models.embed_content(model=self.embed_model, contents=texts)
                new_vecs = [e.values for e in emb_res.embeddings]
                self.docs.extend(new_docs)
                self.embeddings.extend(new_vecs)
                return new_docs
            except Exception as e:
                print(f"[RAG] New PDF embedding fallback: {e}")

        self.docs.extend(new_docs)
        self.embeddings = []
        return new_docs


rag_engine = OemWarrantyRAG()
