// Інтерфейс працює лише через API-контракт (docs/api.md). Стани екрана — docs/ui-states.md.
// Недовірений текст (журнал, прочитане з фото, попередження) вставляється лише через textContent.
"use strict";

const $ = (id) => document.getElementById(id);
const MISSING = {
  readings: "відліків (немає жодного або на якійсь станції відлік не прочитано)",
  start_height: "відмітки початкового репера — введіть її в параметрах",
  end_height: "відмітки кінцевого репера — введіть її в параметрах",
  distances: "довжин станцій (для IV класу допуск рахується лише за довжиною)",
  end_point: "кінцевої точки ходу",
};
const VERDICT = {
  ok: "Хід у допуску",
  exceeds_tolerance: "Нев'язка перевищує допуск",
  insufficient_data: "Даних не вистачає",
};
const ERROR_NEXT = {
  validation: "Виправте позначені поля — введене збережено.",
  rate_limit: "Зачекайте й повторіть.",
  budget: "Денний ліміт вичерпано — повторіть після відновлення або розберіть хід вручну.",
  unavailable: "Повторіть за хвилину.",
  timeout: "Повторіть; якщо не допомагає — скоротіть журнал.",
  invalid_output: "Повторіть або перепишіть журнал чіткіше (одна станція — один рядок).",
  ocr_failed: "Наберіть текст журналу вручну на вкладці «Текст» або зробіть чіткіше фото.",
  not_found: "Хід не знайдено — почніть новий.",
  conflict: "Оновіть сторінку, щоб побачити актуальний стан.",
  forbidden: "Введіть код доступу.",
  auth: "Застосунок не може звернутися до моделі — повідомте адміністратора.",
  cancelled: "Обробку скасовано.",
  internal: "Повідомте ідентифікатор запиту розробнику.",
};

const state = { config: null, run: null, mode: "text", busy: false, idem: null, es: null, edited: false,
  lastPayload: null, retryTimer: null };

class ApiError extends Error {
  constructor(info, status, retryAfter) { super(info.message); this.info = info; this.status = status; this.retryAfter = retryAfter; }
}

async function api(method, path, body) {
  let resp;
  const headers = { "Content-Type": "application/json" };
  if (method === "POST" && path === "/api/runs") headers["Idempotency-Key"] = state.idem;
  try {
    resp = await fetch(path, { method, headers, body: body === undefined ? undefined : JSON.stringify(body),
      credentials: "same-origin" });
  } catch (e) {
    throw new ApiError({ kind: "network", message: "Немає з'єднання із сервером.", retryable: true, request_id: null }, 0);
  }
  const rid = resp.headers.get("X-Request-ID");
  let data = null;
  try { data = await resp.json(); } catch (e) { data = null; }
  if (!resp.ok) {
    const info = (data && data.error) || { kind: "internal", message: "Невідома помилка сервера.", retryable: false };
    info.request_id = info.request_id || rid;
    throw new ApiError(info, resp.status, Number(resp.headers.get("Retry-After")) || null);
  }
  return data;
}

function show(section, visible) { $(section).hidden = !visible; }

function setMode(mode) {
  state.mode = mode;
  $("tab-text").setAttribute("aria-selected", String(mode === "text"));
  $("tab-image").setAttribute("aria-selected", String(mode === "image"));
  $("pane-text").hidden = mode !== "text";
  $("pane-image").hidden = mode !== "image";
}

function fieldError(field, message) {
  const map = { image_base64: "image", "params.start_height_m": "start_height", "params.end_height_m": "end_height" };
  const id = map[field] || field;
  const el = $(id + "-error");
  const input = $(id);
  if (el) el.textContent = message || "";
  if (input) input.setAttribute("aria-invalid", message ? "true" : "false");
  return !!el;
}

function clearErrors() {
  ["text", "image", "start_height", "end_height"].forEach((f) => fieldError(f, ""));
  show("error", false);
  if (state.retryTimer) { clearInterval(state.retryTimer); state.retryTimer = null; }
}

