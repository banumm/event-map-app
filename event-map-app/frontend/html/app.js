/*
 * Event Map — веб-интерфейс.
 *
 * Обращается только к своему серверу: nginx проксирует
 *   /api/users/*       → users-service (Django)
 *   /api/events/*      → events-service (Flask)
 *   /api/attendance/*  → attendance-service (Flask)
 * Каждый запрос попадает в «Журнал API» внизу страницы: метод, путь,
 * статус, X-Cache и тело ответа — это удобно для демонстрации.
 */
"use strict";

const CATS = {
  concert: { label: "Концерт", color: "var(--c-concert)", hex: "#e4572e" },
  lecture: { label: "Лекция", color: "var(--c-lecture)", hex: "#2d6cdf" },
  exhibition: { label: "Выставка", color: "var(--c-exhibition)", hex: "#8e44ad" },
  meetup: { label: "Встреча", color: "var(--c-meetup)", hex: "#2e8b57" },
  workshop: { label: "Мастер-класс", color: "var(--c-workshop)", hex: "#d4910a" },
};
const STATUS_LABEL = { going: "Пойду", interested: "Интересно", cancelled: "Не пойду" };
const PAGE_SIZE = 10;
const ALMATY = [43.238, 76.945];

const state = {
  token: null,
  user: null,
  page: 1,
  total: 0,
  events: [],
  markers: new Map(),
  editing: null, // id редактируемого события или null
  picking: false,
  pickMarker: null,
};

const $ = (sel) => document.querySelector(sel);
const esc = (s) => String(s ?? "").replace(/[&<>"']/g, (c) => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;" }[c]));

/* ===================== API ===================== */

class ApiError extends Error {
  constructor(status, payload) {
    const err = (payload && payload.error) || {};
    super(err.message || `HTTP ${status}`);
    this.status = status;
    this.code = err.code || "Error";
    this.details = err.details || [];
  }
}

async function api(service, method, path, body, { auth = true, quiet = false } = {}) {
  const headers = { Accept: "application/json" };
  if (body !== undefined) headers["Content-Type"] = "application/json";
  if (auth && state.token) headers.Authorization = `Bearer ${state.token}`;
  const url = `/api/${service}${path}`;
  const started = performance.now();
  let res, data = null;
  try {
    res = await fetch(url, { method, headers, body: body === undefined ? undefined : JSON.stringify(body) });
  } catch (e) {
    logRequest({ method, url, status: 0, ms: 0, data: { error: String(e) } });
    throw new ApiError(0, { error: { code: "NetworkError", message: "Сервер недоступен" } });
  }
  const text = await res.text();
  if (text) { try { data = JSON.parse(text); } catch { data = text; } }
  logRequest({
    method, url, status: res.status, ms: Math.round(performance.now() - started),
    cache: res.headers.get("X-Cache"), rid: res.headers.get("X-Request-ID"),
    sent: body, data,
  });
  if (!res.ok) {
    const error = new ApiError(res.status, data);
    if (res.status === 401 && state.token && ["InvalidToken", "TokenExpired"].includes(error.code)) {
      setSession(null, null);
      toast("Сессия истекла", "Войдите снова", true);
    } else if (!quiet) {
      showApiError(error);
    }
    throw error;
  }
  return data;
}

function showApiError(e) {
  const details = e.details.map((d) => (d.field ? `${d.field}: ${d.message}` : d.message)).join("; ");
  toast(e.message, `${e.status} ${e.code}${details ? " — " + details : ""}`, true);
}

/* ===================== Журнал API ===================== */

