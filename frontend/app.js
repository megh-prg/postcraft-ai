// PostCraft AI frontend. Talks to the FastAPI backend; no API keys live here.
const API = (window.POSTCRAFT_API_BASE || "").replace(/\/$/, "");
const $ = (sel, root = document) => root.querySelector(sel);
const $$ = (sel, root = document) => [...root.querySelectorAll(sel)];

const PLATFORM_ORDER = ["x", "instagram", "linkedin", "facebook"];
const DEFAULT_PLATFORMS = ["x", "instagram", "linkedin"];
const ICONS = {
  x: { bg: "#000", fg: "#fff", svg: '<svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2.6" stroke-linecap="round"><path d="M5 5l14 14M19 5L5 19"/></svg>' },
  instagram: { bg: "linear-gradient(135deg,#feda75,#fa7e1e 30%,#d62976 60%,#962fbf 85%,#4f5bd5)", fg: "#fff", svg: '<svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2.2"><rect x="4" y="4" width="16" height="16" rx="5"/><circle cx="12" cy="12" r="3.6"/><circle cx="17" cy="7" r="1" fill="currentColor" stroke="none"/></svg>' },
  linkedin: { bg: "#0a66c2", fg: "#fff", svg: '<svg viewBox="0 0 24 24"><text x="12" y="17" text-anchor="middle" font-family="Arial,sans-serif" font-weight="700" font-size="14" fill="currentColor">in</text></svg>' },
  facebook: { bg: "#1877f2", fg: "#fff", svg: '<svg viewBox="0 0 24 24"><text x="13" y="19" text-anchor="middle" font-family="Arial,sans-serif" font-weight="700" font-size="19" fill="currentColor">f</text></svg>' },
};
const LOADING_STEPS = ["Crafting your posts...", "Adapting content for each platform...", "Finalizing your content..."];
const HASHTAG_RE = /(?<![\p{L}\p{N}_#&])#([\p{L}\p{N}_]*\p{L}[\p{L}\p{N}_]*)/gu;

const form = $("#brief");
const cardsEl = $("#cards");
const genBtn = $("#generate");

let cfg = null;
let current = null;            // { generation_id, brief, platforms }
const cards = new Map();       // platform -> card state
let historyTab = "generations";

// ---------------------------------------------------------------- api
async function api(path, { method = "GET", body, timeoutMs = 150000 } = {}) {
  const ctrl = new AbortController();
  const timer = setTimeout(() => ctrl.abort(), timeoutMs);
  let res;
  try {
    res = await fetch(API + path, {
      method,
      headers: body ? { "Content-Type": "application/json" } : undefined,
      body: body ? JSON.stringify(body) : undefined,
      signal: ctrl.signal,
    });
  } catch (err) {
    throw new Error(err.name === "AbortError"
      ? "The request took too long and was cancelled. Please try again."
      : "Can't reach the PostCraft server. Is the backend running?");
  } finally {
    clearTimeout(timer);
  }
  if (res.status === 204) return null;
  let data = null;
  try { data = await res.json(); } catch { /* non-JSON */ }
  if (!res.ok) {
    const err = new Error(data?.error || `Request failed (${res.status}).`);
    err.status = res.status;
    err.fields = data?.fields;
    throw err;
  }
  return data;
}

// ---------------------------------------------------------------- boot
init();

async function init() {
  try {
    cfg = await api("/api/config", { timeoutMs: 10000 });
  } catch (err) {
    setBadge("Server offline", "off");
    showBanner(`${err.message} Start it with <code>uvicorn app.main:app</code> from the <code>backend</code> folder.`);
    genBtn.disabled = true;
    return;
  }

  $("#mode-badge").addEventListener("click", () => checkStatus(true));
  checkStatus(false);

  fillSelect($("#tone"), cfg.tones, "Friendly");
  fillSelect($("#goal"), cfg.goals, "Engagement");

  const wrap = $("#platforms");
  for (const id of PLATFORM_ORDER) {
    const p = cfg.platforms[id];
    const lab = document.createElement("label");
    lab.className = "chip";
    lab.innerHTML = `<input type="checkbox" name="platforms" value="${id}"><span class="platform-icon" style="width:18px;height:18px;border-radius:5px"></span><span></span>`;
    paintIcon($(".platform-icon", lab), id);
    lab.lastElementChild.textContent = p.name;
    const box = $("input", lab);
    box.checked = DEFAULT_PLATFORMS.includes(id);
    box.addEventListener("change", () => {
      syncChips();
      // Only point out an empty selection after the user has tried to generate.
      if (submitted) validateField("platforms");
    });
    wrap.append(lab);
  }
  syncChips();
}


function setBadge(text, cls, title, detail = "") {
  const b = $("#mode-badge");
  b.textContent = text;
  if (detail) b.append(Object.assign(document.createElement("span"), { className: "badge-detail", textContent: `· ${detail}` }));
  b.className = `badge ${cls}`;
  b.title = title || "Click to re-check the AI connection";
}

function showBanner(html, kind = "") {
  const b = $("#config-banner");
  b.innerHTML = html;
  b.className = `banner ${kind}`;
  b.hidden = false;
}

function hideBanner() {
  $("#config-banner").hidden = true;
}

const HTML_ESCAPES = { "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;" };
function escapeHtml(text) {
  return String(text).replace(/[&<>"']/g, (c) => HTML_ESCAPES[c]);
}

/** Ask the backend to actually contact the AI provider; "connected" is only shown after that succeeds. */
let aiState = "checking";
async function checkStatus(refresh) {
  setBadge("Checking connection…", "checking", "Verifying the AI connection");
  let st;
  try {
    st = await api(`/api/status${refresh ? "?refresh=1" : ""}`, { timeoutMs: 25000 });
  } catch (err) {
    aiState = "offline";
    setBadge("Server offline", "bad");
    showBanner(`${escapeHtml(err.message)} Start it with <code>uvicorn app.main:app</code> from the <code>backend</code> folder.`, "bad");
    updateGenerateAvailability();
    return;
  }
  applyStatus(st);
}

function applyStatus(st) {
  aiState = st.state;
  const name = st.provider_name;
  const labels = {
    connected: [`${name} connected`, "live"],
    not_configured: ["AI not configured", "off"],
    auth_error: [`${name} key rejected`, "bad"],
    model_error: [`${name} model unavailable`, "bad"],
    unavailable: [`Can't reach ${name}`, "off"],
    quota: [`${name} quota reached`, "off"],
    error: [`${name} connection problem`, "off"],
  };
  const [text, cls] = labels[st.state] || labels.error;
  const title = st.state === "connected"
    ? `Verified at ${new Date(st.checked_at).toLocaleTimeString()}. Click to re-check.`
    : st.message;
  setBadge(text, cls, title, st.state === "connected" ? st.model : "");
  if (st.state === "connected") {
    hideBanner();
  } else if (st.state === "not_configured") {
    showBanner(`AI generation isn't configured yet. Add your <code>${escapeHtml(st.api_key_env)}</code> to <code>backend/.env</code> and restart the server. Your history is still available.`);
  } else {
    const kind = st.state === "auth_error" || st.state === "model_error" ? "bad" : "";
    showBanner(`${escapeHtml(st.message)} <button type="button" class="link-btn" id="recheck">Check again</button>`, kind);
    $("#recheck")?.addEventListener("click", () => checkStatus(true));
  }
  updateGenerateAvailability();
}

/** Generation can't work without a key or with a rejected key; say so instead of letting it fail. */
function updateGenerateAvailability() {
  const blocked = ["not_configured", "auth_error", "offline"].includes(aiState);
  genBtn.dataset.blocked = blocked ? "1" : "";
  if (genBtn.getAttribute("aria-busy") !== "true") genBtn.disabled = blocked;
  genBtn.title = blocked ? "Fix the AI connection shown above to generate posts." : "";
}

function fillSelect(sel, values, def) {
  sel.innerHTML = "";
  for (const v of values) sel.add(new Option(v, v, v === def, v === def));
}

function paintIcon(el, id) {
  el.innerHTML = ICONS[id].svg;
  el.style.background = ICONS[id].bg;
  el.style.color = ICONS[id].fg;
}

function syncChips() {
  const boxes = $$('input[name="platforms"]');
  boxes.forEach((b) => {
    b.parentElement.classList.toggle("on", b.checked);
    b.parentElement.title = b.checked ? "Selected. Click to remove." : "Not selected. Click to add.";
  });
  const n = boxes.filter((b) => b.checked).length;
  $("#platform-count").textContent = `(${n} of ${boxes.length} selected)`;
  $("#select-all").disabled = n === boxes.length;
  $("#deselect-all").disabled = n === 0;
  renderEmptyPreview();
}

function setAllPlatforms(checked) {
  $$('input[name="platforms"]').forEach((b) => { b.checked = checked; });
  syncChips();
  if (checked) clearFieldError("platforms");
  else if (submitted) showFieldError("platforms", MESSAGES.platforms);
}

$("#select-all").addEventListener("click", () => setAllPlatforms(true));
$("#deselect-all").addEventListener("click", () => setAllPlatforms(false));

/** Empty state lists the posts you'll get, so the results column isn't just blank space. */
function renderEmptyPreview() {
  const ul = $("#empty-preview");
  if (!ul || !cfg) return;
  const chosen = PLATFORM_ORDER.filter((id) => $(`input[name="platforms"][value="${id}"]`)?.checked);
  if (!chosen.length) {
    const li = Object.assign(document.createElement("li"), { className: "ep-none", textContent: "Select at least one platform to get started." });
    ul.replaceChildren(li);
    return;
  }
  ul.replaceChildren(...chosen.map((id) => {
    const li = document.createElement("li");
    li.innerHTML = '<span class="platform-icon"></span><span><div class="ep-name"></div><div class="ep-limit"></div></span>';
    paintIcon($(".platform-icon", li), id);
    $(".ep-name", li).textContent = cfg.platforms[id].name;
    $(".ep-limit", li).textContent = `Up to ${cfg.platforms[id].limit.toLocaleString()} characters`;
    return li;
  }));
}

// ---------------------------------------------------------------- form
function readBrief() {
  const fd = new FormData(form);
  return {
    topic: (fd.get("topic") || "").trim(),
    brand: (fd.get("brand") || "").trim(),
    audience: (fd.get("audience") || "").trim(),
    tone: fd.get("tone"),
    goal: fd.get("goal"),
    keywords: (fd.get("keywords") || "").trim(),
    link: (fd.get("link") || "").trim(),
    platforms: PLATFORM_ORDER.filter((p) => fd.getAll("platforms").includes(p)),
    emojis: fd.get("emojis") === "on",
    hashtags: fd.get("hashtags") === "on",
    cta: fd.get("cta") === "on",
    variations: Number(fd.get("variations") || 1),
  };
}

function writeBrief(b) {
  for (const k of ["topic", "brand", "audience", "tone", "goal", "keywords", "link"]) form.elements[k].value = b[k] ?? "";
  ["topic", "link", "platforms"].forEach(clearFieldError);
  updateTopicCount();
  for (const k of ["emojis", "hashtags", "cta"]) form.elements[k].checked = b[k] !== false;
  $$('input[name="variations"]').forEach((r) => { r.checked = Number(r.value) === (b.variations || 1); });
  $$('input[name="platforms"]').forEach((box) => { box.checked = b.platforms.includes(box.value); });
  syncChips();
}

const MESSAGES = {
  topic: "Describe what the post is about (at least 3 characters).",
  platforms: "Select at least one platform.",
  link: "Enter a full URL starting with http:// or https://",
};

function validate(b) {
  const errors = {};
  if (b.topic.length < 3) errors.topic = MESSAGES.topic;
  if (b.platforms.length === 0) errors.platforms = MESSAGES.platforms;
  if (b.link) {
    try {
      const u = new URL(b.link);
      if (!["http:", "https:"].includes(u.protocol)) throw new Error();
    } catch {
      errors.link = MESSAGES.link;
    }
  }
  return errors;
}

const FIELD_INPUT = { topic: "#f-topic", link: "#f-link", platforms: null };
let submitted = false;          // becomes true on the first Generate click
const touched = new Set();      // fields the user has typed in and then left

function showFieldError(field, msg) {
  const p = $(`#err-${field}`);
  if (!p) return;
  p.textContent = msg;
  p.hidden = false;
  if (FIELD_INPUT[field]) $(FIELD_INPUT[field]).setAttribute("aria-invalid", "true");
}
function clearFieldError(field) {
  const p = $(`#err-${field}`);
  if (p) p.hidden = true;
  if (FIELD_INPUT[field]) $(FIELD_INPUT[field]).removeAttribute("aria-invalid");
}
function validateField(field) {
  const msg = validate(readBrief())[field];
  if (msg) showFieldError(field, msg); else clearFieldError(field);
  return !msg;
}

for (const f of ["topic", "link"]) {
  const el = $(FIELD_INPUT[f]);
  el.addEventListener("input", () => {
    // Once a field has been checked, update its error live so it clears as soon as the input is fixed.
    if (submitted || touched.has(f)) validateField(f);
  });
  el.addEventListener("blur", () => {
    if (el.value.trim() === "" && !submitted) return; // leaving an empty, untouched field isn't an error yet
    touched.add(f);
    validateField(f);
  });
}

const topicEl = $("#f-topic");
function updateTopicCount() {
  const n = topicEl.value.length;
  const hint = $("#topic-count");
  hint.textContent = `${n.toLocaleString()} / 3,000`;
  hint.style.color = n > 2800 ? "var(--warn)" : "";
}
topicEl.addEventListener("input", updateTopicCount);

form.addEventListener("submit", (e) => { e.preventDefault(); generateAll(); });
form.addEventListener("keydown", (e) => {
  if (e.key === "Enter" && (e.ctrlKey || e.metaKey)) { e.preventDefault(); generateAll(); }
});

let loadingTimer;
function setLoading(on) {
  $("#loading").hidden = !on;
  clearInterval(loadingTimer);
  if (on) {
    let i = 0;
    $("#loading-text").textContent = LOADING_STEPS[0];
    // Advances through in-progress messages and stays on the last one until the response arrives.
    loadingTimer = setInterval(() => {
      i = Math.min(i + 1, LOADING_STEPS.length - 1);
      $("#loading-text").textContent = LOADING_STEPS[i];
    }, 2500);
  }
  genBtn.setAttribute("aria-busy", String(on));
  genBtn.disabled = on || genBtn.dataset.blocked === "1";
  $(".btn-label", genBtn).textContent = on ? "Generating posts…" : "Generate posts";
}

async function generateAll() {
  if (genBtn.disabled) return;
  submitted = true;
  const b = readBrief();
  hideFormError();
  ["topic", "link", "platforms"].forEach(clearFieldError);
  const errors = validate(b);
  if (Object.keys(errors).length) {
    for (const [f, m] of Object.entries(errors)) showFieldError(f, m);
    const first = Object.keys(errors)[0];
    (FIELD_INPUT[first] ? $(FIELD_INPUT[first]) : $('input[name="platforms"]'))?.focus();
    return;
  }

  // Keep the current posts so a failed attempt doesn't wipe them.
  const previous = { nodes: [...cardsEl.children], cards: new Map(cards), current, emptyHidden: $("#empty").hidden };
  $("#empty").hidden = true;
  cardsEl.replaceChildren();
  cards.clear();
  b.platforms.forEach(addSkeleton);
  setLoading(true);
  // On single-column (mobile) layouts the results sit below the form.
  if (window.matchMedia("(max-width: 900px)").matches) {
    $(".results").scrollIntoView({ block: "start" });
  }
  try {
    const gen = await api("/api/generate", { method: "POST", body: b });
    renderGeneration(gen);
    const failed = gen.errors.length;
    toast(failed ? `Generated ${gen.posts.length} of ${b.platforms.length} posts` : "Posts generated", failed ? "error" : "ok");
    if (aiState !== "connected") checkStatus(false); // a successful call proves the connection
  } catch (err) {
    cardsEl.replaceChildren(...previous.nodes);
    cards.clear();
    previous.cards.forEach((v, k) => cards.set(k, v));
    current = previous.current;
    $("#empty").hidden = previous.nodes.length > 0 ? previous.emptyHidden : false;
    if (err.fields) err.fields.forEach((f) => showFieldError(f.field, f.message));
    showFormError(err.message);
    toast(err.message, "error");
    if ([401, 403, 502, 503, 504].includes(err.status)) checkStatus(true);
  } finally {
    setLoading(false);
  }
}

function showFormError(message) {
  const fe = $("#form-error");
  $(".alert-body", fe).textContent = message;
  fe.hidden = false;
}
function hideFormError() {
  $("#form-error").hidden = true;
}

// ---------------------------------------------------------------- cards
function addSkeleton(platform) {
  const el = $("#card-tpl").content.firstElementChild.cloneNode(true);
  el.classList.add("skeleton", "busy");
  paintIcon($(".platform-icon", el), platform);
  $(".platform-name", el).textContent = cfg.platforms[platform].name;
  $(".status", el).textContent = "Writing";
  $(".status", el).classList.add("busy");
  $(".post", el).readOnly = true;
  $(".post", el).setAttribute("aria-label", `${cfg.platforms[platform].name} post (loading)`);
  $(".image-block", el).hidden = true;
  $(".count-row", el).hidden = true;
  el.dataset.platform = platform;
  cardsEl.append(el);
}

function renderGeneration(gen) {
  current = { generation_id: gen.generation_id, brief: gen.brief, platforms: gen.brief.platforms };
  cardsEl.innerHTML = "";
  cards.clear();
  $("#empty").hidden = true;
  const posts = Object.fromEntries(gen.posts.map((p) => [p.platform_id, p]));
  const errors = Object.fromEntries((gen.errors || []).map((e) => [e.platform_id, e.error]));
  for (const platform of gen.brief.platforms) {
    if (posts[platform]) createCard(platform, posts[platform]);
    else createErrorCard(platform, errors[platform] || "This post wasn't generated.");
  }
}

function createErrorCard(platform, message, replace) {
  const el = $("#error-card-tpl").content.firstElementChild.cloneNode(true);
  paintIcon($(".platform-icon", el), platform);
  $(".platform-name", el).textContent = cfg.platforms[platform].name;
  $(".card-error", el).textContent = message;
  el.dataset.platform = platform;
  $(".act-retry", el).addEventListener("click", async (e) => {
    const btn = e.currentTarget;
    btn.disabled = true;
    btn.textContent = "Generating…";
    try {
      const post = await api(`/api/generations/${current.generation_id}/platforms/${platform}/regenerate`, { method: "POST", body: {} });
      createCard(platform, post, el);
      toast(`${cfg.platforms[platform].name} post generated`);
    } catch (err) {
      $(".card-error", el).textContent = err.message;
      btn.disabled = false;
      btn.textContent = "Try again";
    }
  });
  if (replace) replace.replaceWith(el); else cardsEl.append(el);
}

function createCard(platform, post, replace) {
  const el = $("#card-tpl").content.firstElementChild.cloneNode(true);
  const name = cfg.platforms[platform].name;
  paintIcon($(".platform-icon", el), platform);
  $(".platform-name", el).textContent = name;
  $(".post", el).setAttribute("aria-label", `${name} post text`);
  el.dataset.platform = platform;
  const state = { platform, el, post: null, variant: 0, drafts: [], busy: false };
  cards.set(platform, state);
  setPost(state, post);

  $(".post", el).addEventListener("input", (e) => {
    state.drafts[state.variant] = e.target.value;
    renderMeta(state);
  });
  $(".act-copy", el).addEventListener("click", () => copyText($(".post", el).value));
  $(".act-regen", el).addEventListener("click", () => regenerate(state, ""));
  $(".act-apply", el).addEventListener("click", () => applyEdit(state));
  $(".act-save", el).addEventListener("click", () => savePost(state));
  $(".act-image", el).addEventListener("click", () => generateImage(state));
  $(".act-copy-prompt", el).addEventListener("click", () => {
    const prompt = state.post.variants[state.variant].image_prompt;
    if (prompt) copyText(prompt, "Image prompt copied. Paste it into a free image tool.");
    else toast("This post has no image concept to copy.", "error");
  });
  $$("[data-refine]", el).forEach((b) => b.addEventListener("click", () => regenerate(state, b.dataset.refine)));
  $(".refine-custom", el).addEventListener("submit", (e) => {
    e.preventDefault();
    const input = $("input", e.currentTarget);
    const text = input.value.trim();
    if (!text) { input.focus(); return; }
    regenerate(state, text).then((ok) => { if (ok) input.value = ""; });
  });

  if (!cfg.image_configured) {
    // Free mode: no paid image API. Don't show a button that can't work; offer the free route instead.
    $(".act-image", el).hidden = true;
    $(".free-hint", el).hidden = false;
    $(".act-copy-prompt", el).classList.replace("ghost", "primary-sm");
  }

  if (replace) replace.replaceWith(el); else cardsEl.append(el);
  return state;
}

function setPost(state, post) {
  state.post = post;
  state.variant = post.selected_variant;
  state.drafts = post.variants.map((v) => v.content);
  renderCard(state);
}

function renderCard(state) {
  const { el, post } = state;
  const tabs = $(".variant-tabs", el);
  tabs.innerHTML = "";
  tabs.hidden = post.variants.length < 2;
  post.variants.forEach((_, i) => {
    const b = document.createElement("button");
    b.type = "button";
    b.setAttribute("role", "tab");
    b.setAttribute("aria-selected", String(i === state.variant));
    b.textContent = `Version ${i + 1}${i === post.selected_variant ? " ✓" : ""}`;
    b.title = i === post.selected_variant ? "Applied version" : "Switch to this version";
    b.addEventListener("click", () => { state.variant = i; renderCard(state); });
    tabs.append(b);
  });

  $(".post", el).value = state.drafts[state.variant];
  const v = post.variants[state.variant];
  $(".image-idea span", el).textContent = v.image_idea || "No image idea returned.";
  const cta = $(".cta-line", el);
  cta.hidden = !v.cta;
  $("span", cta).textContent = v.cta;

  const frame = $(".image-frame", el);
  const dl = $(".act-download", el);
  if (post.image_url) {
    $("img", frame).src = API + post.image_url;
    $("img", frame).alt = `AI-generated image for the ${cfg.platforms[state.platform].name} post: ${v.image_idea}`;
    frame.hidden = false;
    dl.href = `${API}${post.image_url}?download=1`;
    dl.setAttribute("download", `postcraft-${state.platform}.png`);
    dl.hidden = false;
  } else {
    frame.hidden = true;
    dl.hidden = true;
  }
  $(".act-image", el).textContent = post.image_url ? "Regenerate image" : "Generate image";
  renderMeta(state);
}

/** Things that change while typing: counter, limit warning, hashtags, dirty state. */
function renderMeta(state) {
  const { el, post } = state;
  const text = state.drafts[state.variant];
  const n = [...text].length;
  const limit = post.char_limit;
  const count = $(".count", el);
  count.textContent = `${n.toLocaleString()} / ${limit.toLocaleString()} characters`;
  const over = n > limit;
  const near = !over && n > limit * 0.9;
  count.classList.toggle("over", over);
  count.classList.toggle("near", near);
  const meter = $(".meter", el);
  meter.classList.toggle("over", over);
  meter.classList.toggle("near", near);
  $(".meter-fill", el).style.width = `${Math.min(100, (n / limit) * 100)}%`;
  $(".limit-warning", el).textContent = over
    ? `${(n - limit).toLocaleString()} over ${cfg.platforms[state.platform].name}'s limit`
    : "";
  $(".post", el).setAttribute("aria-invalid", String(over));

  const tags = [...new Set([...text.matchAll(HASHTAG_RE)].map((m) => m[0]))];
  const tagBox = $(".hashtags", el);
  tagBox.hidden = tags.length === 0;
  tagBox.replaceChildren(...tags.map((t) => Object.assign(document.createElement("span"), { className: "tag", textContent: t })));

  const dirty = text !== post.variants[state.variant].content;
  const unselected = state.variant !== post.selected_variant;
  $(".act-apply", el).disabled = state.busy || !(dirty || unselected) || !text.trim();
  const status = $(".status", el);
  if (!state.busy) {
    status.textContent = dirty ? "Unsaved edits" : unselected ? "Not applied" : "Applied";
    status.className = `status${dirty || unselected ? " dirty" : ""}`;
  }
}

function setBusy(state, busy, label = "Working") {
  state.busy = busy;
  state.el.classList.toggle("busy", busy);
  $(".post", state.el).readOnly = busy;
  const status = $(".status", state.el);
  if (busy) {
    status.textContent = label;
    status.className = "status busy";
  }
  renderMeta(state);
}

function isDirty(state) {
  return state.drafts.some((d, i) => d !== state.post.variants[i].content);
}

async function regenerate(state, instruction) {
  if (state.busy) return false;
  if (!instruction && isDirty(state) && !confirm("Regenerating replaces this post and discards your unapplied edits. Continue?")) {
    return false;
  }
  setBusy(state, true, instruction ? "Rewriting" : "Regenerating");
  try {
    const post = await api(`/api/generations/${current.generation_id}/platforms/${state.platform}/regenerate`, {
      method: "POST",
      body: { instruction, base_content: state.drafts[state.variant] },
    });
    state.busy = false;
    state.el.classList.remove("busy");
    $(".post", state.el).readOnly = false;
    setPost(state, post);
    toast(`${cfg.platforms[state.platform].name} post ${instruction ? "rewritten" : "regenerated"}`);
    return true;
  } catch (err) {
    setBusy(state, false);
    toast(err.message, "error");
    return false;
  }
}

async function applyEdit(state) {
  const content = state.drafts[state.variant];
  if (!content.trim()) { toast("The post can't be empty.", "error"); return; }
  setBusy(state, true, "Applying");
  try {
    const post = await api(`/api/posts/${state.post.id}`, {
      method: "PATCH",
      body: { variant_index: state.variant, content },
    });
    const otherDrafts = state.drafts;
    state.busy = false;
    state.el.classList.remove("busy");
    $(".post", state.el).readOnly = false;
    setPost(state, post);
    // Keep unapplied edits in the other versions.
    state.drafts = state.drafts.map((d, i) => (i === state.variant ? d : otherDrafts[i]));
    renderCard(state);
    toast("Edits applied");
  } catch (err) {
    setBusy(state, false);
    toast(err.message, "error");
  }
}

async function savePost(state) {
  const content = state.drafts[state.variant];
  if (!content.trim()) { toast("The post can't be empty.", "error"); return; }
  setBusy(state, true, "Saving");
  try {
    await api("/api/saved", { method: "POST", body: { post_id: state.post.id, variant_index: state.variant, content } });
    toast("Saved to history");
    if (!$("#history").hidden && historyTab === "saved") loadHistory();
  } catch (err) {
    toast(err.message, "error");
  } finally {
    setBusy(state, false);
  }
}

async function generateImage(state) {
  const frame = $(".image-frame", state.el);
  const errEl = $(".image-error", state.el);
  const btn = $(".act-image", state.el);
  errEl.hidden = true;
  btn.disabled = true;
  btn.textContent = "Generating image…";
  if (!frame.hidden) frame.classList.add("busy");
  try {
    const res = await api(`/api/posts/${state.post.id}/image`, {
      method: "POST",
      body: { variant_index: state.variant },
      timeoutMs: 240000,
    });
    state.post = res.post;
    renderCard(state);
    toast("Image generated");
  } catch (err) {
    errEl.textContent = err.message;
    errEl.hidden = false;
    btn.textContent = state.post.image_url ? "Regenerate image" : "Generate image";
  } finally {
    btn.disabled = false;
    frame.classList.remove("busy");
  }
}

async function copyText(text, doneMessage = "Copied to clipboard") {
  if (!text.trim()) { toast("Nothing to copy", "error"); return; }
  try {
    await navigator.clipboard.writeText(text);
    toast(doneMessage);
  } catch {
    // Fallback for non-secure contexts
    const ta = Object.assign(document.createElement("textarea"), { value: text });
    ta.style.position = "fixed";
    ta.style.opacity = "0";
    document.body.append(ta);
    ta.select();
    const ok = document.execCommand("copy");
    ta.remove();
    toast(ok ? doneMessage : "Couldn't access the clipboard", ok ? "ok" : "error");
  }
}

// ---------------------------------------------------------------- history
function openHistory(open) {
  $("#history").hidden = !open;
  $("#scrim").hidden = !open;
  $("#history-toggle").setAttribute("aria-expanded", String(open));
  if (open) { loadHistory(); $("#history-close").focus(); }
}

$("#history-toggle").addEventListener("click", () => openHistory($("#history").hidden));
$("#history-close").addEventListener("click", () => openHistory(false));
$("#scrim").addEventListener("click", () => openHistory(false));
document.addEventListener("keydown", (e) => { if (e.key === "Escape" && !$("#history").hidden) openHistory(false); });
$$(".tab").forEach((t) => t.addEventListener("click", () => {
  historyTab = t.dataset.tab;
  $$(".tab").forEach((x) => { x.classList.toggle("on", x === t); x.setAttribute("aria-selected", String(x === t)); });
  loadHistory();
}));

function emptyItem(text) {
  return Object.assign(document.createElement("li"), { className: "h-empty", textContent: text });
}

function button(label, onClick, cls = "ghost small") {
  const b = Object.assign(document.createElement("button"), { type: "button", className: cls, textContent: label });
  b.addEventListener("click", onClick);
  return b;
}

async function loadHistory() {
  const ul = $("#history-list");
  ul.replaceChildren(emptyItem("Loading…"));
  try {
    if (historyTab === "generations") {
      const items = await api("/api/history");
      if (!items.length) return ul.replaceChildren(emptyItem("No generations yet. Every generation is saved here automatically."));
      ul.replaceChildren(...items.map(generationItem));
    } else {
      const items = await api("/api/saved");
      if (!items.length) return ul.replaceChildren(emptyItem("No saved posts yet. Use Save on a post card to keep it here."));
      ul.replaceChildren(...items.map(savedItem));
    }
  } catch (err) {
    ul.replaceChildren(emptyItem(err.message));
  }
}

function fmtDate(iso) {
  return new Date(iso.endsWith("Z") || iso.includes("+") ? iso : iso + "Z").toLocaleString();
}

function generationItem(h) {
  const li = document.createElement("li");
  const names = h.platforms.map((p) => cfg.platforms[p]?.name ?? p).join(", ");
  li.append(
    Object.assign(document.createElement("div"), { className: "h-topic", textContent: h.topic }),
    Object.assign(document.createElement("div"), { className: "h-meta", textContent: `${fmtDate(h.created_at)} · ${names}` }),
  );
  const actions = Object.assign(document.createElement("div"), { className: "h-actions" });
  actions.append(
    button("Open", async () => {
      try {
        const gen = await api(`/api/history/${h.id}`);
        writeBrief(gen.brief);
        renderGeneration(gen);
        openHistory(false);
        toast("Generation opened");
      } catch (err) { toast(err.message, "error"); }
    }),
    button("Delete", async () => {
      if (!confirm("Delete this generation and its posts? This can't be undone.")) return;
      try {
        await api(`/api/history/${h.id}`, { method: "DELETE" });
        if (current?.generation_id === h.id) {
          current = null;
          cards.clear();
          cardsEl.innerHTML = "";
          $("#empty").hidden = false;
        }
        toast("Generation deleted");
        loadHistory();
      } catch (err) { toast(err.message, "error"); }
    }),
  );
  li.append(actions);
  return li;
}

function savedItem(s) {
  const li = document.createElement("li");
  li.append(
    Object.assign(document.createElement("div"), { className: "h-meta", textContent: `${s.platform} · ${fmtDate(s.created_at)} · ${s.character_count} chars` }),
    Object.assign(document.createElement("div"), { className: "h-content", textContent: s.content }),
  );
  const actions = Object.assign(document.createElement("div"), { className: "h-actions" });
  if (s.generation_id) {
    actions.append(button("Open", async () => {
      try {
        const gen = await api(`/api/history/${s.generation_id}`);
        writeBrief(gen.brief);
        renderGeneration(gen);
        openHistory(false);
        toast("Generation opened");
      } catch (err) {
        toast(err.status === 404 ? "The original generation was deleted. You can still copy this post." : err.message, "error");
      }
    }));
  }
  actions.append(
    button("Copy", () => copyText(s.content)),
    button("Delete", async () => {
      if (!confirm("Delete this saved post? This can't be undone.")) return;
      try {
        await api(`/api/saved/${s.id}`, { method: "DELETE" });
        toast("Saved post deleted");
        loadHistory();
      } catch (err) { toast(err.message, "error"); }
    }),
  );
  if (s.image_url) {
    const a = Object.assign(document.createElement("a"), { className: "ghost small", textContent: "Image", href: `${API}${s.image_url}?download=1` });
    a.setAttribute("download", `postcraft-${s.platform_id}.png`);
    actions.append(a);
  }
  li.append(actions);
  return li;
}

// ---------------------------------------------------------------- toast
let toastTimer;
function toast(msg, kind = "ok") {
  const t = $("#toast");
  t.textContent = msg;
  t.className = `toast${kind === "error" ? " error" : ""}`;
  t.hidden = false;
  clearTimeout(toastTimer);
  toastTimer = setTimeout(() => { t.hidden = true; }, kind === "error" ? 4500 : 2600);
}