function parseHeight(raw, field) {
  const v = raw.trim().replace(",", ".");
  if (!v) return null;
  const n = Number(v);
  if (!Number.isFinite(n) || n < -500 || n > 9000) { fieldError(field, "Відмітка — число в метрах від −500 до 9000."); return undefined; }
  return n;
}

function readFile(file) {
  return new Promise((resolve, reject) => {
    const r = new FileReader();
    r.onload = () => resolve(String(r.result).split(",", 2)[1]);
    r.onerror = () => reject(new Error("Файл не вдалося прочитати."));
    r.readAsDataURL(file);
  });
}

async function buildPayload() {
  const lim = state.config.limits;
  let ok = true;
  const payload = { params: { level_class: $("level_class").value } };
  const sh = parseHeight($("start_height").value, "start_height");
  const eh = parseHeight($("end_height").value, "end_height");
  if (sh === undefined || eh === undefined) ok = false;
  if (sh !== null && sh !== undefined) payload.params.start_height_m = sh;
  if (eh !== null && eh !== undefined) payload.params.end_height_m = eh;
  if (state.mode === "text") {
    const text = $("text").value.trim();
    if (!text) { fieldError("text", "Вставте текст журналу."); ok = false; }
    else if (text.length > lim.max_text_chars) { fieldError("text", `Текст довший за ${lim.max_text_chars} символів.`); ok = false; }
    payload.text = text;
  } else {
    const file = $("image").files[0];
    if (!file) { fieldError("image", "Оберіть фото сторінки."); ok = false; }
    else if (!lim.image_types.includes(file.type)) { fieldError("image", "Підтримуються лише JPEG і PNG."); ok = false; }
    else if (file.size > lim.max_image_mb * 1024 * 1024) { fieldError("image", `Файл більший за ${lim.max_image_mb} МБ.`); ok = false; }
    else if (file.size === 0) { fieldError("image", "Файл порожній."); ok = false; }
    if (ok) { payload.image_base64 = await readFile(file); payload.image_type = file.type; }
  }
  return ok ? payload : null;
}

async function submit(ev) {
  ev.preventDefault();
  if (state.busy) return;                      // захист від подвійного надсилання
  clearErrors();
  const payload = await buildPayload();
  if (!payload) return;
  state.busy = true;
  $("submit").disabled = true;
  if (!state.idem) state.idem = crypto.randomUUID ? crypto.randomUUID() : String(Date.now()) + Math.random();
  state.lastPayload = payload;
  try {
    const run = await api("POST", "/api/runs", payload);
    state.idem = null;                          // наступне надсилання — новий хід
    openRun(run);
  } catch (e) {
    handleError(e, () => submit(new Event("submit")));
  } finally {
    state.busy = false;
    $("submit").disabled = false;
  }
}

function handleError(e, retry) {
  const info = e.info || { kind: "internal", message: String(e), retryable: false };
  if (info.kind === "forbidden") { show("login", true); $("token").focus(); }
  if (info.kind === "validation" && info.fields) {
    let placed = false;
    info.fields.forEach((f) => { placed = fieldError(f.field, f.message) || placed; });
    if (placed) return;
  }
  showError(info, e.retryAfter, retry);
}

function showError(info, retryAfter, retry) {
  show("error", true);
  $("error-h").textContent = info.kind === "network" ? "Немає з'єднання" : "Не вдалося";
  $("error-message").textContent = info.message;
  $("error-next").textContent = info.kind === "network" ? "Перевірте інтернет і повторіть — введене збережено."
    : (ERROR_NEXT[info.kind] || "Спробуйте пізніше.");
  $("error-rid").textContent = info.request_id || "—";
  const btn = $("retry");
  btn.hidden = !(info.retryable && retry);
  if (!btn.hidden) {
    let left = Math.ceil(retryAfter || info.retry_after || 0);
    const label = () => { btn.disabled = left > 0; btn.textContent = left > 0 ? `Повторити (через ${left} с)` : "Повторити"; };
    label();
    if (left > 0) state.retryTimer = setInterval(() => { left -= 1; label(); if (left <= 0) clearInterval(state.retryTimer); }, 1000);
    btn.onclick = () => { show("error", false); retry(); };
  }
}