const apiLog = [];
function logRequest(entry) {
  apiLog.unshift(entry);
  if (apiLog.length > 60) apiLog.pop();
  const cls = `s${String(entry.status)[0] || 5}`;
  $("#apilogLast").innerHTML = `${esc(entry.method)} ${esc(entry.url)} → <span class="${cls}">${entry.status || "ERR"}</span>`
    + (entry.cache ? ` <span class="xc">X-Cache: ${esc(entry.cache)}</span>` : "");
  renderLog();
}
function renderLog() {
  $("#apilogList").innerHTML = apiLog.map((e, i) => `
    <li data-i="${i}"><span class="m">${esc(e.method)}</span><span class="p">${esc(e.url)}</span>
    <span class="s${String(e.status)[0] || 5}">${e.status || "ERR"}</span>
    ${e.cache ? `<span class="xc">${esc(e.cache)}</span>` : ""}<span class="xc">${e.ms} мс</span></li>`).join("");
}
$("#apilogList").addEventListener("click", (ev) => {
  const li = ev.target.closest("li");
  if (!li) return;
  document.querySelectorAll("#apilogList li").forEach((x) => x.classList.toggle("sel", x === li));
  const e = apiLog[+li.dataset.i];
  const head = [`${e.method} ${e.url}`, `HTTP ${e.status}  (${e.ms} мс)`];
  if (e.cache) head.push(`X-Cache: ${e.cache}`);
  if (e.rid) head.push(`X-Request-ID: ${e.rid}`);
  let out = head.join("\n");
  if (e.sent !== undefined) out += `\n\n→ тело запроса:\n${JSON.stringify(maskSecrets(e.sent), null, 2)}`;
  out += `\n\n← ответ:\n${typeof e.data === "string" ? e.data : JSON.stringify(maskToken(e.data), null, 2)}`;
  $("#apilogDetail").textContent = out;
});
$("#apilogToggle").addEventListener("click", () => $("#apilog").classList.toggle("open"));

function maskSecrets(body) {
  if (!body || typeof body !== "object") return body;
  return body.password ? { ...body, password: "••••••••" } : body;
}
function maskToken(data) {
  if (!data || typeof data !== "object" || !data.access_token) return data;
  return { ...data, access_token: data.access_token.slice(0, 24) + "…" };
}

/* ===================== Уведомления ===================== */

function toast(title, text = "", error = false) {
  const el = document.createElement("div");
  el.className = "toast" + (error ? " error" : "");
  el.innerHTML = `<b>${esc(title)}</b>${text ? `<code>${esc(text)}</code>` : ""}`;
  $("#toasts").append(el);
  setTimeout(() => el.remove(), error ? 7000 : 3500);
}

/* ===================== Сессия ===================== */

function setSession(token, user) {
  state.token = token;
  state.user = user;
  try {
    if (token) localStorage.setItem("eventmap.session", JSON.stringify({ token, user }));
    else localStorage.removeItem("eventmap.session");
  } catch { /* приватный режим браузера — сессия живёт до перезагрузки */ }
  renderAccount();
}

function restoreSession() {
  try {
    const saved = JSON.parse(localStorage.getItem("eventmap.session") || "null");
    if (saved && saved.token) { state.token = saved.token; state.user = saved.user; }
  } catch { /* нет сохранённой сессии */ }
  renderAccount();
  if (state.token) {
    // Проверяем, что токен ещё действителен (GET /auth/me).
    api("users", "GET", "/auth/me", undefined, { quiet: true })
      .then((me) => setSession(state.token, me))
      .catch(() => setSession(null, null));
  }
}

const roleLabel = { user: "посетитель", organizer: "организатор", admin: "администратор" };
function can(role) { return state.user && (state.user.role === role || state.user.role === "admin"); }

function renderAccount() {
  const box = $("#account");
  if (!state.user) {
    box.innerHTML = `<button class="btn primary" id="loginBtn">Войти</button>`;
    $("#loginBtn").onclick = () => openAuth("login");
  } else {
    box.innerHTML = `<div class="who"><b>${esc(state.user.username)}</b>
      <span class="role ${esc(state.user.role)}">${esc(roleLabel[state.user.role] || state.user.role)}</span></div>
      <button class="btn small" id="logoutBtn">Выйти</button>`;
    $("#logoutBtn").onclick = () => { setSession(null, null); toast("Вы вышли из системы"); };
  }
  document.querySelectorAll(".tab[data-requires]").forEach((t) => {
    t.hidden = t.dataset.requires === "admin" ? !(state.user && state.user.role === "admin") : !state.user;
  });
  $("#createBtn").hidden = !can("organizer");
  const active = document.querySelector(".tab.active");
  if (active && active.hidden) switchView("events");
}

/* ===================== Вход и регистрация ===================== */

