(() => {
  "use strict";

  const state = {
    page: "home",
    homeRange: "today",
    homeSearch: "",
    meetingsSearch: "",
    dictSearch: "",
    snippetSearch: "",
    app: null, // What the app is doing. It sends this itself after every change.
    config: null,
    history: [],
    meetings: [],
    selectedMeetingStem: null,
    dictionary: {},
    snippets: {},
    scratchpad: [],
    selectedNoteId: null,
    unsavedNotes: new Map(), // The id of a note, and the timer that will save it.
    modelsData: null,
    audioSources: [],
    stats: {},
    lastNotice: null, // The number of the newest message that was shown.
  };

  const $ = (sel) => document.querySelector(sel);
  const $$ = (sel) => Array.from(document.querySelectorAll(sel));

  const ICON_COPY = `<svg viewBox="0 0 20 20" fill="none" stroke="currentColor" stroke-width="1.5" stroke-linecap="round" stroke-linejoin="round"><rect x="7" y="7" width="9" height="9" rx="1.5"/><path d="M4 13V5a1.5 1.5 0 0 1 1.5-1.5H13"/></svg>`;
  const ICON_TRASH = `<svg viewBox="0 0 20 20" fill="none" stroke="currentColor" stroke-width="1.5" stroke-linecap="round" stroke-linejoin="round"><path d="M4 6h12M8 6V4h4v2M6 6l.8 10h6.4L14 6"/></svg>`;

  // ---------- Utilities ----------
  function escapeHtml(str) {
    return String(str ?? "")
      .replace(/&/g, "&amp;")
      .replace(/</g, "&lt;")
      .replace(/>/g, "&gt;")
      .replace(/"/g, "&quot;")
      .replace(/'/g, "&#39;");
  }

  function showToast(msg, milliseconds = 2100) {
    const el = $("#toast");
    if (!el) return;
    el.textContent = msg;
    el.hidden = false;
    clearTimeout(el._timer);
    el._timer = setTimeout(() => {
      el.hidden = true;
    }, milliseconds);
  }

  async function api(path, opts = {}) {
    const res = await fetch(path, {
      headers: { "Content-Type": "application/json", ...(opts.headers || {}) },
      ...opts,
    });
    const isJson = (res.headers.get("content-type") || "").includes("application/json");
    if (res.status === 403 && !isJson) showLocked();
    if (!isJson) throw new Error("SuperFlow sent an answer that this page does not understand.");
    const data = await res.json();
    if (!res.ok) throw new Error(data.error || "Something went wrong.");
    return data;
  }

  /** Ask before something is lost for good. Returns whether the user agrees. */
  function askFirst(question, detail, button) {
    const dialog = $("#ask-dialog");
    $("#ask-question").textContent = question;
    $("#ask-detail").textContent = detail;
    $("#ask-yes").textContent = button;
    dialog.returnValue = "";
    dialog.showModal();
    return new Promise((resolve) => {
      dialog.addEventListener("close", () => resolve(dialog.returnValue === "yes"), { once: true });
    });
  }

  /** Run a loader only once at a time. If it is needed again meanwhile, it runs once more at the end. */
  function oneAtATime(load) {
    let running = null;
    let again = false;
    return () => {
      again = Boolean(running);
      running ??= (async () => {
        try {
          do {
            again = false;
            await load();
          } while (again);
        } finally {
          running = null;
        }
      })();
      return running;
    };
  }

  // The secret that opens the Hub changes when SuperFlow restarts, so an old window stops working.
  function showLocked() {
    document.body.innerHTML = `
      <main class="empty-state">
        <p class="empty-title">SuperFlow was restarted</p>
        <p class="empty-sub">Close this window and open the Hub again from the pill.</p>
      </main>`;
  }

  function parseTs(ts) {
    if (!ts) return null;
    const d = new Date(typeof ts === "number" && ts < 1e12 ? ts * 1000 : ts);
    return Number.isNaN(d.getTime()) ? null : d;
  }

  function isToday(ts) {
    const d = parseTs(ts);
    if (!d) return false;
    const now = new Date();
    return d.getFullYear() === now.getFullYear() &&
      d.getMonth() === now.getMonth() &&
      d.getDate() === now.getDate();
  }

  function formatRowTime(ts) {
    const d = parseTs(ts);
    if (!d) return String(ts || "");
    if (isToday(ts)) {
      return d.toLocaleTimeString(undefined, { hour: "numeric", minute: "2-digit" });
    }
    return d.toLocaleDateString(undefined, { month: "short", day: "numeric" });
  }

  function localDateKey(dt) {
    const y = dt.getFullYear();
    const m = String(dt.getMonth() + 1).padStart(2, "0");
    const d = String(dt.getDate()).padStart(2, "0");
    return `${y}-${m}-${d}`;
  }

  function formatDuration(sec) {
    const s = Math.max(0, Math.floor(Number(sec) || 0));
    const m = Math.floor(s / 60);
    const r = s % 60;
    return `${String(m).padStart(2, "0")}:${String(r).padStart(2, "0")}`;
  }

  function renderMarkdown(md) {
    const lines = String(md || "").split(/\r?\n/);
    let html = "";
    let inList = false;

    const inline = (text) =>
      escapeHtml(text)
        .replace(/`([^`]+)`/g, "<code>$1</code>")
        .replace(/\*\*([^*]+)\*\*/g, "<strong>$1</strong>")
        .replace(/\*([^*]+)\*/g, "<em>$1</em>");

    for (const raw of lines) {
      const line = raw.trimEnd();
      if (/^#{1,3}\s+/.test(line)) {
        if (inList) { html += "</ul>"; inList = false; }
        const level = line.match(/^#+/)[0].length;
        html += `<h${level}>${inline(line.replace(/^#+\s+/, ""))}</h${level}>`;
      } else if (/^[-*]\s+/.test(line)) {
        if (!inList) { html += "<ul>"; inList = true; }
        html += `<li>${inline(line.replace(/^[-*]\s+/, ""))}</li>`;
      } else if (line.trim() === "") {
        if (inList) { html += "</ul>"; inList = false; }
      } else {
        if (inList) { html += "</ul>"; inList = false; }
        html += `<p>${inline(line)}</p>`;
      }
    }
    if (inList) html += "</ul>";
    return html || `<p class="empty-sub">No content.</p>`;
  }

  async function copyText(text, label = "Copied") {
    try {
      await navigator.clipboard.writeText(text || "");
      showToast(label);
    } catch {
      const ta = document.createElement("textarea");
      ta.value = text || "";
      document.body.appendChild(ta);
      ta.select();
      document.execCommand("copy");
      ta.remove();
      showToast(label);
    }
  }

  // ---------- Theme ----------
  function applyTheme(theme) {
    const next = theme === "dark" ? "dark" : "light";
    document.documentElement.setAttribute("data-theme", next);
    localStorage.setItem("superflow-theme", next);
    const sel = $("#setting-theme");
    if (sel) sel.value = next;
  }

  async function setTheme(theme) {
    applyTheme(theme);
    try {
      await api("/api/config", {
        method: "POST",
        body: JSON.stringify({ theme }),
      });
    } catch (err) {
      console.error("Failed to persist theme:", err);
    }
  }

  // ---------- Navigation ----------
  function switchPage(page) {
    if (!$(`#page-${page}`)) return;
    state.page = page;
    $$(".nav-item").forEach((btn) => {
      btn.classList.toggle("active", btn.dataset.page === page);
    });
    $$(".page").forEach((sec) => {
      sec.classList.toggle("active", sec.dataset.page === page);
    });
    loadPageData(page);
  }

  async function loadPageData(page) {
    try {
      if (page === "home") {
        await Promise.all([loadStats(), loadHistory()]);
      } else if (page === "meetings") {
        await loadMeetings();
      } else if (page === "models") {
        await loadModels();
      } else if (page === "insights") {
        await loadStats();
        renderInsights();
      } else if (page === "dictionary") {
        await loadDictionary();
      } else if (page === "snippets") {
        await loadSnippets();
      } else if (page === "scratchpad") {
        await loadScratchpad();
      } else if (page === "settings") {
        await Promise.all([loadModels(), loadAudioSources(), loadConfig(), loadDesktop(), loadLlmStatus()]);
      }
    } catch (err) {
      console.error(`Error loading ${page}:`, err);
    }
  }

  // ---------- What the app is doing ----------
  // Which pages show the things that have changed.
  const SHOWN_ON = {
    history: ["home", "insights"],
    meetings: ["home", "insights", "meetings"],
    models: ["models"],
    settings: ["dictionary", "snippets", "settings"],
  };

  /** Listen to the app. It reports every change, so this page never has to ask. */
  function listen() {
    const events = new EventSource("/api/events");
    events.onmessage = (event) => showApp(JSON.parse(event.data));
    events.onerror = () => {
      // The browser tries again by itself, unless the app refuses this window's old secret.
      if (events.readyState === EventSource.CLOSED) showLocked();
      else showApp({ ...state.app, running: false, state: "idle", meeting: "idle" });
    };
  }

  function showApp(app) {
    const before = state.app;
    state.app = app;
    if (before?.hotkey !== app.hotkey) renderHotkey(app.hotkey);
    if (app.theme) applyTheme(app.theme);
    renderStatus(app);
    renderMeetingControls(app);
    renderAlert(app);
    renderMeetingProgress(app);
    showNotices(app.notices || []);
    if (before?.changes && app.changes) {
      const changed = Object.keys(SHOWN_ON).filter((name) => app.changes[name] !== before.changes[name]);
      if (changed.some((name) => SHOWN_ON[name].includes(state.page))) loadPageData(state.page);
      else if (state.page === "settings" && changed.includes("models")) loadModels(); // Only the list of models.
    }
    if (state.page === "models" && state.modelsData) renderActiveModel(state.modelsData);
  }

  function showNotices(notices) {
    const newest = notices.at(-1);
    if (!newest) return;
    const isNews = state.lastNotice === null ? Date.now() / 1000 - newest.time < 5 : newest.number > state.lastNotice;
    state.lastNotice = newest.number;
    if (isNews) showToast(newest.text, newest.problem ? 8000 : undefined);
  }

  /** Return the words and the colour that describe what the app is doing. */
  function describe(app) {
    if (!app.running) return ["Not running", "off"];
    if (app.state === "recording") return [app.silent ? "I cannot hear you" : "Recording", "recording"];
    if (app.state === "transcribing") return ["Transcribing", "busy"];
    if (app.state === "writing") return ["Writing", "busy"];
    if (app.meeting === "recording") return ["Meeting", "meeting"];
    if (app.meeting === "transcribing") return ["Writing meeting notes", "busy"];
    return {
      loading: ["Loading model", "busy"],
      missing: ["No model yet", "attention"],
      failed: ["Model problem", "attention"],
    }[app.model_state] || ["Ready", "ready"];
  }

  /** Show the hotkey that is really set on this desktop. */
  function renderHotkey(keys) {
    const words = keys
      ? keys.split("+").map((key) => `<kbd>${escapeHtml(key)}</kbd>`).join(" ")
      : `<span class="setting-desc">None yet</span>`;
    document.querySelectorAll("[data-hotkey]").forEach((el) => (el.innerHTML = words));
    $("#setting-hotkey-btn").textContent = keys ? "Remove" : "Set up";
    if (state.page === "home") renderHistory(); // Its advice for new users names the hotkey.
  }

  function renderStatus(app) {
    const [words, look] = describe(app);
    $("#pill-status-dot").className = `status-dot ${look}`;
    $("#pill-status-text").textContent = `${words} · ${app.model_name}`;
    $("#home-model-val").textContent = app.model_name;
    $("#home-dictate-btn").textContent = app.state === "recording" ? "Finish" : "Dictate";
    $("#home-meeting-btn").textContent = app.meeting === "recording" ? "Finish Meeting" : "Start Meeting";
    for (const id of ["home-dictate-btn", "home-meeting-btn", "meetings-record-btn", "insights-meeting-btn"]) {
      $(`#${id}`).disabled = !app.running;
    }
    const name = (app.user_name || "").trim();
    $("#home-greeting").innerHTML = name ? `Welcome back, <em>${escapeHtml(name)}</em>` : "Welcome back";
  }

  /** Tell the user on the Home page if something needs their help. */
  function renderAlert(app) {
    const count = app.unfinished;
    let alert = null;
    if (!app.running) {
      alert = ["SuperFlow is not running", "Start it from your apps, or with: superflow run", []];
    } else if (app.model_state === "missing") {
      const detail = "It turns your speech into text on this computer. Nothing is sent anywhere.";
      alert = ["Choose a speech model to begin", detail, [["models", "Choose a model"]]];
    } else if (app.model_state === "failed") {
      alert = ["The speech model does not work", app.model_problem, [["models", "Open Models"]]];
    } else if (count && app.state === "idle") {
      const title = count === 1 ? "One recording has no text yet" : `${count} recordings have no text yet`;
      alert = [title, "The words will appear in the list below.", [["retry", "Try again"], ["discard", "Delete"]]];
    }
    const box = $("#home-alert");
    const html = alert && `
      <div class="banner-copy"><strong>${escapeHtml(alert[0])}</strong><span>${escapeHtml(alert[1])}</span></div>
      <div class="toolbar-actions">${alert[2]
        .map(([action, words]) => `<button class="btn btn-secondary" type="button" data-alert="${action}">${words}</button>`)
        .join("")}</div>`;
    box.hidden = !alert;
    if (alert && box.dataset.shown !== html) {
      box.innerHTML = html; // Only if it is different, or a button could vanish under the mouse.
      box.dataset.shown = html;
    }
  }

  async function answerAlert(action) {
    if (action === "models") {
      switchPage("models");
    } else if (action === "retry") {
      triggerAction("retry");
    } else if (await askFirst("Delete these recordings?", "Their words will be lost.", "Delete")) {
      triggerAction("discard");
    }
  }

  async function triggerAction(action) {
    try {
      await api("/api/action", {
        method: "POST",
        body: JSON.stringify({ action }),
      });
    } catch (err) {
      console.error("Action failed:", err);
      showToast(err.message);
    }
  }

  // ---------- 1. Home ----------
  const loadStats = oneAtATime(async () => {
    const data = (state.stats = await api("/api/stats"));
    $("#home-stat-total-words").textContent = Number(data.total_words || 0).toLocaleString();
    $("#home-stat-meetings").textContent = Number(data.meetings_count || 0).toLocaleString();
    $("#home-stat-streak").textContent = Number(data.streak_days || 0).toLocaleString();
  });

  const loadHistory = oneAtATime(async () => {
    state.history = (await api("/api/history")).items;
    renderHistory();
  });

  function renderHistory() {
    const container = $("#home-feed-list");
    const q = state.homeSearch.trim().toLowerCase();
    const label = $("#home-feed-label");

    let items = state.history.filter((entry) => {
      const ts = entry.ts || entry.timestamp;
      if (state.homeRange === "today" && ts && !isToday(ts)) return false;
      if (state.homeRange === "past" && ts && isToday(ts)) return false;
      if (q) return String(entry.text || "").toLowerCase().includes(q);
      return true;
    });

    if (label) {
      label.textContent = state.homeRange === "today" ? "TODAY'S DICTATIONS" : "PAST DICTATIONS";
    }

    // Fallback: if Today has 0 items and user hasn't searched, show empty state cleanly
    if (items.length === 0) {
      container.innerHTML = `
        <div class="empty-state">
          <p class="empty-title">${q ? "No matching dictations" : state.homeRange === "today" ? "No dictations today" : "No past dictations"}</p>
          <p class="empty-sub">${q ? "Try a different filter." : `${state.app?.hotkey ? `Press ${escapeHtml(state.app.hotkey)} or click` : "Click"} Dictate to start.`}</p>
        </div>`;
      return;
    }

    container.innerHTML = items
      .map((entry, i) => {
        const entryId = String(entry.id ?? entry.index ?? i);
        return `
          <div class="feed-row">
            <span class="feed-time">${escapeHtml(formatRowTime(entry.ts || entry.timestamp))}</span>
            <p class="feed-body">${escapeHtml(entry.text || "")}</p>
            <div class="row-hover-actions">
              <button class="icon-btn" data-copy-idx="${escapeHtml(entryId)}" type="button" title="Copy" aria-label="Copy">${ICON_COPY}</button>
              <button class="icon-btn icon-btn-danger" data-del-idx="${escapeHtml(entryId)}" type="button" title="Delete" aria-label="Delete">${ICON_TRASH}</button>
            </div>
          </div>`;
      })
      .join("");

    container.querySelectorAll("[data-copy-idx]").forEach((btn) => {
      btn.addEventListener("click", () => {
        const id = btn.getAttribute("data-copy-idx");
        const found = state.history.find((e, i) => String(e.id ?? e.index ?? i) === id);
        if (found) copyText(found.text || "", "Dictation copied");
      });
    });

    container.querySelectorAll("[data-del-idx]").forEach((btn) => {
      btn.addEventListener("click", async () => {
        const idx = btn.getAttribute("data-del-idx");
        if (!(await askFirst("Delete this dictation?", "It cannot be brought back.", "Delete"))) return;
        try {
          await api(`/api/history/${encodeURIComponent(idx)}`, { method: "DELETE" });
          showToast("Deleted");
        } catch (err) {
          console.error("Delete history error:", err);
          showToast(err.message);
        }
      });
    });
  }

  // ---------- 2. Meetings ----------
  function renderMeetingControls(app) {
    const recording = app.meeting === "recording";
    const btn = $("#meetings-record-btn");
    btn.textContent = recording ? "Finish Meeting" : "Start Meeting";
    btn.classList.toggle("btn-primary", !recording);
    btn.classList.toggle("btn-danger", recording);
    $("#meeting-timer").hidden = !recording;
    $("#meeting-timer-value").textContent = formatDuration(app.meeting_seconds);
  }

  const loadMeetings = oneAtATime(async () => {
    state.meetings = (await api("/api/meetings")).items;
    if (!state.meetings.some((m) => m.stem === state.selectedMeetingStem)) {
      state.selectedMeetingStem = state.meetings[0]?.stem || null;
    }
    renderMeetingsList();
    if (state.selectedMeetingStem) await selectMeeting(state.selectedMeetingStem);
    else renderMeetingDetail(null);
  });

  function renderMeetingProgress(app) {
    const line = $("#meeting-progress");
    if (!line) return;
    const working = app.meeting === "transcribing";
    line.hidden = !working;
    line.textContent = `Writing the notes, ${Math.round(100 * (app.meeting_progress || 0))}%`;
    const retry = $("#meeting-retry-btn");
    if (retry) retry.hidden = working || !app.running;
  }

  /** Return a small label for a meeting that has no text yet. */
  function meetingBadge(m) {
    if (!m.status) return "";
    if (m.status === "recording") return `<span class="badge badge-danger">Recording</span>`;
    return `<span class="badge badge-downloading">No text yet</span>`;
  }

  function renderMeetingsList() {
    const list = $("#meetings-list");
    const q = state.meetingsSearch.trim().toLowerCase();
    const items = state.meetings.filter((m) => {
      if (!q) return true;
      return `${m.title || ""} ${m.stem || ""} ${m.preview || ""}`.toLowerCase().includes(q);
    });

    if (items.length === 0) {
      list.innerHTML = `<div class="empty-state"><p class="empty-title">No meetings</p><p class="empty-sub">Click Start Meeting to record.</p></div>`;
      return;
    }

    list.innerHTML = items
      .map((m) => `
        <button class="meeting-row ${m.stem === state.selectedMeetingStem ? "active" : ""}" data-stem="${escapeHtml(m.stem)}" type="button">
          <span class="meeting-row-title">${escapeHtml(m.title || m.stem)}</span>
          <span class="meeting-row-meta">${escapeHtml(formatRowTime(m.ts))}${m.duration ? ` · ${escapeHtml(formatDuration(m.duration))}` : ""} ${meetingBadge(m)}</span>
        </button>`)
      .join("");

    list.querySelectorAll("[data-stem]").forEach((btn) => {
      btn.addEventListener("click", () => selectMeeting(btn.getAttribute("data-stem")));
    });
  }

  async function selectMeeting(stem) {
    state.selectedMeetingStem = stem;
    renderMeetingsList();
    try {
      const detail = await api(`/api/meetings/${encodeURIComponent(stem)}`);
      renderMeetingDetail(detail);
    } catch (err) {
      console.error("Load meeting detail error:", err);
      showToast(err.message);
    }
  }

  function renderMeetingDetail(detail) {
    const el = $("#meeting-detail");
    const content = JSON.stringify(detail);
    if (el.dataset.shown === content) return; // Nothing is new, and the user may be listening to it.
    el.dataset.shown = content;
    if (!detail) {
      el.innerHTML = `<div class="empty-state"><p class="empty-title">Select a meeting</p><p class="empty-sub">Choose a saved meeting to read notes, transcript, and audio.</p></div>`;
      return;
    }

    const recording = detail.status === "recording";
    const waiting = detail.status && !recording;
    const audioHtml = detail.has_audio && !recording
      ? `<audio class="meeting-audio" controls preload="metadata" src="/api/meetings/${encodeURIComponent(detail.stem)}/audio"></audio>`
      : "";
    let body = renderMarkdown(detail.transcript);
    if (recording) {
      body = (detail.transcript || "").trim()
        ? `<p class="empty-sub">Live transcript — updating as the meeting runs…</p>${renderMarkdown(detail.transcript)}`
        : `<p class="empty-sub">Live transcript will appear here as the meeting runs.</p>`;
    }
    if (waiting) {
      const liveHtml = (detail.transcript || "").trim() ? renderMarkdown(detail.transcript) : "";
      body = `
        <p class="empty-sub">${escapeHtml(detail.problem || "The recording is saved. The text is not ready yet.")}</p>
        <p class="empty-sub" id="meeting-progress" hidden></p>
        <button class="btn btn-secondary" id="meeting-retry-btn" type="button">Try again</button>
        ${liveHtml}`;
    } else if (detail.problem) {
      body = `<p class="empty-sub">${escapeHtml(detail.problem)}</p>`;
    }

    const speakersHtml =
      !recording && !waiting && Array.isArray(detail.speakers) && detail.speakers.length > 0
        ? `<div class="meeting-chips">${detail.speakers
            .map(
              (spk) =>
                `<button type="button" class="meta-chip speaker-rename-btn" data-speaker="${escapeHtml(spk)}" title="Click to rename speaker">${escapeHtml(spk)} ✎</button>`
            )
            .join("")}</div>`
        : "";

    const summaryHtml =
      !recording && !waiting && (detail.ai_summary || "").trim()
        ? `<div class="ai-summary-card"><span class="micro-label">SUMMARY</span><div class="markdown-body">${renderMarkdown(detail.ai_summary)}</div></div>`
        : "";
    const summarizeBtn =
      !recording && !waiting && (detail.transcript || "").trim()
        ? `<button class="btn btn-secondary" id="btn-summarize-meeting" type="button">${(detail.ai_summary || "").trim() ? "Re-summarize" : "Summarize"}</button>`
        : "";

    el.innerHTML = `
      <div class="meeting-detail-header">
        <div>
          <h2 class="meeting-detail-title">${escapeHtml(detail.title || detail.stem)}</h2>
          <div class="meeting-chips">
            ${detail.ts ? `<span class="meta-chip">${escapeHtml(formatRowTime(detail.ts))}</span>` : ""}
            ${detail.duration ? `<span class="meta-chip">${escapeHtml(formatDuration(detail.duration))}</span>` : ""}
            ${detail.model ? `<span class="meta-chip">${escapeHtml(detail.model)}</span>` : ""}
            ${meetingBadge(detail)}
          </div>
          ${speakersHtml}
        </div>
        <div class="toolbar-actions">
          ${summarizeBtn}
          <button class="icon-btn" id="meeting-copy-btn" type="button" title="Copy note" aria-label="Copy note">${ICON_COPY}</button>
          <button class="icon-btn icon-btn-danger" id="meeting-delete-btn" type="button" ${recording ? "hidden" : ""} title="Delete meeting" aria-label="Delete meeting">${ICON_TRASH}</button>
        </div>
      </div>
      ${audioHtml}
      ${summaryHtml}
      <div class="markdown-body">${body}</div>`;
    if (state.app) renderMeetingProgress(state.app);

    $("#btn-summarize-meeting")?.addEventListener("click", async (e) => {
      const btn = e.currentTarget;
      const label = btn.textContent;
      btn.disabled = true;
      btn.textContent = "Summarizing…";
      try {
        const res = await api(`/api/meetings/${encodeURIComponent(detail.stem)}/summarize`, { method: "POST" });
        if (res?.meeting && state.selectedMeetingStem === detail.stem) renderMeetingDetail(res.meeting);
        showToast(res?.model ? `Summarized with ${res.model}` : "Summary saved");
      } catch (err) {
        showToast(err.message);
      } finally {
        if (btn.isConnected) {
          btn.disabled = false;
          btn.textContent = label;
        }
      }
    });
    $("#meeting-copy-btn").addEventListener("click", () => copyText(detail.markdown, "Meeting note copied"));
    el.querySelectorAll(".speaker-rename-btn").forEach((btn) => {
      btn.addEventListener("click", async () => {
        const oldName = btn.dataset.speaker || "";
        const nextName = window.prompt(`Rename "${oldName}" to:`, oldName);
        if (!nextName || !nextName.trim() || nextName.trim() === oldName) return;
        try {
          const res = await api(`/api/meetings/${encodeURIComponent(detail.stem)}/rename-speaker`, {
            method: "POST",
            body: JSON.stringify({ from: oldName, to: nextName.trim() }),
          });
          if (res?.meeting) renderMeetingDetail(res.meeting);
          showToast("Speaker renamed");
        } catch (err) {
          showToast(err.message);
        }
      });
    });
    $("#meeting-retry-btn")?.addEventListener("click", async () => {
      try {
        await api(`/api/meetings/${encodeURIComponent(detail.stem)}/retry`, { method: "POST" });
      } catch (err) {
        showToast(err.message);
      }
    });
    $("#meeting-delete-btn").addEventListener("click", async () => {
      const lost = "Its text and its recording cannot be brought back.";
      if (!(await askFirst("Delete this meeting?", lost, "Delete"))) return;
      try {
        await api(`/api/meetings/${encodeURIComponent(detail.stem)}`, { method: "DELETE" });
        showToast("Meeting deleted");
      } catch (err) {
        console.error("Delete meeting error:", err);
        showToast(err.message);
      }
    });
  }

  // ---------- 2b. Models ----------
  const RATING_BADGES = {
    Instant: "badge-installed",
    Good: "badge-installed",
    Slow: "badge-downloading",
    "Too slow": "badge-danger",
    "Too big": "badge-danger",
    "No space": "badge-danger",
  };

  const loadModels = oneAtATime(async () => {
    try {
      const data = await api("/api/models");
      state.modelsData = data;
      renderModels(data);
      fillModelSettings(data);
    } catch (err) {
      console.error("Failed to load models:", err);
      $("#models-list").innerHTML = `<div class="empty-state"><p class="empty-title">Could not load the models</p></div>`;
    }
  });

  function option(value, text, chosen) {
    return `<option value="${escapeHtml(value)}" ${value === chosen ? "selected" : ""}>${escapeHtml(text)}</option>`;
  }

  /** Offer the models on this computer, and only the languages that the chosen model knows. */
  function fillModelSettings(data) {
    const active = data.models.find((m) => m.active);
    $("#setting-model").innerHTML = data.models
      .filter((m) => m.installed || m.active)
      .map((m) => option(m.id, m.installed ? m.name : `${m.name} (not downloaded)`, data.active_model))
      .join("");

    const codes = active?.languages || [];
    const names = codes.map((code) => [code, data.languages[code] || code]).sort((a, b) => a[1].localeCompare(b[1]));
    const chosen = codes.includes(state.config?.language) ? state.config.language : "auto";
    $("#setting-language").innerHTML =
      option("auto", "Automatic", chosen) + names.map(([code, name]) => option(code, name, chosen)).join("");
  }

  function gigabytes(bytes) {
    return bytes < 1e9 ? `${Math.round(bytes / 1e6)} MB` : `${(bytes / 1e9).toFixed(1)} GB`;
  }

  function modelFacts(m, languageNames) {
    const facts = [m.installed ? `${gigabytes(m.size)} on your disk` : `${gigabytes(m.size)} download`];
    if (m.languages.length === 1) facts.push(`${languageNames[m.languages[0]]} only`);
    else if (m.languages.length > 1) facts.push(`${m.languages.length} languages`);
    if (m.word_errors) facts.push(`${m.word_errors.toFixed(1)} wrong words in 100`);
    if (m.wait) facts.push(`about ${m.wait < 10 ? m.wait.toFixed(1) : Math.round(m.wait)} s for 10 s of speech`);
    return facts.join(" · ");
  }

  function modelActions(m) {
    const button = (action, text, kind = "btn-secondary") =>
      `<button class="btn ${kind} btn-sm" type="button" data-model-action="${action}">${text}</button>`;
    if (m.download?.state === "downloading") return button("cancel", "Stop");
    if (!m.installed) {
      const partly = ["cancelled", "failed"].includes(m.download?.state);
      return button("download", partly ? "Continue" : "Download", m.active || m.recommended ? "btn-primary" : undefined);
    }
    if (m.active) return `<span class="badge badge-active">In use</span>`;
    return `${button("select", "Use", "btn-primary")}
      <button class="icon-btn icon-btn-danger" type="button" data-model-action="delete" title="Delete" aria-label="Delete ${escapeHtml(m.name)}">${ICON_TRASH}</button>`;
  }

  function modelRow(m, languageNames) {
    const badges = [
      `<span class="badge ${RATING_BADGES[m.rating] || "badge-muted"}" title="${escapeHtml(m.rating_reason)}">${escapeHtml(m.rating)}</span>`,
    ];
    if (m.recommended) badges.push(`<span class="badge badge-muted">Recommended</span>`);
    if (!m.checked) badges.push(`<span class="badge badge-danger">Not checked</span>`);

    const { state: progress, done = 0, total = 0, error } = m.download || {};
    let extra = "";
    if (progress === "downloading") {
      extra = `<progress class="model-progress" max="${total || 1}" value="${done}" aria-label="Download"></progress>
        <div class="model-desc">${gigabytes(done)} of ${gigabytes(total)}</div>`;
    } else if (progress === "failed") {
      extra = `<div class="model-problem">${escapeHtml(error)}</div>`;
    } else if (m.missing_part) {
      extra = `<div class="model-desc">Needs another part. Run: <code>${escapeHtml(m.missing_part)}</code></div>`;
    }
    return `
      <div class="model-row" data-model="${escapeHtml(m.id)}">
        <div class="model-info">
          <div class="model-title-line"><strong class="model-label">${escapeHtml(m.name)}</strong>${badges.join("")}</div>
          <div class="model-desc">${escapeHtml(m.about)}</div>
          <div class="model-repo">${escapeHtml(modelFacts(m, languageNames))}</div>
          <div class="model-repo">${escapeHtml(`${m.credit} License: ${m.license}.`)}</div>
          ${extra}
        </div>
        <div class="model-actions">${modelActions(m)}</div>
      </div>`;
  }

  function renderActiveModel(data) {
    const active = data.models.find((m) => m.active);
    const states = { loading: "Loading", missing: "Not downloaded", failed: "Does not work", resting: "Resting" };
    $("#models-active-name").textContent = active?.name || data.active_model;
    $("#models-active-device").textContent = state.app?.runs_on || states[state.app?.model_state] || "Not running";
  }

  function renderModels(data) {
    renderActiveModel(data);
    $("#models-unchecked").checked = data.unchecked_models;
    $("#hf-search-card").hidden = !data.unchecked_models;
    $("#models-list").innerHTML = data.models.map((m) => modelRow(m, data.languages)).join("");
  }

  const MODEL_REQUESTS = {
    download: (model) => api("/api/models/download", { method: "POST", body: JSON.stringify({ model }) }),
    cancel: (model) => api("/api/models/cancel", { method: "POST", body: JSON.stringify({ model }) }),
    select: (model) => api("/api/models/select", { method: "POST", body: JSON.stringify({ model }) }),
    delete: (model) => api(`/api/models?model=${encodeURIComponent(model)}`, { method: "DELETE" }),
  };

  async function changeModel(action, model) {
    if (action === "delete" && !(await askFirst("Delete this model?", "You can download it again later.", "Delete"))) return;
    try {
      await MODEL_REQUESTS[action](model);
      await loadConfig();
    } catch (err) {
      console.error(`Model ${action}:`, err);
      showToast(err.message);
    }
    await loadModels();
  }

  async function searchModels(query) {
    const out = $("#hf-search-results");
    out.hidden = false;
    out.innerHTML = `<div class="hf-empty">Searching…</div>`;
    try {
      const { items } = await api(`/api/models/search?q=${encodeURIComponent(query)}`);
      out.innerHTML = items
        .map((m) => `
          <div class="hf-result-row" data-model="${escapeHtml(m.id)}">
            <div>
              <strong class="model-label">${escapeHtml(m.id)}</strong>
              <span class="hf-meta">${m.downloads.toLocaleString()} downloads · ${m.likes.toLocaleString()} likes</span>
            </div>
            <button class="btn btn-secondary btn-sm" type="button" data-model-action="download">Download</button>
          </div>`)
        .join("") || `<div class="hf-empty">Nothing found.</div>`;
    } catch (err) {
      out.innerHTML = `<div class="hf-empty">${escapeHtml(err.message)}</div>`;
    }
  }

  // ---------- 3. Insights ----------
  function renderInsights() {
    const s = state.stats;
    $("#insights-total-words").textContent = Number(s.total_words || 0).toLocaleString();
    $("#insights-today-words").textContent = Number(s.today_words || 0).toLocaleString();
    $("#insights-meetings-count").textContent = Number(s.meetings_count || 0).toLocaleString();
    const streak = Number(s.streak_days || 0);
    $("#insights-streak-val").textContent = `${streak} ${streak === 1 ? "day" : "days"}`;

    const wpm = Math.max(0, Math.round(Number(s.avg_wpm || 0)));
    $("#insights-wpm-value").textContent = String(wpm);
    const maxWpm = 220;
    const arcLength = 245.04;
    const ratio = Math.min(1, wpm / maxWpm);
    $("#wpm-gauge-arc").setAttribute("stroke-dashoffset", (arcLength * (1 - ratio)).toFixed(2));

    const countsByDay = new Map();
    Object.entries(s.daily_words || {}).forEach(([day, words]) => countsByDay.set(day, Number(words) || 0));

    const today = new Date();
    today.setHours(0, 0, 0, 0);
    const totalDays = 84;
    const monthsRow = $("#heatmap-months");
    const heatmap = $("#insights-heatmap");
    let monthHtml = "";
    let gridHtml = "";
    let lastMonth = "";
    let lastLabelCol = -2;

    for (let w = 0; w < 12; w += 1) {
      const weekStart = new Date(today);
      weekStart.setDate(today.getDate() - (totalDays - 1 - w * 7));
      const mLabel = weekStart.toLocaleDateString(undefined, { month: "short" });
      const showLabel = mLabel !== lastMonth && (w - lastLabelCol >= 2);
      monthHtml += `<span>${showLabel ? mLabel : ""}</span>`;
      if (showLabel) lastLabelCol = w;
      lastMonth = mLabel;

      gridHtml += `<div class="hm-week">`;
      for (let d = 0; d < 7; d += 1) {
        const offset = totalDays - 1 - (w * 7 + d);
        const dt = new Date(today);
        dt.setDate(today.getDate() - offset);
        const key = localDateKey(dt);
        const count = countsByDay.get(key) || 0;
        const level = count === 0 ? 0 : count < 50 ? 1 : count < 200 ? 2 : count < 500 ? 3 : 4;
        gridHtml += `<div class="hm-sq level-${level}" title="${key}: ${count} words"></div>`;
      }
      gridHtml += `</div>`;
    }
    monthsRow.innerHTML = monthHtml;
    heatmap.innerHTML = gridHtml;
  }

  // ---------- 4. Dictionary ----------
  async function loadDictionary() {
    const raw = await api("/api/dictionary");
    state.dictionary = raw.replacements || (typeof raw === "object" && !Array.isArray(raw) ? raw : {});
    renderDictionary();
  }

  function renderDictionary() {
    const list = $("#dictionary-list");
    const q = state.dictSearch.trim().toLowerCase();
    const entries = Object.entries(state.dictionary).filter(([k, v]) => {
      if (!q) return true;
      return k.toLowerCase().includes(q) || String(v).toLowerCase().includes(q);
    });

    if (entries.length === 0) {
      list.innerHTML = `<div class="empty-state"><p class="empty-title">No dictionary entries</p><p class="empty-sub">Click Add new to add a spoken term replacement.</p></div>`;
      return;
    }

    list.innerHTML = entries
      .map(([wrong, right]) => `
        <div class="kv-row">
          <div class="kv-main">
            <span class="kv-key">${escapeHtml(wrong)}</span>
            <span class="kv-arrow">→</span>
            <span class="kv-val">${escapeHtml(right)}</span>
          </div>
          <div class="row-hover-actions">
            <button class="icon-btn icon-btn-danger" data-dict-del="${escapeHtml(wrong)}" type="button" title="Delete" aria-label="Delete">${ICON_TRASH}</button>
          </div>
        </div>`)
      .join("");

    list.querySelectorAll("[data-dict-del]").forEach((btn) => {
      btn.addEventListener("click", async () => {
        const key = btn.getAttribute("data-dict-del");
        if (!(await askFirst("Delete this word?", `${key} → ${state.dictionary[key]}`, "Delete"))) return;
        try {
          await api(`/api/dictionary?key=${encodeURIComponent(key)}`, { method: "DELETE" });
          await loadDictionary();
          showToast("Entry removed");
        } catch (err) {
          console.error("Delete dictionary error:", err);
          showToast(err.message);
        }
      });
    });
  }

  // ---------- 5. Snippets ----------
  async function loadSnippets() {
    const raw = await api("/api/snippets");
    state.snippets = raw.snippets || (typeof raw === "object" && !Array.isArray(raw) ? raw : {});
    renderSnippets();
  }

  function renderSnippets() {
    const list = $("#snippets-list");
    const q = state.snippetSearch.trim().toLowerCase();
    const entries = Object.entries(state.snippets).filter(([k, v]) => {
      if (!q) return true;
      return k.toLowerCase().includes(q) || String(v).toLowerCase().includes(q);
    });

    if (entries.length === 0) {
      list.innerHTML = `<div class="empty-state"><p class="empty-title">No voice snippets</p><p class="empty-sub">Click Add new to create a trigger phrase.</p></div>`;
      return;
    }

    list.innerHTML = entries
      .map(([trigger, expansion]) => `
        <div class="kv-row">
          <div class="kv-main">
            <span class="kv-key">${escapeHtml(trigger)}</span>
            <span class="kv-arrow">→</span>
            <span class="kv-val">${escapeHtml(expansion)}</span>
          </div>
          <div class="row-hover-actions">
            <button class="icon-btn icon-btn-danger" data-snip-del="${escapeHtml(trigger)}" type="button" title="Delete" aria-label="Delete">${ICON_TRASH}</button>
          </div>
        </div>`)
      .join("");

    list.querySelectorAll("[data-snip-del]").forEach((btn) => {
      btn.addEventListener("click", async () => {
        const trigger = btn.getAttribute("data-snip-del");
        if (!(await askFirst("Delete this snippet?", `"${trigger}" and its text cannot be brought back.`, "Delete"))) return;
        try {
          await api(`/api/snippets?trigger=${encodeURIComponent(trigger)}`, { method: "DELETE" });
          await loadSnippets();
          showToast("Snippet removed");
        } catch (err) {
          console.error("Delete snippet error:", err);
          showToast(err.message);
        }
      });
    });
  }

  // ---------- 6. Scratchpad ----------
  async function loadScratchpad() {
    await saveAllNotes(); // Otherwise the older text from the disk would replace what was just typed.
    state.scratchpad = (await api("/api/scratchpad")).items;
    if (state.scratchpad.length > 0 && !state.scratchpad.some((n) => n.id === state.selectedNoteId)) {
      state.selectedNoteId = state.scratchpad[0].id;
    }
    renderScratchpadList();
    renderScratchpadEditor();
  }

  function renderScratchpadList() {
    const list = $("#scratchpad-list");
    if (state.scratchpad.length === 0) {
      list.innerHTML = `<div class="empty-state"><p class="empty-sub">No notes yet</p></div>`;
      return;
    }

    list.innerHTML = state.scratchpad
      .map((n) => `
        <button class="meeting-row ${n.id === state.selectedNoteId ? "active" : ""}" data-note-id="${escapeHtml(n.id)}" type="button">
          <span class="meeting-row-title">${escapeHtml(n.title || "Untitled note")}</span>
          <span class="meeting-row-meta">${escapeHtml(formatRowTime(n.updated_at))}</span>
        </button>`)
      .join("");

    list.querySelectorAll("[data-note-id]").forEach((btn) => {
      btn.addEventListener("click", () => {
        state.selectedNoteId = btn.getAttribute("data-note-id");
        renderScratchpadList();
        renderScratchpadEditor();
      });
    });
  }

  function renderScratchpadEditor() {
    const note = state.scratchpad.find((n) => n.id === state.selectedNoteId);
    const empty = $("#scratchpad-empty");
    const inner = $("#scratchpad-editor-inner");
    if (!note) {
      empty.hidden = false;
      inner.hidden = true;
      return;
    }
    empty.hidden = true;
    inner.hidden = false;
    $("#scratchpad-title").value = note.title || "";
    $("#scratchpad-body").value = note.body || "";
    $("#scratchpad-save-status").textContent = state.unsavedNotes.has(note.id) ? "Saving..." : "Saved";
  }

  /** Save a note soon after the last letter. Each note has its own timer, so changing notes loses nothing. */
  function noteWasEdited() {
    const note = state.scratchpad.find((n) => n.id === state.selectedNoteId);
    if (!note) return;
    note.title = $("#scratchpad-title").value;
    note.body = $("#scratchpad-body").value;
    saveNoteLater(note, 450);
  }

  function saveNoteLater(note, wait) {
    showSaveStatus(note, "Saving...");
    clearTimeout(state.unsavedNotes.get(note.id)?.timer);
    state.unsavedNotes.set(note.id, { note, timer: setTimeout(() => saveNote(note), wait) });
  }

  async function saveNote(note, options = {}) {
    clearTimeout(state.unsavedNotes.get(note.id)?.timer);
    state.unsavedNotes.delete(note.id);
    try {
      const { item } = await api("/api/scratchpad", {
        method: "POST",
        body: JSON.stringify({ id: note.id, title: note.title, body: note.body }),
        ...options,
      });
      note.updated_at = item.updated_at; // Not the text, because the user may have typed on meanwhile.
      if (!state.unsavedNotes.has(note.id)) showSaveStatus(note, "Saved");
      renderScratchpadList();
    } catch (err) {
      console.error("Save scratchpad error:", err);
      if (!state.unsavedNotes.has(note.id)) saveNoteLater(note, 3000);
      showSaveStatus(note, "Not saved yet");
    }
  }

  function saveAllNotes(options) {
    return Promise.all([...state.unsavedNotes.values()].map(({ note }) => saveNote(note, options)));
  }

  function showSaveStatus(note, words) {
    if (note.id === state.selectedNoteId) $("#scratchpad-save-status").textContent = words;
  }

  // ---------- 7. Settings ----------
  async function loadAudioSources() {
    try {
      const data = await api("/api/audio-sources");
      state.audioSources = data.sources || [{ id: "", name: "System default" }];
      const sel = $("#setting-mic");
      if (sel) {
        sel.innerHTML = state.audioSources
          .map((s) => `<option value="${escapeHtml(s.id)}">${escapeHtml(s.name)}</option>`)
          .join("");
        if (state.config && state.config.input_source !== undefined) {
          sel.value = state.config.input_source || "";
        }
      }
    } catch (err) {
      console.error("Failed to load audio sources:", err);
    }
  }

  async function loadConfig() {
    const cfg = await api("/api/config");
    state.config = cfg;
    if (state.modelsData) fillModelSettings(state.modelsData);
    if ($("#setting-mic")) $("#setting-mic").value = cfg.input_source || "";
    if ($("#setting-device")) $("#setting-device").value = cfg.device || "auto";
    if ($("#setting-polish-mode")) $("#setting-polish-mode").value = cfg.polish_mode || "off";
    const llmUrl = $("#setting-llm-url");
    if (llmUrl && document.activeElement !== llmUrl) llmUrl.value = cfg.llm_url || "http://127.0.0.1:11434";
    const llmModel = $("#setting-llm-model");
    if (llmModel && cfg.llm_model) {
      if (![...llmModel.options].some((o) => o.value === cfg.llm_model)) {
        llmModel.add(new Option(cfg.llm_model, cfg.llm_model));
      }
      llmModel.value = cfg.llm_model;
    }
    if ($("#setting-insert-mode")) $("#setting-insert-mode").value = cfg.insert_mode || "auto";
    const name = $("#setting-user-name");
    if (document.activeElement !== name) name.value = cfg.user_name || ""; // The user may be typing.
    $("#setting-insert").checked = cfg.insert_text !== false;
    $("#setting-meeting-system-audio").checked = cfg.meeting_system_audio !== false;
    $("#setting-meeting-diarize").checked = Boolean(cfg.meeting_diarize);
    if ($("#setting-meeting-call-detect")) $("#setting-meeting-call-detect").checked = Boolean(cfg.meeting_call_detect);
    if ($("#setting-meeting-auto-stop")) $("#setting-meeting-auto-stop").checked = cfg.meeting_auto_stop !== false;
    if ($("#setting-mcp-enabled")) $("#setting-mcp-enabled").checked = Boolean(cfg.mcp_enabled);
    $("#setting-fillers").checked = Boolean(cfg.remove_fillers);
    $("#setting-punctuation").checked = Boolean(cfg.spoken_punctuation);
    const keep = String(cfg.keep_days ?? "");
    const known = [...$("#setting-keep-days").options].some((choice) => choice.value === keep);
    if (!known) $("#setting-keep-days").add(new Option(`${keep} days`, keep));
    $("#setting-keep-days").value = keep;
    if (cfg.theme) applyTheme(cfg.theme);
  }

  async function updateConfig(patch) {
    try {
      const res = await api("/api/config", {
        method: "POST",
        body: JSON.stringify(patch),
      });
      state.config = res?.config || res;
      showToast("Settings saved");
      return true;
    } catch (err) {
      console.error("Update config error:", err);
      showToast(err.message);
      return false;
    }
  }

  async function loadLlmStatus() {
    const badge = $("#llm-status-badge");
    const note = $("#llm-status-note");
    const sel = $("#setting-llm-model");
    if (!badge || !sel) return;
    try {
      const info = await api("/api/llm/status");
      const current = info.selected_model || state.config?.llm_model || "qwen3:0.6b";
      const list = Array.isArray(info.models) ? info.models : [];
      const options = [...new Set([current, ...list].filter(Boolean))];
      sel.innerHTML = "";
      options.forEach((name) => sel.add(new Option(name, name)));
      sel.value = current;
      if (info.available) {
        badge.textContent = "Connected";
        badge.classList.add("meta-chip-ok");
        const autoNote =
          info.resolved_model && info.resolved_model !== current
            ? ` Using installed ${info.resolved_model}.`
            : "";
        if (note) note.textContent = `Connected to ${info.url} (${list.length} local models).${autoNote}`;
      } else {
        badge.textContent = "Offline";
        badge.classList.remove("meta-chip-ok");
        if (note) note.textContent = info.error || "Offline — run 'ollama serve' to enable local AI features.";
      }
    } catch (err) {
      badge.textContent = "Offline";
      badge.classList.remove("meta-chip-ok");
      if (note) note.textContent = err.message || "Could not check local AI server.";
    }
  }

  async function generateAiInsights() {
    const btn = $("#btn-generate-insights");
    const body = $("#insights-ai-body");
    const meta = $("#insights-ai-meta");
    if (!btn || !body) return;
    btn.disabled = true;
    const oldLabel = btn.textContent;
    btn.textContent = "Analyzing…";
    try {
      const res = await api("/api/insights/generate", { method: "POST" });
      body.innerHTML = renderMarkdown(res.insights || "");
      body.hidden = false;
      if (meta) meta.textContent = `Based on ${res.count} recent dictations · ${res.model}`;
      showToast("AI insights ready");
    } catch (err) {
      showToast(err.message);
    } finally {
      btn.disabled = false;
      btn.textContent = oldLabel;
    }
  }

  function showDesktop(desktop) {
    $("#setting-login").checked = desktop.starts_at_login;
    $("#setting-hotkey-btn").hidden = !desktop.can_set_hotkey;
    $("#setting-hotkey-change-btn").hidden = !desktop.can_set_hotkey;
    if (!desktop.can_set_hotkey) $("#setting-hotkey-desc").textContent = desktop.by_hand;
  }

  function formatCapturedKey(e) {
    const ignored = new Set(["Meta", "Control", "Alt", "Shift", "Super", "Hyper", "CapsLock", "NumLock"]);
    if (ignored.has(e.key)) return "";
    const held = [];
    if (e.metaKey) held.push("Super");
    if (e.ctrlKey) held.push("Ctrl");
    if (e.altKey) held.push("Alt");
    if (e.shiftKey) held.push("Shift");
    let last = e.key === " " ? "Space" : e.key.length === 1 ? e.key.toUpperCase() : e.key;
    if (last === "ArrowUp") last = "Up";
    else if (last === "ArrowDown") last = "Down";
    else if (last === "ArrowLeft") last = "Left";
    else if (last === "ArrowRight") last = "Right";
    return held.length ? `${held.join("+")}+${last}` : last;
  }

  function startHotkeyCapture() {
    const btn = $("#setting-hotkey-change-btn");
    if (!btn || btn.dataset.capturing === "1") return;
    btn.dataset.capturing = "1";
    const original = btn.textContent;
    btn.textContent = "Press keys... (Esc)";
    const stop = () => {
      delete btn.dataset.capturing;
      btn.textContent = original;
      window.removeEventListener("keydown", onKey, true);
      window.removeEventListener("blur", stop, true);
    };
    const onKey = (e) => {
      e.preventDefault();
      e.stopPropagation();
      if (e.key === "Escape" && !e.metaKey && !e.ctrlKey && !e.altKey && !e.shiftKey) {
        stop();
        return;
      }
      const combo = formatCapturedKey(e);
      if (!combo) return;
      stop();
      changeDesktop({ hotkey_keys: combo });
    };
    window.addEventListener("keydown", onKey, true);
    window.addEventListener("blur", stop, true);
  }

  async function loadDesktop() {
    showDesktop(await api("/api/desktop"));
  }

  async function changeDesktop(wanted) {
    try {
      showDesktop(await api("/api/desktop", { method: "POST", body: JSON.stringify(wanted) }));
      showToast("Settings saved");
    } catch (err) {
      showToast(err.message, 8000);
      await loadDesktop();
    }
  }

  /** Change how long dictations are kept. A shorter time deletes old ones, so ask first. */
  async function changeKeepDays(value) {
    const days = value === "" ? null : Number(value);
    const before = state.config.keep_days ?? Infinity;
    if ((days ?? Infinity) < before) {
      const older = days === 0 ? "All dictations are deleted now." : `Dictations older than ${days} days are deleted now.`;
      if (!(await askFirst("Keep fewer dictations?", `${older} They cannot be brought back.`, "Delete them"))) {
        await loadConfig();
        return;
      }
    }
    await updateConfig({ keep_days: days });
  }

  // ---------- Init ----------
  function init() {
    applyTheme(localStorage.getItem("superflow-theme") || "light");

    $$(".nav-item").forEach((btn) => {
      btn.addEventListener("click", () => switchPage(btn.dataset.page));
    });

    $("#theme-toggle-btn").addEventListener("click", () => {
      const current = document.documentElement.getAttribute("data-theme");
      setTheme(current === "dark" ? "light" : "dark");
    });

    // Dismissible editorial banners
    $$("[data-dismiss]").forEach((btn) => {
      const id = btn.getAttribute("data-dismiss");
      const banner = document.getElementById(id);
      if (banner && localStorage.getItem(`dismiss-${id}`) === "1") {
        banner.hidden = true;
      }
      btn.addEventListener("click", () => {
        if (banner) banner.hidden = true;
        localStorage.setItem(`dismiss-${id}`, "1");
      });
    });

    // Home segmented toggle + inline search
    $$(".seg-btn").forEach((btn) => {
      btn.addEventListener("click", () => {
        $$(".seg-btn").forEach((b) => b.classList.remove("active"));
        btn.classList.add("active");
        state.homeRange = btn.dataset.range;
        renderHistory();
      });
    });

    $("#home-search-toggle").addEventListener("click", () => {
      const inp = $("#home-search-input");
      inp.hidden = !inp.hidden;
      if (!inp.hidden) {
        inp.focus();
      } else {
        inp.value = "";
        state.homeSearch = "";
        renderHistory();
      }
    });

    $("#home-search-input").addEventListener("input", (e) => {
      state.homeSearch = e.target.value;
      renderHistory();
    });

    // Actions
    const toggleDictate = () => triggerAction(state.app?.state === "recording" ? "stop" : "dictate");
    $("#home-alert").addEventListener("click", (e) => {
      const button = e.target.closest("[data-alert]");
      if (button) answerAlert(button.dataset.alert);
    });
    const toggleMeeting = () => triggerAction("meeting");

    $("#sidebar-status-btn").addEventListener("click", toggleDictate);
    $("#home-dictate-btn").addEventListener("click", toggleDictate);
    $("#home-meeting-btn").addEventListener("click", toggleMeeting);
    $("#meetings-record-btn").addEventListener("click", toggleMeeting);
    $("#insights-meeting-btn").addEventListener("click", toggleMeeting);

    // Meetings search
    $("#meetings-search").addEventListener("input", (e) => {
      state.meetingsSearch = e.target.value;
      renderMeetingsList();
    });

    // Dictionary collapsible composer & search
    $("#dict-add-toggle").addEventListener("click", () => {
      const form = $("#dictionary-form");
      form.hidden = !form.hidden;
      if (!form.hidden) $("#dict-wrong").focus();
    });
    $("#dict-cancel-btn").addEventListener("click", () => {
      $("#dictionary-form").hidden = true;
    });
    $("#dict-search").addEventListener("input", (e) => {
      state.dictSearch = e.target.value;
      renderDictionary();
    });
    $("#dictionary-form").addEventListener("submit", async (e) => {
      e.preventDefault();
      const wrong = $("#dict-wrong").value.trim();
      const right = $("#dict-right").value.trim();
      if (!wrong || !right) return;
      try {
        await api("/api/dictionary", {
          method: "POST",
          body: JSON.stringify({ wrong, right }),
        });
        $("#dict-wrong").value = "";
        $("#dict-right").value = "";
        $("#dictionary-form").hidden = true;
        await loadDictionary();
        showToast("Added to dictionary");
      } catch (err) {
        console.error("Add dictionary error:", err);
        showToast(err.message);
      }
    });

    // Snippets collapsible composer & search
    $("#snippet-add-toggle").addEventListener("click", () => {
      const form = $("#snippets-form");
      form.hidden = !form.hidden;
      if (!form.hidden) $("#snippet-trigger").focus();
    });
    $("#snippet-cancel-btn").addEventListener("click", () => {
      $("#snippets-form").hidden = true;
    });
    $("#snippet-search").addEventListener("input", (e) => {
      state.snippetSearch = e.target.value;
      renderSnippets();
    });
    $("#snippets-form").addEventListener("submit", async (e) => {
      e.preventDefault();
      const trigger = $("#snippet-trigger").value.trim();
      const expansion = $("#snippet-expansion").value.trim();
      if (!trigger || !expansion) return;
      try {
        await api("/api/snippets", {
          method: "POST",
          body: JSON.stringify({ trigger, expansion }),
        });
        $("#snippet-trigger").value = "";
        $("#snippet-expansion").value = "";
        $("#snippets-form").hidden = true;
        await loadSnippets();
        showToast("Snippet added");
      } catch (err) {
        console.error("Add snippet error:", err);
        showToast(err.message);
      }
    });

    // Scratchpad
    $("#scratchpad-new-btn").addEventListener("click", async () => {
      try {
        const res = await api("/api/scratchpad", {
          method: "POST",
          body: JSON.stringify({ title: "Untitled note", body: "" }),
        });
        const created = res?.item || res;
        if (created && created.id) state.selectedNoteId = created.id;
        await loadScratchpad();
        $("#scratchpad-title").focus();
      } catch (err) {
        console.error("New note error:", err);
        showToast(err.message);
      }
    });
    $("#scratchpad-title").addEventListener("input", noteWasEdited);
    $("#scratchpad-body").addEventListener("input", noteWasEdited);
    window.addEventListener("pagehide", () => saveAllNotes({ keepalive: true })); // The window is closing.
    $("#scratchpad-copy-btn").addEventListener("click", () => {
      copyText($("#scratchpad-body").value, "Note copied");
    });
    $("#scratchpad-delete-btn").addEventListener("click", async () => {
      if (!state.selectedNoteId) return;
      if (!(await askFirst("Delete this note?", "It cannot be brought back.", "Delete"))) return;
      clearTimeout(state.unsavedNotes.get(state.selectedNoteId)?.timer);
      state.unsavedNotes.delete(state.selectedNoteId);
      try {
        await api(`/api/scratchpad/${encodeURIComponent(state.selectedNoteId)}`, { method: "DELETE" });
        state.selectedNoteId = null;
        await loadScratchpad();
        showToast("Note deleted");
      } catch (err) {
        console.error("Delete note error:", err);
        showToast(err.message);
      }
    });

    // Models page
    $("#models-refresh-btn").addEventListener("click", loadModels);
    $("#page-models").addEventListener("click", (e) => {
      const button = e.target.closest("[data-model-action]");
      if (button) changeModel(button.dataset.modelAction, button.closest("[data-model]").dataset.model);
    });
    $("#models-unchecked").addEventListener("change", async (e) => {
      await updateConfig({ unchecked_models: e.target.checked });
      await loadModels();
    });
    $("#hf-search-form").addEventListener("submit", (e) => {
      e.preventDefault();
      searchModels($("#hf-search-input").value);
    });
    $("#settings-browse-models-btn")?.addEventListener("click", () => switchPage("models"));

    // Settings
    $("#setting-model").addEventListener("change", (e) => changeModel("select", e.target.value));
    $("#setting-mic")?.addEventListener("change", (e) => updateConfig({ input_source: e.target.value }));
    $("#setting-meeting-system-audio")?.addEventListener("change", (e) =>
      updateConfig({ meeting_system_audio: e.target.checked })
    );
    $("#setting-meeting-diarize")?.addEventListener("change", (e) =>
      updateConfig({ meeting_diarize: e.target.checked })
    );
    $("#setting-meeting-call-detect")?.addEventListener("change", (e) =>
      updateConfig({ meeting_call_detect: e.target.checked })
    );
    $("#setting-meeting-auto-stop")?.addEventListener("change", (e) =>
      updateConfig({ meeting_auto_stop: e.target.checked })
    );
    $("#setting-mcp-enabled")?.addEventListener("change", (e) =>
      updateConfig({ mcp_enabled: e.target.checked })
    );
    $("#setting-language")?.addEventListener("change", (e) => updateConfig({ language: e.target.value }));
    $("#setting-device")?.addEventListener("change", (e) => updateConfig({ device: e.target.value }));
    $("#setting-polish-mode")?.addEventListener("change", (e) => updateConfig({ polish_mode: e.target.value }));
    $("#setting-llm-model")?.addEventListener("change", (e) => updateConfig({ llm_model: e.target.value }));
    $("#setting-llm-url")?.addEventListener("change", async (e) => {
      const ok = await updateConfig({ llm_url: e.target.value.trim() });
      if (!ok) {
        e.target.value = state.config?.llm_url || "http://127.0.0.1:11434";
        return;
      }
      await loadLlmStatus();
    });
    $("#btn-generate-insights")?.addEventListener("click", generateAiInsights);
    $("#setting-insert-mode")?.addEventListener("change", (e) => updateConfig({ insert_mode: e.target.value }));
    $("#setting-user-name")?.addEventListener("change", (e) => updateConfig({ user_name: e.target.value.trim() }));
    $("#setting-insert").addEventListener("change", (e) => updateConfig({ insert_text: e.target.checked }));
    $("#setting-fillers").addEventListener("change", (e) => updateConfig({ remove_fillers: e.target.checked }));
    $("#setting-punctuation").addEventListener("change", (e) => updateConfig({ spoken_punctuation: e.target.checked }));
    $("#setting-theme").addEventListener("change", (e) => setTheme(e.target.value));
    $("#setting-login").addEventListener("change", (e) => changeDesktop({ starts_at_login: e.target.checked }));
    $("#setting-hotkey-change-btn").addEventListener("click", startHotkeyCapture);
    $("#setting-hotkey-btn").addEventListener("click", () => changeDesktop({ hotkey: !state.app?.hotkey }));
    $("#setting-keep-days").addEventListener("change", (e) => changeKeepDays(e.target.value));
    document.addEventListener("visibilitychange", () => {
      if (document.visibilityState === "hidden") {
        api("/api/action", { method: "POST", body: JSON.stringify({ action: "reveal_pill" }) }).catch(() => {});
      }
    });

    switchPage($(`#page-${location.hash.slice(1)}`) ? location.hash.slice(1) : "home");
    listen();
  }

  document.addEventListener("DOMContentLoaded", init);
})();