function setStages(run) {
  const order = ["ocr", "parse", "compute"];
  const cur = order.indexOf(run.stage);
  document.querySelectorAll("#stages li").forEach((li) => {
    const i = order.indexOf(li.dataset.stage);
    if (li.dataset.stage === "ocr" && run.input_kind !== "image") li.dataset.state = "skipped";
    else li.dataset.state = i < cur ? "done" : i === cur ? "active" : "";
  });
}

function openRun(run) {
  state.run = run;
  state.edited = false;
  history.replaceState(null, "", `?run=${encodeURIComponent(run.id)}`);
  if (run.status === "queued" || run.status === "running") {
    show("result", false);
    show("progress", true);
    $("progress-detail").textContent = "У черзі…";
    setStages(run);
    subscribe(run.id);
  } else {
    show("progress", false);
    renderFinal(run);
  }
}

function subscribe(id) {
  if (state.es) state.es.close();
  const es = new EventSource(`/api/runs/${encodeURIComponent(id)}/events`);
  state.es = es;
  es.addEventListener("stage", (m) => { const d = JSON.parse(m.data); setStages({ ...state.run, stage: d.stage }); $("progress-detail").textContent = ""; });
  es.addEventListener("status", (m) => { const d = JSON.parse(m.data); if (d.detail) $("progress-detail").textContent = d.detail; });
  const finish = async () => { es.close(); state.es = null; await refresh(id); loadHistory(); };
  ["done", "failed", "cancelled"].forEach((ev) => es.addEventListener(ev, finish));
  es.onerror = () => { es.close(); state.es = null; setTimeout(() => refresh(id), 1500); };  // обрив SSE — перечитуємо стан
}

async function refresh(id) {
  try { openRun(await api("GET", `/api/runs/${encodeURIComponent(id)}`)); }
  catch (e) { handleError(e, () => refresh(id)); }
}