let authMode = "login";
function openAuth(mode) {
  setAuthMode(mode);
  $("#authErrors").innerHTML = "";
  $("#authDialog").showModal();
}
function setAuthMode(mode) {
  authMode = mode;
  document.querySelectorAll(".seg").forEach((b) => b.classList.toggle("active", b.dataset.mode === mode));
  document.querySelectorAll(".reg-only").forEach((el) => { el.hidden = mode !== "register"; });
  $("#authForm").username.previousSibling.textContent = mode === "register" ? "Логин " : "Логин или email ";
  $("#authSubmit").textContent = mode === "register" ? "Зарегистрироваться" : "Войти";
}
document.querySelectorAll(".seg").forEach((b) => b.addEventListener("click", (e) => { e.preventDefault(); setAuthMode(b.dataset.mode); }));

$("#authForm").addEventListener("submit", async (ev) => {
  ev.preventDefault();
  const f = ev.target;
  $("#authErrors").innerHTML = "";
  try {
    if (authMode === "register") {
      await api("users", "POST", "/auth/register", {
        username: f.username.value.trim(), email: f.email.value.trim(),
        password: f.password.value, role: f.role.value,
      }, { quiet: true });
      toast("Учётная запись создана", "Пароль сохранён как хэш Argon2");
    }
    const res = await api("users", "POST", "/auth/login",
      { username: f.username.value.trim(), password: f.password.value }, { quiet: true });
    setSession(res.access_token, res.user);
    $("#authDialog").close();
    f.reset();
    toast(`Добро пожаловать, ${res.user.username}`, `роль: ${res.user.role}`);
    loadEvents();
  } catch (e) {
    $("#authErrors").innerHTML = (e.details.length ? e.details : [{ message: e.message }])
      .map((d) => `<li>${esc(d.message)}</li>`).join("")
      + `<li class="hint">${esc(e.status)} ${esc(e.code)}</li>`;
  }
});

/* ===================== Карта ===================== */

const map = L.map("map", { zoomControl: true }).setView(ALMATY, 12);
// Подложка Esri World Street Map: работает без ключа API и с адреса localhost.
// (tile.openstreetmap.org блокирует такие приложения, CARTO требует ключ.)
L.tileLayer("https://server.arcgisonline.com/ArcGIS/rest/services/World_Street_Map/MapServer/tile/{z}/{y}/{x}", {
  maxZoom: 19,
  attribution: "Подложка &copy; Esri, HERE, Garmin, &copy; участники OpenStreetMap",
}).addTo(map);

function pinIcon(category, big = false) {
  const c = (CATS[category] || CATS.meetup).hex;
  const size = big ? 34 : 26;
  return L.divIcon({
    className: "", iconSize: [size, size], iconAnchor: [size / 2, size], popupAnchor: [0, -size],
    html: `<div class="pin" style="background:${c};width:${size}px;height:${size}px"></div>`,
  });
}

function renderMarkers() {
  state.markers.forEach((m) => m.remove());
  state.markers.clear();
  const bounds = [];
  for (const ev of state.events) {
    const m = L.marker([ev.lat, ev.lng], { icon: pinIcon(ev.category) })
      .addTo(map)
      .bindPopup(`<b>${esc(ev.title)}</b>${esc(fmtDate(ev.starts_at))}<br>
        <a href="#" data-open="${esc(ev.id)}">Подробнее</a>`);
    m.on("mouseover", () => highlight(ev.id, true));
    m.on("mouseout", () => highlight(ev.id, false));
    state.markers.set(ev.id, m);
    bounds.push([ev.lat, ev.lng]);
  }
  if (bounds.length) map.fitBounds(bounds, { padding: [40, 40], maxZoom: 14 });
}
map.on("popupopen", (e) => {
  const a = e.popup.getElement().querySelector("[data-open]");
  if (a) a.onclick = (ev) => { ev.preventDefault(); openEvent(a.dataset.open); };
});
function highlight(id, on) {
  const li = document.querySelector(`.event-item[data-id="${CSS.escape(id)}"]`);
  if (li) li.classList.toggle("hl", on);
}

/* ===================== Список мероприятий ===================== */

