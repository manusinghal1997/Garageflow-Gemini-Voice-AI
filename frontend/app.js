(() => {
  const $ = (id) => document.getElementById(id);

  let voiceWs = null;
  let stateWs = null;
  let audioCtx = null;
  let micStream = null;
  let workletNode = null;
  let isLive = false;

  // Playback queue for 24kHz PCM from Gemini Live
  let playCtx = null;
  let nextPlayTime = 0;
  let activeSources = [];

  // Optional 85dB workshop noise simulator
  let noiseCtx = null;
  let noiseGain = null;
  let noiseOn = false;

  function stopPlaybackQueue() {
    for (const src of activeSources) {
      try { src.stop(); } catch (_) {}
    }
    activeSources = [];
    if (playCtx) {
      nextPlayTime = playCtx.currentTime;
    }
  }

  function playPcm24k(arrayBuffer) {
    if (!playCtx) {
      playCtx = new (window.AudioContext || window.webkitAudioContext)({ sampleRate: 24000 });
      nextPlayTime = playCtx.currentTime;
    }
    if (playCtx.state === "suspended") playCtx.resume();

    const int16 = new Int16Array(arrayBuffer);
    const float32 = new Float32Array(int16.length);
    for (let i = 0; i < int16.length; i++) {
      float32[i] = int16[i] / 32768;
    }

    const buffer = playCtx.createBuffer(1, float32.length, 24000);
    buffer.getChannelData(0).set(float32);
    const src = playCtx.createBufferSource();
    src.buffer = buffer;
    src.connect(playCtx.destination);

    const startAt = Math.max(playCtx.currentTime + 0.02, nextPlayTime);
    src.start(startAt);
    nextPlayTime = startAt + buffer.duration;
    activeSources.push(src);
    src.onended = () => {
      activeSources = activeSources.filter((s) => s !== src);
    };
  }

  function formatToolSummary(name, args) {
    const a = args || {};
    if (name === "create_job_card") {
      const srvs = Array.isArray(a.services) ? a.services.join(", ") : "";
      return {
        icon: "📋",
        label: "Job Card Created",
        detail: `${a.vehicle || "Vehicle"} (${a.reg_no || "--"})${srvs ? " · " + srvs : ""}`,
      };
    }
    if (name === "query_warranty") {
      return {
        icon: "📖",
        label: "OEM Warranty Checked",
        detail: a.query || "Policy lookup",
      };
    }
    if (name === "check_inventory") {
      return {
        icon: "🔧",
        label: "Parts Inventory Checked",
        detail: a.part_query || "Stock lookup",
      };
    }
    if (name === "request_hitl_approval") {
      const amt = a.estimate_inr ? `₹${Number(a.estimate_inr).toLocaleString()}` : "";
      return {
        icon: "🔔",
        label: "Sent for Manager Approval",
        detail: `${a.repair || "Repair"}${amt ? " · " + amt : ""}`,
      };
    }
    return { icon: "⚡", label: name, detail: Object.values(a).join(" · ") };
  }

  function addToolBadge(name, args) {
    const log = $("tool-log");
    const info = formatToolSummary(name, args);
    const pill = document.createElement("div");
    pill.className = "text-[11px] px-2.5 py-1.5 rounded-lg bg-indigo-950/60 border border-indigo-500/30 text-indigo-200 flex items-center justify-between gap-2";
    pill.innerHTML = `<span class="font-semibold text-indigo-300 shrink-0">${info.icon} ${info.label}</span><span class="text-slate-300 truncate">${info.detail}</span>`;
    log.prepend(pill);
    while (log.children.length > 4) log.removeChild(log.lastChild);
  }

  let lastState = null;

  function renderState(state) {
    if (!state) return;
    lastState = state;
    const { kpis, hitl_requests, job_cards, inventory } = state;

    // KPIs
    $("kpi-jobs").textContent = kpis.todays_jobs;
    $("kpi-hitl").textContent = kpis.hitl_pending;
    $("kpi-warranty").textContent = kpis.warranty_claims;
    $("kpi-rev").textContent = `₹${(kpis.revenue_inr / 100000).toFixed(2)}L`;
    $("hitl-nav-badge").textContent = kpis.hitl_pending;

    // Latest Job Card on Mechanic App
    const latest = job_cards[0];
    if (latest) {
      $("mc-jc-id").textContent = `#${latest.job_card_id}`;
      $("mc-jc-vehicle").textContent = `${latest.vehicle} · ${latest.reg_no}`;
      $("mc-jc-km").textContent = `${latest.odometer_km.toLocaleString()} km · ${latest.technician}`;
      $("mc-jc-services").innerHTML = latest.services.map((s) => `• ${s}`).join("<br>");
      $("mc-jc-status").textContent = `${latest.status} | ${latest.warranty_status}`;
    }

    // Mechanic Inventory mini list
    const invBox = $("mc-inventory");
    invBox.innerHTML = inventory
      .slice(0, 4)
      .map((item) => {
        const cls =
          item.qty_in_stock >= 3
            ? "text-emerald-400"
            : item.qty_in_stock > 0
            ? "text-amber-300"
            : "text-rose-400";
        const label =
          item.qty_in_stock > 0 ? `${item.qty_in_stock} ${item.unit}` : `Backorder (${item.eta_days}d)`;
        return `<div class="flex items-center justify-between text-xs py-1 border-b border-white/5 last:border-0">
          <span class="text-slate-300 truncate pr-2">${item.name}</span>
          <span class="font-semibold ${cls} shrink-0">${label}</span>
        </div>`;
      })
      .join("");

    // Service Advisor Pending HITL Cards
    const pending = hitl_requests.filter((h) => h.status === "Pending");
    const hitlContainer = $("advisor-hitl-list");
    if (pending.length === 0) {
      hitlContainer.innerHTML = `<div class="rounded-xl border border-emerald-500/20 bg-emerald-950/20 p-4 text-xs text-emerald-300">✅ All HITL approvals cleared. Technicians notified.</div>`;
    } else {
      hitlContainer.innerHTML = pending
        .map(
          (req) => `
        <div class="rounded-xl border border-amber-500/40 bg-amber-950/20 overflow-hidden">
          <div class="bg-amber-950/40 px-4 py-2 border-b border-amber-500/30 flex items-center justify-between">
            <span class="text-xs font-bold text-amber-300">⚠️ ${req.job_card_id} · ${req.vehicle}</span>
            <span class="text-[10px] font-extrabold bg-amber-400 text-slate-950 px-2 py-0.5 rounded-full">${req.reason}</span>
          </div>
          <div class="p-3 space-y-2.5">
            <div class="grid grid-cols-3 gap-2 text-xs">
              <div class="bg-black/25 rounded-lg p-2"><div class="text-[10px] text-slate-400 uppercase">Repair</div><div class="font-semibold text-slate-100">${req.repair}</div></div>
              <div class="bg-black/25 rounded-lg p-2"><div class="text-[10px] text-slate-400 uppercase">Estimate</div><div class="font-bold text-amber-300">₹${req.estimate_inr.toLocaleString()}</div></div>
              <div class="bg-black/25 rounded-lg p-2"><div class="text-[10px] text-slate-400 uppercase">Tech</div><div class="font-semibold text-slate-100">${req.technician}</div></div>
            </div>
            <div class="text-[11px] text-slate-300 bg-black/20 rounded-lg p-2">📖 ${req.warranty_note}</div>
            <div class="flex gap-2">
              <button onclick="window.resolveHitl('${req.hitl_id}','Approved')" class="flex-1 bg-emerald-600 hover:bg-emerald-500 text-white text-xs font-bold py-2 rounded-lg transition cursor-pointer">✅ Approve ₹${req.estimate_inr.toLocaleString()}</button>
              <button onclick="window.resolveHitl('${req.hitl_id}','Modified')" class="px-4 bg-slate-800 hover:bg-slate-700 text-slate-200 text-xs font-semibold py-2 rounded-lg transition cursor-pointer">✏️ 50% Goodwill</button>
              <button onclick="window.resolveHitl('${req.hitl_id}','Rejected')" class="px-4 bg-rose-950/80 hover:bg-rose-900 border border-rose-500/30 text-rose-200 text-xs font-semibold py-2 rounded-lg transition cursor-pointer">✕ Reject</button>
            </div>
          </div>
        </div>`
        )
        .join("");
    }

    // Job Cards Table
    $("advisor-jc-table").innerHTML = job_cards
      .map((jc) => {
        const wCls =
          jc.warranty_status === "Covered"
            ? "bg-emerald-950 text-emerald-300 border-emerald-500/30"
            : jc.warranty_status === "Borderline"
            ? "bg-amber-950 text-amber-300 border-amber-500/30"
            : "bg-rose-950 text-rose-300 border-rose-500/30";
        const sCls =
          jc.status === "Approved" || jc.status === "Done"
            ? "bg-emerald-950 text-emerald-300 border-emerald-500/30"
            : jc.status === "HITL Pending"
            ? "bg-amber-950 text-amber-300 border-amber-500/30"
            : "bg-blue-950 text-blue-300 border-blue-500/30";
        return `<tr class="border-b border-white/5 text-xs">
          <td class="py-2.5 px-2 font-semibold text-indigo-300">${jc.job_card_id}</td>
          <td class="py-2.5 px-2 text-slate-200">${jc.vehicle} <span class="text-slate-500">· ${jc.reg_no}</span></td>
          <td class="py-2.5 px-2 text-slate-300">${jc.technician}</td>
          <td class="py-2.5 px-2 text-slate-300">${jc.services.join(", ")}</td>
          <td class="py-2.5 px-2"><span class="px-2 py-0.5 rounded-full text-[10px] border ${wCls}">${jc.warranty_status}</span></td>
          <td class="py-2.5 px-2"><span class="px-2 py-0.5 rounded-full text-[10px] border ${sCls}">${jc.status}</span></td>
          <td class="py-2.5 px-2"><button onclick="window.openInvoice('${jc.job_card_id}')" class="text-[10px] px-2 py-0.5 rounded bg-slate-800 hover:bg-slate-700 border border-white/10 text-emerald-300 font-semibold cursor-pointer">📄 View</button></td>
        </tr>`;
      })
      .join("");
  }

  function connectStateWs() {
    const proto = location.protocol === "https:" ? "wss" : "ws";
    stateWs = new WebSocket(`${proto}://${location.host}/ws/state`);
    stateWs.onmessage = (e) => {
      const msg = JSON.parse(e.data);
      if (msg.state) renderState(msg.state);
      if (msg.type === "warranty_queried" && msg.payload?.result) {
        const r = msg.payload.result;
        $("mc-warranty-box").classList.remove("hidden");
        $("mc-warranty-text").textContent = r.policy_summary || "No TSB found";
        $("mc-warranty-src").textContent = `📄 ${r.oem || "OEM"} ${r.tsb_id || ""}, Page ${r.page || "-"}`;
      } else if (msg.type === "tsb_uploaded" && msg.payload) {
        const box = $("pdf-upload-status");
        if (box) {
          const ids = (msg.payload.docs || []).map((d) => `${d.tsb_id} (${d.component})`).join(", ");
          box.textContent = `✅ Indexed ${msg.payload.added} new rule(s) from ${msg.payload.filename}: ${ids}. Total OEM TSBs: ${msg.payload.total_tsb}`;
          box.classList.remove("hidden");
        }
      }
    };
    stateWs.onclose = () => setTimeout(connectStateWs, 2000);
  }

  async function startVoice() {
    if (isLive) return stopVoice();
    $("mic-status").textContent = "Connecting to Gemini Live...";

    const proto = location.protocol === "https:" ? "wss" : "ws";
    voiceWs = new WebSocket(`${proto}://${location.host}/ws/voice`);
    voiceWs.binaryType = "arraybuffer";

    voiceWs.onmessage = async (event) => {
      if (event.data instanceof ArrayBuffer) {
        playPcm24k(event.data);
        return;
      }
      const msg = JSON.parse(event.data);
      if (msg.type === "session_ready") {
        $("mic-status").textContent = `🟢 Live (${msg.model})`;
        await initMicCapture();
      } else if (msg.type === "user_transcript") {
        $("user-transcript").textContent = msg.text;
      } else if (msg.type === "ai_transcript") {
        $("ai-transcript").textContent += msg.text;
      } else if (msg.type === "turn_complete") {
        // Keep last response readable, reset on next turn
      } else if (msg.type === "interrupted") {
        stopPlaybackQueue();
        $("ai-transcript").textContent = "[Barge-in detected — listening...]";
      } else if (msg.type === "latency") {
        $("latency-badge").textContent = `⚡ ${msg.ms} ms`;
      } else if (msg.type === "tool_call") {
        addToolBadge(msg.name, msg.args);
        $("ai-transcript").textContent = "";
      } else if (msg.type === "error") {
        $("mic-status").textContent = `⚠️ ${msg.message}`;
      }
    };

    voiceWs.onclose = () => {
      if (isLive) stopVoice();
    };
  }

  async function initMicCapture() {
    try {
      micStream = await navigator.mediaDevices.getUserMedia({
        audio: {
          channelCount: 1,
          sampleRate: 16000,
          echoCancellation: true,
          noiseSuppression: true,
          autoGainControl: true,
        },
      });
      audioCtx = new (window.AudioContext || window.webkitAudioContext)({ sampleRate: 16000 });
      await audioCtx.audioWorklet.addModule("/static/pcm-processor.js");
      const source = audioCtx.createMediaStreamSource(micStream);
      workletNode = new AudioWorkletNode(audioCtx, "pcm-capture-processor");

      workletNode.port.onmessage = (e) => {
        if (!voiceWs || voiceWs.readyState !== WebSocket.OPEN) return;
        voiceWs.send(e.data.pcm);
        const db = Math.min(98, Math.max(45, Math.round(65 + 20 * Math.log10(e.data.rms + 1e-4))));
        $("db-meter").textContent = `${db} dB`;
      };

      source.connect(workletNode);
      workletNode.connect(audioCtx.destination);
      isLive = true;
      $("mic-btn").classList.add("ring-4", "ring-emerald-400/50", "bg-emerald-600");
      $("mic-btn").textContent = "⏹ Stop";
    } catch (err) {
      $("mic-status").textContent = `Mic error: ${err.message} (use quick text prompts below)`;
      isLive = true;
      $("mic-btn").textContent = "⏹ Stop";
    }
  }

  function stopVoice() {
    isLive = false;
    stopPlaybackQueue();
    if (workletNode) { workletNode.disconnect(); workletNode = null; }
    if (audioCtx) { audioCtx.close(); audioCtx = null; }
    if (micStream) { micStream.getTracks().forEach((t) => t.stop()); micStream = null; }
    if (voiceWs) { voiceWs.close(); voiceWs = null; }
    $("mic-btn").classList.remove("ring-4", "ring-emerald-400/50", "bg-emerald-600");
    $("mic-btn").textContent = "🎙️ Start Voice";
    $("mic-status").textContent = "Disconnected";
  }

  window.sendQuickPrompt = async (text) => {
    if (!voiceWs || voiceWs.readyState !== WebSocket.OPEN) {
      await startVoice();
      await new Promise((r) => setTimeout(r, 1200));
    }
    $("user-transcript").textContent = text;
    $("ai-transcript").textContent = "";
    if (voiceWs && voiceWs.readyState === WebSocket.OPEN) {
      voiceWs.send(JSON.stringify({ type: "text", text }));
    }
  };

  window.resolveHitl = async (hitlId, decision) => {
    const body = { decision, advisor: "Priya Sharma" };
    if (decision === "Modified") body.modified_inr = 4100;
    await fetch(`/api/hitl/${hitlId}`, {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify(body),
    });
  };

  window.resetDemo = async () => {
    await fetch("/api/reset", { method: "POST" });
    $("tool-log").innerHTML = "";
    $("mc-warranty-box").classList.add("hidden");
    $("user-transcript").textContent = 'Tap Start Voice and say: "Swift Dzire MH12 AB 1234 ka job card banao — engine oil change, front brake pads replace, aur clutch check."';
    $("ai-transcript").textContent = "";
  };

  window.toggleNoiseSim = () => {
    if (!noiseOn) {
      noiseCtx = new (window.AudioContext || window.webkitAudioContext)();
      const bufferSize = noiseCtx.sampleRate * 2;
      const buffer = noiseCtx.createBuffer(1, bufferSize, noiseCtx.sampleRate);
      const data = buffer.getChannelData(0);
      let lastOut = 0;
      for (let i = 0; i < bufferSize; i++) {
        const white = Math.random() * 2 - 1;
        data[i] = (lastOut + 0.04 * white) / 1.04;
        lastOut = data[i];
      }
      const src = noiseCtx.createBufferSource();
      src.buffer = buffer;
      src.loop = true;
      noiseGain = noiseCtx.createGain();
      noiseGain.gain.value = 0.08;
      src.connect(noiseGain);
      noiseGain.connect(noiseCtx.destination);
      src.start();
      noiseOn = true;
      $("noise-btn").textContent = "🔊 85dB Noise: ON";
      $("noise-btn").classList.add("bg-amber-600/40", "border-amber-400");
    } else {
      if (noiseCtx) noiseCtx.close();
      noiseCtx = null;
      noiseOn = false;
      $("noise-btn").textContent = "🔇 85dB Noise Sim";
      $("noise-btn").classList.remove("bg-amber-600/40", "border-amber-400");
    }
  };

  window.setRole = (role) => {
    const mech = $("panel-mechanic");
    const mgr = $("panel-manager");
    const headerSub = $("header-sub");
    const noiseBtn = $("noise-btn");
    const dbMeter = $("db-meter");
    const latencyBadge = $("latency-badge");
    const url = new URL(window.location);

    if (role === "split") {
      url.searchParams.delete("role");
      mech.style.display = "";
      mgr.style.display = "";
      mech.classList.remove("hidden", "lg:col-span-12", "max-w-md", "mx-auto", "w-full");
      mech.classList.add("lg:col-span-5");
      mgr.classList.remove("hidden", "lg:col-span-12", "max-w-2xl", "mx-auto", "w-full");
      mgr.classList.add("lg:col-span-7");
      if (headerSub) headerSub.textContent = "Hands-Free Hinglish Voice AI Copilot · Gemini Live API + OEM Warranty RAG + HITL";
      if (noiseBtn) noiseBtn.style.display = "";
      if (dbMeter) dbMeter.style.display = "";
      if (latencyBadge) latencyBadge.style.display = "";
    } else if (role === "mechanic") {
      url.searchParams.set("role", "mechanic");
      mech.style.display = "";
      mgr.style.display = "none";
      mech.classList.remove("hidden", "lg:col-span-5");
      mech.classList.add("lg:col-span-12", "max-w-md", "mx-auto", "w-full");
      mgr.classList.add("hidden");
      if (headerSub) headerSub.textContent = "📱 Workshop Worker App · Hinglish Voice Copilot";
      if (noiseBtn) noiseBtn.style.display = "";
      if (dbMeter) dbMeter.style.display = "";
      if (latencyBadge) latencyBadge.style.display = "";
    } else if (role === "manager") {
      url.searchParams.set("role", "manager");
      mech.style.display = "none";
      mgr.style.display = "";
      mgr.classList.remove("hidden", "lg:col-span-7");
      mgr.classList.add("lg:col-span-12", "max-w-2xl", "mx-auto", "w-full");
      mech.classList.add("hidden");
      if (headerSub) headerSub.textContent = "👔 Workshop Manager App · Live DMS & HITL Approvals";
      if (noiseBtn) noiseBtn.style.display = "none";
      if (dbMeter) dbMeter.style.display = "none";
      if (latencyBadge) latencyBadge.style.display = "none";
    }
    window.history.replaceState({}, "", url);
    ["split", "mechanic", "manager"].forEach((r) => {
      const btn = $(`role-${r}`);
      if (!btn) return;
      if (r === role) {
        btn.classList.add("bg-indigo-600", "text-white");
        btn.classList.remove("text-slate-300");
      } else {
        btn.classList.remove("bg-indigo-600", "text-white");
        btn.classList.add("text-slate-300");
      }
    });
  };

  window.openInvoice = (jcId) => {
    if (!lastState || !lastState.job_cards.length) return;
    const jc = jcId
      ? lastState.job_cards.find((j) => j.job_card_id === jcId)
      : lastState.job_cards[0];
    if (!jc) return;

    $("inv-sub").textContent = `${jc.job_card_id} · Status: ${jc.status} · Warranty: ${jc.warranty_status}`;
    $("inv-vehicle").textContent = `${jc.vehicle} (${jc.reg_no})`;
    $("inv-tech").textContent = jc.technician;
    $("inv-sms-status").classList.add("hidden");

    const priceMap = [
      ["oil", 1200],
      ["brake", 2400],
      ["clutch", 8200],
      ["ac", 0],
      ["battery", 0],
      ["lower arm", 5800],
    ];
    let subtotal = 0;
    const rows = jc.services.map((srv) => {
      const lower = srv.toLowerCase();
      let amt = 1500;
      for (const [kw, p] of priceMap) {
        if (lower.includes(kw)) { amt = p; break; }
      }
      if (jc.warranty_status === "Covered") amt = 0;
      subtotal += amt;
      return `<div class="flex justify-between text-slate-200"><span>${srv}</span><span class="font-semibold">${amt === 0 ? "₹0 (Warranty)" : "₹" + amt.toLocaleString()}</span></div>`;
    });
    if (jc.estimate_inr && subtotal === 0 && jc.warranty_status !== "Covered") {
      subtotal = jc.estimate_inr;
    }
    const gst = Math.round(subtotal * 0.18);
    const total = subtotal + gst;
    rows.push(`<div class="flex justify-between text-slate-400 pt-1 border-t border-white/10"><span>GST (18%)</span><span>₹${gst.toLocaleString()}</span></div>`);
    $("inv-items").innerHTML = rows.join("");
    $("inv-total").textContent = `₹${total.toLocaleString()}`;
    $("invoice-modal").classList.remove("hidden");
  };

  window.closeInvoice = () => {
    $("invoice-modal").classList.add("hidden");
  };

  window.sendCustomerWhatsapp = () => {
    const sub = $("inv-sub").textContent;
    const total = $("inv-total").textContent;
    const box = $("inv-sms-status");
    box.textContent = `✅ WhatsApp & SMS sent to customer: "${sub} — Total ${total}."`;
    box.classList.remove("hidden");
  };

  async function handlePartPhoto(file) {
    if (!file) return;
    const img = new Image();
    const reader = new FileReader();
    reader.onload = () => {
      img.onload = async () => {
        const maxDim = 768;
        const scale = Math.min(1, maxDim / Math.max(img.width, img.height));
        const canvas = document.createElement("canvas");
        canvas.width = Math.round(img.width * scale);
        canvas.height = Math.round(img.height * scale);
        canvas.getContext("2d").drawImage(img, 0, 0, canvas.width, canvas.height);
        const dataUrl = canvas.toDataURL("image/jpeg", 0.8);
        const base64 = dataUrl.split(",")[1];

        $("photo-preview-img").src = dataUrl;
        $("photo-preview-wrap").classList.remove("hidden");
        $("photo-preview-wrap").classList.add("flex");

        if (!voiceWs || voiceWs.readyState !== WebSocket.OPEN) {
          await startVoice();
          await new Promise((r) => setTimeout(r, 1200));
        }
        $("ai-transcript").textContent = "";
        if (voiceWs && voiceWs.readyState === WebSocket.OPEN) {
          voiceWs.send(JSON.stringify({ type: "image", data: base64, mime_type: "image/jpeg" }));
        }
      };
      img.src = reader.result;
    };
    reader.readAsDataURL(file);
  }

  async function handleTsbPdfUpload(file) {
    if (!file) return;
    const box = $("pdf-upload-status");
    if (box) {
      box.textContent = `⏳ Gemini is reading "${file.name}" and indexing warranty/TSB rules into RAG...`;
      box.classList.remove("hidden");
    }
    const reader = new FileReader();
    reader.onload = async () => {
      try {
        const base64 = reader.result.split(",")[1];
        const res = await fetch("/api/upload-tsb-pdf", {
          method: "POST",
          headers: { "Content-Type": "application/json" },
          body: JSON.stringify({ filename: file.name, data_base64: base64 }),
        });
        const data = await res.json();
        if (!res.ok) throw new Error(data.detail || "Upload failed");
      } catch (err) {
        if (box) box.textContent = `⚠️ PDF upload failed: ${err.message}`;
      }
    };
    reader.readAsDataURL(file);
  }

  document.addEventListener("DOMContentLoaded", () => {
    if ("serviceWorker" in navigator) {
      navigator.serviceWorker.register("/sw.js").catch(() => {});
    }
    const params = new URLSearchParams(window.location.search);
    const initialRole = params.get("role");
    if (initialRole === "mechanic" || initialRole === "manager") {
      window.setRole(initialRole);
    }
    connectStateWs();
    $("mic-btn").addEventListener("click", startVoice);
    const photoInput = $("part-photo-input");
    if (photoInput) {
      photoInput.addEventListener("change", (e) => handlePartPhoto(e.target.files?.[0]));
    }
    const pdfInput = $("tsb-pdf-input");
    if (pdfInput) {
      pdfInput.addEventListener("change", (e) => handleTsbPdfUpload(e.target.files?.[0]));
    }
  });
})();