function renderFinal(run) {
  if (run.status === "failed" || run.status === "cancelled") {
    show("result", false);
    const info = run.error || { kind: "cancelled", message: "Обробку скасовано.", retryable: false };
    showError(info, info.retry_after, () => rerun());
    return;
  }
  show("error", false);
  show("result", true);
  const r = run.result;
  const v = $("verdict");
  v.className = "verdict " + r.status;
  v.textContent = VERDICT[r.status] + (run.confirmed_at ? " · прийнято" : "");
  const miss = $("missing"); miss.replaceChildren();
  r.missing.forEach((m) => { const li = document.createElement("li"); li.textContent = "Бракує " + (MISSING[m] || m); miss.append(li); });
  const warn = $("warnings"); warn.replaceChildren();
  r.warnings.forEach((w) => { const li = document.createElement("li"); li.textContent = w; warn.append(li); });
  const sum = $("summary"); sum.replaceChildren();
  const rows = [
    ["Початок", `${r.start.name || "?"} ${r.start.height_m ?? "— відмітка невідома"}`],
    ["Кінець", r.closed_loop ? "замкнений хід" : `${r.end.name || "?"} ${r.end.height_m ?? "— відмітка невідома"}`],
    ["Σh", r.sum_h_mm === null ? "—" : `${r.sum_h_mm} мм`],
    ["Σh теоретична", r.theoretical_mm === null ? "—" : `${r.theoretical_mm} мм`],
    ["Нев'язка", r.misclosure_mm === null ? "—" : `${r.misclosure_mm > 0 ? "+" : ""}${r.misclosure_mm} мм`],
    ["Допуск", r.tolerance_mm === null ? "—" : `±${r.tolerance_mm} мм (${r.tolerance_rule}${r.length_km ? `, L = ${r.length_km} км` : `, n = ${r.stations.length}`})`],
  ];
  rows.forEach(([k, val]) => { const dt = document.createElement("dt"); dt.textContent = k; const dd = document.createElement("dd"); dd.textContent = val; sum.append(dt, dd); });
  const tbody = document.querySelector("#stations tbody"); tbody.replaceChildren();
  const locked = !!run.confirmed_at;
  r.stations.forEach((st, i) => {
    const tr = document.createElement("tr");
    if (r.unclear_stations.includes(st.n)) tr.className = "unclear";
    tr.dataset.n = st.n;
    const cell = (txt) => { const td = document.createElement("td"); td.textContent = txt ?? "—"; return td; };
    const edit = (key, val, label) => {
      const td = document.createElement("td");
      if (locked) { td.textContent = val ?? "—"; return td; }
      const inp = document.createElement("input");
      inp.value = val ?? ""; inp.dataset.key = key; inp.inputMode = "decimal";
      inp.setAttribute("aria-label", `${label}, станція ${st.n}`);
      inp.addEventListener("input", () => { state.edited = true; $("save-edit").disabled = false; });
      td.append(inp); return td;
    };
    tr.append(cell(st.n), cell(st.back_point), cell(st.fore_point), edit("back_mm", st.back_mm, "задній відлік"),
      edit("fore_mm", st.fore_mm, "передній відлік"), edit("distance_m", st.distance_m, "довжина"),
      cell(st.h_mm), cell(st.correction_mm), cell(st.h_corrected_mm), cell(r.points[i] ? r.points[i].height_m.toFixed(3) : null));
    tbody.append(tr);
  });
  $("source").textContent = run.ocr_text || run.input_text || "";
  const p = run.provenance || {};
  const origin = p.provider === "rules" ? "розбір правилами без моделі (запасний варіант)"
    : p.provider === "mock" ? "підставний провайдер (демо без моделі)"
    : p.provider === "recorded" ? "записані відповіді моделі" : `модель ${p.model}`;
  $("provenance").textContent = [`Походження: ${origin}`, p.fallback && p.provider !== "rules" ? "запасна модель" : null,
    p.cached ? "з кешу" : null, p.ocr ? `фото прочитано: ${p.ocr_model}` : null, p.edited ? `виправлено вручну (версія ${run.version})` : null,
    `шаблон ${p.prompt_version}`, `вартість ${(p.cost_usd || 0).toFixed(5)} $`].filter(Boolean).join(" · ");
  $("save-edit").disabled = true;
  $("save-edit").hidden = locked;
  $("confirm").hidden = locked;
  $("confirm").disabled = r.status !== "ok";
  $("confirm").title = r.status !== "ok" ? "Прийняти можна лише хід у допуску з повними даними" : "";
  const exp = $("export");
  exp.hidden = !locked;
  exp.href = `/api/runs/${encodeURIComponent(run.id)}/export.csv`;
  $("result-h").focus?.();
}

function collectEdits() {
  const stations = [];
  let bad = null;
  document.querySelectorAll("#stations tbody tr").forEach((tr) => {
    const n = Number(tr.dataset.n);
    const base = state.run.result.stations.find((s) => s.n === n);
    const row = { n, back_point: base.back_point, fore_point: base.fore_point };
    tr.querySelectorAll("input").forEach((inp) => {
      const raw = inp.value.trim().replace(",", ".");
      inp.setAttribute("aria-invalid", "false");
      if (!raw) { row[inp.dataset.key] = null; return; }
      const v = Number(raw);
      const [lo, hi] = state.config.limits.reading_mm;
      const isReading = inp.dataset.key !== "distance_m";
      if (!Number.isFinite(v) || (isReading && (!Number.isInteger(v) || v < lo || v > hi)) || (!isReading && (v <= 0 || v > 300))) {
        inp.setAttribute("aria-invalid", "true");
        bad = bad || `Станція ${n}: ${isReading ? `відлік — ціле число від ${lo} до ${hi} мм` : "довжина — від 0 до 300 м"}.`;
      }
      row[inp.dataset.key] = v;
    });
    stations.push(row);
  });
  return bad ? { error: bad } : { stations };
}

async function saveEdit() {
  $("edit-error").textContent = "";
  const { stations, error } = collectEdits();
  if (error) { $("edit-error").textContent = error; return; }
  $("save-edit").disabled = true;
  try { openRun(await api("PUT", `/api/runs/${encodeURIComponent(state.run.id)}/stations`, { stations })); loadHistory(); }
  catch (e) {
    $("save-edit").disabled = false;
    if (e.info && e.info.kind === "validation") $("edit-error").textContent = (e.info.fields || []).map((f) => `${f.field}: ${f.message}`).join("; ") || e.info.message;
    else handleError(e, saveEdit);
  }
}

