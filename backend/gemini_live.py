import asyncio
import base64
import json
import os
import time
from typing import Optional
from fastapi import WebSocket, WebSocketDisconnect
from google import genai
from google.genai import types
from backend.store import store
from backend.tools import TOOL_DECLARATIONS, execute_tool

SYSTEM_INSTRUCTION = """You are GarageFlow, a hands-free multilingual voice AI copilot for Indian auto service mechanics.

Rules:
1. ALWAYS detect and reply in the exact language or code-switched mix the mechanic speaks (e.g., if they speak Marathi, reply in natural Marathi; if Hindi/Hinglish, reply in crisp Hinglish; if Tamil/Telugu/Gujarati/Bengali/Kannada/English, reply in that same language). Keep spoken responses short (2-3 sentences max) because the mechanic is working in a noisy service bay.
2. When the mechanic mentions a vehicle, registration number, or repair tasks, IMMEDIATELY call `create_job_card`.
3. When the mechanic asks about warranty coverage (clutch, brake pads, AC, EV battery, suspension), ALWAYS call `query_warranty` first. Never guess warranty rules from memory — cite the exact TSB ID and page number returned by the tool.
4. When the mechanic asks about spare parts availability or needs parts for a job, call `check_inventory`.
5. If a repair estimate exceeds Rs. 5,000 (like clutch replacement at Rs. 8,200) or warranty is borderline, call `request_hitl_approval` so the Service Advisor can approve with 1 tap.
6. Support mid-sentence barge-in gracefully: if interrupted, stop immediately and answer the mechanic's new question.
"""


async def run_voice_session(ws: WebSocket) -> None:
    api_key = os.getenv("GEMINI_API_KEY")
    model = os.getenv("GEMINI_LIVE_MODEL", "gemini-3.1-flash-live-preview")
    if not api_key:
        await ws.send_json({"type": "error", "message": "GEMINI_API_KEY is not configured."})
        return

    client = genai.Client(api_key=api_key)
    config = types.LiveConnectConfig(
        response_modalities=["AUDIO"],
        system_instruction=types.Content(parts=[types.Part(text=SYSTEM_INSTRUCTION)]),
        tools=TOOL_DECLARATIONS,
        input_audio_transcription=types.AudioTranscriptionConfig(),
        output_audio_transcription=types.AudioTranscriptionConfig(),
    )

    last_user_activity_ts: Optional[float] = None
    first_audio_sent_for_turn = False
    store_queue = store.subscribe()

    try:
        async with client.aio.live.connect(model=model, config=config) as session:
            await ws.send_json({"type": "session_ready", "model": model})

            async def client_to_gemini() -> None:
                nonlocal last_user_activity_ts, first_audio_sent_for_turn
                while True:
                    msg = await ws.receive()
                    if msg.get("type") == "websocket.disconnect":
                        break
                    if msg.get("bytes") is not None:
                        pcm_bytes = msg["bytes"]
                        last_user_activity_ts = time.perf_counter()
                        first_audio_sent_for_turn = False
                        await session.send_realtime_input(
                            audio=types.Blob(data=pcm_bytes, mime_type="audio/pcm;rate=16000")
                        )
                    elif msg.get("text") is not None:
                        data = json.loads(msg["text"])
                        if data.get("type") == "text":
                            last_user_activity_ts = time.perf_counter()
                            first_audio_sent_for_turn = False
                            await session.send_client_content(
                                turns=types.Content(
                                    role="user",
                                    parts=[types.Part(text=data["text"])],
                                ),
                                turn_complete=True,
                            )
                        elif data.get("type") == "image":
                            last_user_activity_ts = time.perf_counter()
                            first_audio_sent_for_turn = False
                            img_bytes = base64.b64decode(data["data"])
                            mime = data.get("mime_type", "image/jpeg")
                            await session.send_realtime_input(
                                media=types.Blob(data=img_bytes, mime_type=mime)
                            )
                            await session.send_client_content(
                                turns=types.Content(
                                    role="user",
                                    parts=[
                                        types.Part(
                                            text="Inspect this vehicle part/damage photo I just sent. Tell me briefly in my spoken language if it needs replacement and check warranty/parts if relevant."
                                        )
                                    ],
                                ),
                                turn_complete=True,
                            )

            async def store_events_to_gemini() -> None:
                while True:
                    evt = await store_queue.get()
                    if evt.get("type") == "hitl_resolved":
                        req = evt["payload"]
                        decision = req["status"]
                        advisor = req.get("advisor") or "Priya Sharma"
                        note = (
                            f"SYSTEM UPDATE: Service Advisor {advisor} has {decision} "
                            f"job card {req['job_card_id']} ({req['repair']}, Rs.{req['estimate_inr']}). "
                            f"Announce this briefly to the mechanic in the same language they have been speaking."
                        )
                        await session.send_client_content(
                            turns=types.Content(role="user", parts=[types.Part(text=note)]),
                            turn_complete=True,
                        )

            async def gemini_to_client() -> None:
                nonlocal last_user_activity_ts, first_audio_sent_for_turn
                while True:
                    async for response in session.receive():
                        sc = response.server_content
                        if sc:
                            if sc.interrupted:
                                first_audio_sent_for_turn = False
                                await ws.send_json({"type": "interrupted"})

                            if sc.input_transcription and sc.input_transcription.text:
                                await ws.send_json(
                                    {"type": "user_transcript", "text": sc.input_transcription.text}
                                )

                            if sc.output_transcription and sc.output_transcription.text:
                                await ws.send_json(
                                    {"type": "ai_transcript", "text": sc.output_transcription.text}
                                )

                            if sc.model_turn and sc.model_turn.parts:
                                for part in sc.model_turn.parts:
                                    if part.inline_data and part.inline_data.data:
                                        if not first_audio_sent_for_turn and last_user_activity_ts:
                                            latency_ms = int((time.perf_counter() - last_user_activity_ts) * 1000)
                                            first_audio_sent_for_turn = True
                                            await ws.send_json({"type": "latency", "ms": latency_ms})
                                        await ws.send_bytes(part.inline_data.data)
                                    elif part.text:
                                        await ws.send_json({"type": "ai_text", "text": part.text})

                            if sc.turn_complete:
                                first_audio_sent_for_turn = False
                                await ws.send_json({"type": "turn_complete"})

                        if response.tool_call and response.tool_call.function_calls:
                            fn_responses = []
                            for fc in response.tool_call.function_calls:
                                args = dict(fc.args or {})
                                result = await execute_tool(fc.name, args)
                                await ws.send_json(
                                    {
                                        "type": "tool_call",
                                        "name": fc.name,
                                        "args": args,
                                        "result": result,
                                    }
                                )
                                fn_responses.append(
                                    types.FunctionResponse(
                                        id=fc.id,
                                        name=fc.name,
                                        response=result,
                                    )
                                )
                            await session.send_tool_response(function_responses=fn_responses)

            tasks = [
                asyncio.create_task(client_to_gemini()),
                asyncio.create_task(gemini_to_client()),
                asyncio.create_task(store_events_to_gemini()),
            ]
            done, pending = await asyncio.wait(tasks, return_when=asyncio.FIRST_COMPLETED)
            for t in pending:
                t.cancel()
            for t in done:
                exc = t.exception()
                if exc and not isinstance(exc, WebSocketDisconnect):
                    raise exc
    except WebSocketDisconnect:
        pass
    except Exception as e:
        try:
            await ws.send_json({"type": "error", "message": str(e)})
        except Exception:
            pass
    finally:
        store.unsubscribe(store_queue)