const fmt = new Intl.DateTimeFormat("ru-RU", { day: "numeric", month: "long", hour: "2-digit", minute: "2-digit" });
const fmtDay = new Intl.DateTimeFormat("ru-RU", { day: "numeric" });
const fmtMon = new Intl.DateTimeFormat("ru-RU", { month: "short" });
function fmtDate(iso) { return iso ? fmt.format(new Date(iso)) : "—"; }

function queryString() {
  const p = new URLSearchParams({ page: state.page, limit: PAGE_SIZE, sort: $("#fSort").value });
  if ($("#fCategory").value) p.set("category", $("#fCategory").value);
  if ($("#fFrom").value) p.set("date_from", new Date($("#fFrom").value + "T00:00:00").toISOString());
  if ($("#fTo").value) p.set("date_to", new Date($("#fTo").value + "T23:59:59").toISOString());
  return p.toString();
}

async function loadEvents() {
  try {
    const data = await api("events", "GET", `/events?${queryString()}`, undefined, { auth: false });
    state.events = data.items;
    state.total = data.total;
  } catch (e) {
    state.events = [];
    state.total = 0;
    $("#eventList").innerHTML = `<li class="empty">Не удалось загрузить мероприятия: ${esc(e.message)}</li>`;
    $("#listCount").textContent = "Ошибка";
    renderMarkers();
    return;
  }
  renderList();
  renderMarkers();
}

function renderList() {
  const now = Date.now();
  const pages = Math.max(1, Math.ceil(state.total / PAGE_SIZE));
  $("#listCount").textContent = `Найдено: ${state.total}`;
  $("#pageInfo").textContent = `${state.page} из ${pages}`;
  $("#prevPage").disabled = state.page <= 1;
  $("#nextPage").disabled = state.page >= pages;
  if (!state.events.length) {
    $("#eventList").innerHTML = `<li class="empty">Мероприятий не найдено</li>`;
    return;
  }
  $("#eventList").innerHTML = state.events.map((ev) => {
    const d = new Date(ev.starts_at);
    const cat = CATS[ev.category] || { label: ev.category, color: "#999" };
    return `<li class="event-item ${d.getTime() < now ? "past" : ""}" data-id="${esc(ev.id)}">
      <div class="date-chip"><b>${fmtDay.format(d)}</b><span>${fmtMon.format(d)}</span></div>
      <div><h3>${esc(ev.title)}</h3>
        <div class="meta"><span class="cat"><i class="dot" style="background:${cat.color}"></i>${esc(cat.label)}</span>
        <span>${esc(fmt.format(d).split(" в ").pop())}</span>
        ${state.user && ev.organizer_id === state.user.id ? "<span>· ваше</span>" : ""}</div></div></li>`;
  }).join("");
}

$("#eventList").addEventListener("click", (e) => {
  const li = e.target.closest(".event-item");
  if (li) openEvent(li.dataset.id);
});
$("#eventList").addEventListener("mouseover", (e) => {
  const li = e.target.closest(".event-item");
  if (!li) return;
  const m = state.markers.get(li.dataset.id);
  if (m) m.setIcon(pinIcon(state.events.find((x) => x.id === li.dataset.id).category, true));
});
$("#eventList").addEventListener("mouseout", (e) => {
  const li = e.target.closest(".event-item");
  if (!li) return;
  const m = state.markers.get(li.dataset.id);
  if (m) m.setIcon(pinIcon(state.events.find((x) => x.id === li.dataset.id).category));
});
["#fCategory", "#fFrom", "#fTo", "#fSort"].forEach((s) => $(s).addEventListener("change", () => { state.page = 1; loadEvents(); }));
$("#prevPage").onclick = () => { state.page--; loadEvents(); };
$("#nextPage").onclick = () => { state.page++; loadEvents(); };

/* ===================== Карточка мероприятия ===================== */

