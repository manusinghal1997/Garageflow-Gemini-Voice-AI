import base64
import os
from pathlib import Path
from typing import Optional
from dotenv import load_dotenv
from fastapi import FastAPI, HTTPException, WebSocket, WebSocketDisconnect
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import FileResponse
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel

load_dotenv()

from backend.gemini_live import run_voice_session
from backend.rag import rag_engine
from backend.store import store

FRONTEND_DIR = Path(__file__).resolve().parent.parent / "frontend"

app = FastAPI(title="GarageFlow — Voice AI Copilot", version="1.0.0")
app.add_middleware(
    CORSMiddleware,
    allow_origins=["*"],
    allow_methods=["*"],
    allow_headers=["*"],
)


class HitlDecisionBody(BaseModel):
    decision: str  # "Approved" | "Modified" | "Rejected"
    advisor: str = "Priya Sharma"
    modified_inr: Optional[int] = None


class PdfUploadBody(BaseModel):
    filename: str
    data_base64: str


@app.get("/api/health")
async def health():
    return {
        "status": "ok",
        "model": os.getenv("GEMINI_LIVE_MODEL", "gemini-3.1-flash-live-preview"),
        "tsb_docs": len(rag_engine.docs),
    }


@app.get("/api/state")
async def get_state():
    return store.get_state()


@app.post("/api/reset")
async def reset_demo():
    store.reset()
    await store.broadcast("demo_reset", {})
    return {"status": "reset", "state": store.get_state()}


@app.post("/api/upload-tsb-pdf")
async def upload_tsb_pdf(body: PdfUploadBody):
    try:
        pdf_bytes = base64.b64decode(body.data_base64)
        new_docs = rag_engine.ingest_pdf_bytes(pdf_bytes, body.filename)
        await store.broadcast(
            "tsb_uploaded",
            {"filename": body.filename, "added": len(new_docs), "total_tsb": len(rag_engine.docs), "docs": new_docs},
        )
        return {"status": "ok", "added": len(new_docs), "total_tsb": len(rag_engine.docs), "docs": new_docs}
    except Exception as e:
        raise HTTPException(status_code=400, detail=str(e))


@app.post("/api/hitl/{hitl_id}")
async def resolve_hitl(hitl_id: str, body: HitlDecisionBody):
    req = store.resolve_hitl(
        hitl_id=hitl_id,
        decision=body.decision,
        advisor=body.advisor,
        modified_inr=body.modified_inr,
    )
    if not req:
        raise HTTPException(status_code=404, detail="HITL request not found")
    await store.broadcast("hitl_resolved", req)
    return {"status": "ok", "hitl_request": req, "state": store.get_state()}


@app.websocket("/ws/state")
async def ws_state(ws: WebSocket):
    await ws.accept()
    q = store.subscribe()
    try:
        await ws.send_json({"type": "init", "state": store.get_state()})
        while True:
            evt = await q.get()
            await ws.send_json(evt)
    except WebSocketDisconnect:
        pass
    finally:
        store.unsubscribe(q)


@app.websocket("/ws/voice")
async def ws_voice(ws: WebSocket):
    await ws.accept()
    await run_voice_session(ws)


if FRONTEND_DIR.exists():
    app.mount("/static", StaticFiles(directory=str(FRONTEND_DIR)), name="static")


@app.get("/")
async def index():
    return FileResponse(str(FRONTEND_DIR / "index.html"))


@app.get("/sw.js")
async def service_worker():
    return FileResponse(str(FRONTEND_DIR / "sw.js"), media_type="application/javascript")


@app.get("/manifest.json")
async def manifest():
    return FileResponse(str(FRONTEND_DIR / "manifest.json"), media_type="application/manifest+json")
