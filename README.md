# GarageFlow — Hands-Free Hinglish Voice AI Copilot

**Build with Google Gemini Hackathon Prototype (PS 02: Voice-Driven Agentic Workflow Automation)**

## Quick Start (Local)

```bash
cd "/Users/manusinghal/Documents/GarageFlow Project"
.venv/bin/uvicorn backend.main:app --reload --port 8000
```

Open **http://localhost:8000** in Chrome (allow microphone access).

## 90-Second Demo Script (Hits Every Hackathon Requirement)
1. Click **🎙️ Start Voice** (optionally toggle **🔇 85dB Noise Sim** to show background noise resilience).
2. Speak in Hinglish:
   > *"Swift Dzire MH12 AB 1234 ka job card banao — engine oil change, front brake pads replace, aur clutch check karna hai."*
   - Watch `#JC-2847` appear live in both Mechanic App and Service Advisor Dashboard + latency badge (`⚡ ms`).
3. **Mid-sentence barge-in** while Gemini is reading back:
   > *"Ruko — clutch warranty mein aata hai kya? Gaadi 2 saal ki hai."*
   - Gemini stops speaking immediately, calls `query_warranty()`, cites **Maruti TSB-CLT-22, Page 47**, and triggers a **HITL Approval** (`₹8,200`) on the Service Advisor Dashboard.
4. Ask about parts:
   > *"Front brake pads aur oil filter stock mein hain kya?"*
   - Calls `check_inventory()`, reserves brake pads, flags oil filter on 2-day backorder.
5. On the **Service Advisor Dashboard**, click **✅ Approve ₹8,200** — watch GarageFlow immediately announce the approval to the mechanic in Hinglish!

## Deploy to Google Cloud Run
```bash
gcloud run deploy garageflow \
  --source . \
  --region asia-south1 \
  --allow-unauthenticated \
  --set-env-vars GEMINI_API_KEY="YOUR_KEY"
```