async function openEvent(id) {
  let ev, att;
  try {
    [ev, att] = await Promise.all([
      api("events", "GET", `/events/${encodeURIComponent(id)}`, undefined, { auth: false }),
      api("attendance", "GET", `/attendance/event/${encodeURIComponent(id)}`, undefined, { auth: false, quiet: true })
        .catch(() => null),
    ]);
  } catch { return; }
  const cat = CATS[ev.category] || { label: ev.category, color: "#999" };
  const mine = state.user && att ? att.records.find((r) => r.user_id === state.user.id) : null;
  const isOwner = state.user && (state.user.role === "admin" || ev.organizer_id === state.user.id);
  const statusButtons = state.user
    ? Object.entries(STATUS_LABEL).map(([s, label]) =>
      `<button class="btn small ${mine && mine.status === s ? "on" : ""}" data-mark="${s}">${label}</button>`).join("")
    : `<span class="hint">Войдите, чтобы отметить участие</span>`;

  $("#eventDetail").innerHTML = `<div class="detail">
    <div class="detail-cat" style="color:${cat.color}">${esc(cat.label)}</div>
    <h2>${esc(ev.title)}</h2>
    <p>${esc(ev.description)}</p>
    <dl class="facts">
      <dt>Начало</dt><dd>${esc(fmtDate(ev.starts_at))}</dd>
      <dt>Координаты</dt><dd>${ev.lat.toFixed(4)}, ${ev.lng.toFixed(4)}</dd>
      <dt>Организатор</dt><dd>${state.user && ev.organizer_id === state.user.id ? "вы" : `<code>${esc(ev.organizer_id.slice(0, 8))}…</code>`}</dd>
      <dt>Обновлено</dt><dd>${esc(fmtDate(ev.updated_at))}</dd>
    </dl>
    ${att ? `<div class="counters">
      <div class="counter"><b>${att.going_count}</b><span>пойдут</span></div>
      <div class="counter"><b>${att.interested_count}</b><span>интересуются</span></div></div>`
    : `<p class="hint">Сервис отметок сейчас недоступен — карточка показана без счётчиков.</p>`}
    <div class="actions left">${statusButtons}</div>
    ${isOwner ? `<div class="actions">
      <button class="btn small" data-edit>Изменить</button>
      <button class="btn small danger" data-delete>Удалить</button></div>` : ""}
  </div>`;

  const box = $("#eventDetail");
  box.querySelectorAll("[data-mark]").forEach((b) => b.onclick = async () => {
    try {
      const r = await api("attendance", "POST", "/attendance", { event_id: ev.id, status: b.dataset.mark });
      toast(`Отметка «${STATUS_LABEL[r.status]}» сохранена`);
      openEvent(ev.id);
    } catch { /* ошибка уже показана */ }
  });
  const edit = box.querySelector("[data-edit]");
  if (edit) edit.onclick = () => { $("#eventDialog").close(); openForm(ev); };
  const del = box.querySelector("[data-delete]");
  if (del) del.onclick = async () => {
    if (!confirm(`Удалить «${ev.title}»?`)) return;
    try {
      await api("events", "DELETE", `/events/${encodeURIComponent(ev.id)}`);
      $("#eventDialog").close();
      toast("Мероприятие удалено");
      loadEvents();
    } catch { /* ошибка уже показана */ }
  };
  if (!$("#eventDialog").open) $("#eventDialog").showModal();
  const m = state.markers.get(ev.id);
  if (m) map.panTo(m.getLatLng());
}

/* ===================== Создание и редактирование ===================== */

function toLocalInput(iso) {
  const d = new Date(iso);
  const pad = (n) => String(n).padStart(2, "0");
  return `${d.getFullYear()}-${pad(d.getMonth() + 1)}-${pad(d.getDate())}T${pad(d.getHours())}:${pad(d.getMinutes())}`;
}

function openForm(ev = null) {
  const f = $("#eventForm");
  f.reset();
  $("#formErrors").innerHTML = "";
  state.editing = ev ? ev.id : null;
  $("#formTitle").textContent = ev ? "Изменить мероприятие" : "Новое мероприятие";
  if (ev) {
    f.title.value = ev.title; f.description.value = ev.description; f.category.value = ev.category;
    f.starts_at.value = toLocalInput(ev.starts_at); f.lat.value = ev.lat; f.lng.value = ev.lng;
  } else {
    const c = map.getCenter();
    f.lat.value = c.lat.toFixed(5); f.lng.value = c.lng.toFixed(5);
  }
  $("#formDialog").showModal();
}
$("#createBtn").onclick = () => openForm();
$("#formCancel").onclick = () => $("#formDialog").close();