async function confirmRun() {
  if (state.edited) { $("edit-error").textContent = "Спершу перерахуйте хід із правками."; return; }
  $("confirm").disabled = true;
  try { openRun(await api("POST", `/api/runs/${encodeURIComponent(state.run.id)}/confirm`, { version: state.run.version })); loadHistory(); }
  catch (e) { $("confirm").disabled = false; handleError(e, confirmRun); }
}

async function rerun() {
  if (!state.run) return;
  try { openRun(await api("POST", `/api/runs/${encodeURIComponent(state.run.id)}/rerun`)); loadHistory(); }
  catch (e) { handleError(e, rerun); }
}

async function cancelRun() {
  if (!state.run) return;
  try { const run = await api("POST", `/api/runs/${encodeURIComponent(state.run.id)}/cancel`); if (state.es) state.es.close(); openRun(run); }
  catch (e) { handleError(e, null); }
}

async function loadHistory() {
  try {
    const runs = await api("GET", "/api/runs");
    const ul = $("history-list"); ul.replaceChildren();
    if (!runs.length) { const li = document.createElement("li"); li.textContent = "Ще немає жодного ходу."; ul.append(li); return; }
    runs.slice(0, 15).forEach((r) => {
      const li = document.createElement("li");
      const st = r.result ? VERDICT[r.result.status] : { queued: "у черзі", running: "обробляється", failed: "помилка", cancelled: "скасовано" }[r.status] || r.status;
      li.textContent = `${r.created_at.replace("T", " ").slice(0, 16)} — ${st}`;
      if (r.confirmed_at) { const b = document.createElement("span"); b.className = "badge"; b.textContent = "прийнято"; li.append(b); }
      const btn = document.createElement("button"); btn.className = "link"; btn.textContent = "відкрити";
      btn.onclick = () => openRun(r); li.append(btn); ul.append(li);
    });
  } catch (e) { if (e.info && e.info.kind === "forbidden") show("login", true); }
}

async function login(ev) {
  ev.preventDefault();
  try { await api("POST", "/api/login", { token: $("token").value }); show("login", false); $("token-error").textContent = ""; loadHistory(); }
  catch (e) { $("token-error").textContent = e.info.message; }
}

function newJournal() {
  state.run = null; history.replaceState(null, "", location.pathname);
  show("result", false); show("progress", false); show("error", false);
  $("text").focus();
}

async function init() {
  try { state.config = await api("GET", "/api/config"); }
  catch (e) { showError(e.info, null, init); return; }
  const lim = state.config.limits;
  $("mode").textContent = `Режим: ${state.config.mode} · модель: ${state.config.model} · версія ${state.config.version}`;
  $("limits").textContent = `Обмеження: текст до ${lim.max_text_chars} символів, фото JPEG/PNG до ${lim.max_image_mb} МБ, до ${lim.max_stations} станцій.`
    + (lim.ocr_enabled ? "" : " Читання фото зараз вимкнено.");
  $("tab-image").disabled = !lim.ocr_enabled;
  $("text").maxLength = lim.max_text_chars;
  const count = () => { $("text-count").textContent = `${$("text").value.length} / ${lim.max_text_chars}`; };
  $("text").addEventListener("input", () => { count(); state.idem = null; });
  count();
  $("tab-text").onclick = () => setMode("text");
  $("tab-image").onclick = () => setMode("image");
  $("use-example").onclick = () => { $("text").value = $("example").textContent; count(); setMode("text"); };
  $("run-form").addEventListener("submit", submit);
  $("login-form").addEventListener("submit", login);
  $("cancel").onclick = cancelRun;
  $("save-edit").onclick = saveEdit;
  $("confirm").onclick = confirmRun;
  $("rerun").onclick = rerun;
  $("new").onclick = newJournal;
  $("image").addEventListener("change", () => { fieldError("image", ""); state.idem = null; });
  const id = new URLSearchParams(location.search).get("run");
  if (id) refresh(id);                          // повернення до тієї самої задачі після перезавантаження
  loadHistory();
}

init();