$("#pickOnMap").onclick = () => {
  state.picking = true;
  $("#formDialog").close();
  $("#mapHint").hidden = false;
  switchView("events");
};
map.on("click", (e) => {
  if (!state.picking) return;
  state.picking = false;
  $("#mapHint").hidden = true;
  const f = $("#eventForm");
  f.lat.value = e.latlng.lat.toFixed(5);
  f.lng.value = e.latlng.lng.toFixed(5);
  if (state.pickMarker) state.pickMarker.remove();
  state.pickMarker = L.marker(e.latlng, { icon: pinIcon(f.category.value, true) }).addTo(map);
  setTimeout(() => state.pickMarker && state.pickMarker.remove(), 4000);
  $("#formDialog").showModal();
});

$("#eventForm").addEventListener("submit", async (e) => {
  e.preventDefault();
  const f = e.target;
  const num = (v) => (v === "" ? null : Number(v));
  const payload = {
    title: f.title.value.trim(), description: f.description.value.trim(), category: f.category.value,
    starts_at: f.starts_at.value ? new Date(f.starts_at.value).toISOString() : null,
    lat: num(f.lat.value), lng: num(f.lng.value),
  };
  $("#formErrors").innerHTML = "";
  try {
    const saved = state.editing
      ? await api("events", "PUT", `/events/${encodeURIComponent(state.editing)}`, payload, { quiet: true })
      : await api("events", "POST", "/events", payload, { quiet: true });
    $("#formDialog").close();
    toast(state.editing ? "Изменения сохранены" : "Мероприятие создано", saved.title);
    await loadEvents();
    openEvent(saved.id);
  } catch (err) {
    // Ошибки валидации сервера показываются по полям (единый формат details).
    $("#formErrors").innerHTML = (err.details.length ? err.details : [{ message: err.message }])
      .map((d) => `<li>${d.field ? `<b>${esc(d.field)}</b>: ` : ""}${esc(d.message)}</li>`).join("")
      + `<li class="hint">${esc(err.status)} ${esc(err.code)}</li>`;
  }
});

/* ===================== Мои отметки ===================== */

async function loadMine() {
  const list = $("#mineList");
  list.innerHTML = `<li class="empty">Загрузка…</li>`;
  let records;
  try {
    records = await api("attendance", "GET", `/attendance/user/${encodeURIComponent(state.user.id)}`);
  } catch { list.innerHTML = `<li class="empty">Не удалось загрузить отметки</li>`; return; }
  if (!records.length) { list.innerHTML = `<li class="empty">Вы ещё не отмечались ни на одном мероприятии</li>`; return; }
  const events = await Promise.all(records.map((r) =>
    api("events", "GET", `/events/${encodeURIComponent(r.event_id)}`, undefined, { auth: false, quiet: true }).catch(() => null)));
  list.innerHTML = records.map((r, i) => {
    const ev = events[i];
    return `<li class="card"><div>
      <h3>${ev ? esc(ev.title) : "Мероприятие удалено"}</h3>
      <div class="meta">${ev ? esc(fmtDate(ev.starts_at)) : `<code>${esc(r.event_id)}</code>`} · отметка от ${esc(fmtDate(r.updated_at))}</div>
      </div><div class="card-side"><span class="badge ${esc(r.status)}">${esc(STATUS_LABEL[r.status] || r.status)}</span>
      ${ev ? `<button class="btn small" data-open="${esc(ev.id)}">Открыть</button>` : ""}</div></li>`;
  }).join("");
  list.querySelectorAll("[data-open]").forEach((b) => b.onclick = () => openEvent(b.dataset.open));
}

/* ===================== Пользователи (admin) ===================== */

async function loadUsers() {
  const body = $("#usersBody");
  body.innerHTML = `<tr><td colspan="4">Загрузка…</td></tr>`;
  try {
    const data = await api("users", "GET", "/users");
    body.innerHTML = data.items.map((u) => `<tr><td>${esc(u.username)}</td><td>${esc(u.email)}</td>
      <td><span class="role ${esc(u.role)}">${esc(u.role)}</span></td><td>${esc(fmtDate(u.created_at))}</td></tr>`).join("");
  } catch (e) {
    body.innerHTML = `<tr><td colspan="4">${esc(e.status)} ${esc(e.code)}: ${esc(e.message)}</td></tr>`;
  }
}

/* ===================== Состояние системы ===================== */

const SERVICES = [
  { key: "users", title: "users-service", tech: "Django · порт 8000" },
  { key: "events", title: "events-service", tech: "Flask · порт 5001" },
  { key: "attendance", title: "attendance-service", tech: "Flask · порт 5002" },
];
let statusTimer = null;

async function loadStatus() {
  const cards = await Promise.all(SERVICES.map(async (s) => {
    const started = performance.now();
    let body = null, code = 0;
    try {
      const res = await fetch(`/api/${s.key}/health`, { cache: "no-store" });
      code = res.status;
      body = await res.json().catch(() => null);
    } catch { /* сервис недоступен */ }
    const ms = Math.round(performance.now() - started);
    const ok = code === 200;
    const checks = body && body.checks ? Object.entries(body.checks)
      .map(([k, v]) => `<dt>${esc(k)}</dt><dd>${esc(v.status)}${v.backend ? " · " + esc(v.backend) : ""}${v.error ? " — " + esc(v.error) : ""}</dd>`).join("") : "";
    return `<div class="status-card ${ok ? "ok" : "bad"}">
      <h3>${s.title}<span class="light"></span></h3>
      <dl><dt>Стек</dt><dd>${s.tech}</dd>
      <dt>HTTP</dt><dd>${code || "нет ответа"} · ${ms} мс</dd>
      ${body && body.version ? `<dt>Версия</dt><dd>${esc(body.version)}</dd>` : ""}
      ${body && body.instance ? `<dt>Под</dt><dd>${esc(body.instance)}</dd>` : ""}
      ${checks}</dl></div>`;
  }));
  $("#statusGrid").innerHTML = cards.join("") + accessCheckCard();
  bindAccessChecks();
}

function accessCheckCard() {
  return `<div class="status-card">
    <h3>Проверка доступа</h3>
    <p class="hint">Запросы на создание мероприятия (POST /events) с разными правами. Ответ — в «Журнале API».</p>
    <div class="actions left">
      <button class="btn small" data-check="anon">Без токена → 401</button>
      <button class="btn small" data-check="me" ${state.user ? "" : "disabled"}>С моим токеном (${esc(state.user ? state.user.role : "не вошли")})</button>
      <button class="btn small" data-check="users" ${state.user ? "" : "disabled"}>GET /users (только admin)</button>
    </div></div>`;
}
function bindAccessChecks() {
  const sample = { title: "Проверка прав", description: "Тестовый запрос", lat: 43.24, lng: 76.95,
    starts_at: new Date(Date.now() + 864e5).toISOString(), category: "meetup" };
  document.querySelectorAll("[data-check]").forEach((b) => b.onclick = async () => {
    $("#apilog").classList.add("open");
    try {
      if (b.dataset.check === "anon") await api("events", "POST", "/events", sample, { auth: false });
      if (b.dataset.check === "me") {
        const ev = await api("events", "POST", "/events", sample);
        toast("201 Created — роль позволяет создавать мероприятия", "тестовое событие сразу удалено");
        await api("events", "DELETE", `/events/${encodeURIComponent(ev.id)}`);
        loadEvents();
      }
      if (b.dataset.check === "users") {
        const r = await api("users", "GET", "/users");
        toast(`200 OK — пользователей: ${r.total}`);
      }
    } catch { /* статус ошибки показан уведомлением и в журнале */ }
  });
}

/* ===================== Вкладки ===================== */

function switchView(name) {
  document.querySelectorAll(".tab").forEach((t) => t.classList.toggle("active", t.dataset.view === name));
  document.querySelectorAll(".view").forEach((v) => v.classList.toggle("active", v.id === `view-${name}`));
  clearInterval(statusTimer);
  if (name === "events") { setTimeout(() => map.invalidateSize(), 0); }
  if (name === "mine") loadMine();
  if (name === "users") loadUsers();
  if (name === "status") { loadStatus(); statusTimer = setInterval(loadStatus, 5000); }
}
$("#tabs").addEventListener("click", (e) => {
  const t = e.target.closest(".tab");
  if (t) switchView(t.dataset.view);
});

restoreSession();
loadEvents();
