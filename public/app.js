const $ = (s, el = document) => el.querySelector(s);
const $$ = (s, el = document) => [...el.querySelectorAll(s)];
const esc = (s) => String(s ?? "").replace(/[&<>"']/g, (c) => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;" })[c]);
const EMOJIS = ["❤️", "🔥", "👏", "😍"];
const ACCEPT = "image/jpeg,image/png,image/webp,image/gif,image/avif,video/mp4,video/webm,video/quicktime";
const main = $("#main"), layer = $("#layer"), audio = new Audio();
audio.loop = true;
let me = null, pageData = null, filter = "all", renderId = 0;

async function api(path, opts = {}) {
  const init = { method: opts.method || "GET", headers: {} };
  if (opts.json !== undefined) { init.body = JSON.stringify(opts.json); init.headers["content-type"] = "application/json"; }
  if (opts.raw) init.body = opts.raw;
  let res;
  try { res = await fetch("/api" + path, init); } catch { throw new Error("No connection. Check your internet and try again."); }
  const data = await res.json().catch(() => ({}));
  if (!res.ok) {
    if (res.status === 401 && me && !path.startsWith("/auth/")) { me = null; drawNav(); openAuth("login", "Your session ended. Please sign in again."); }
    throw new Error(data.error || "Something went wrong. Please try again.");
  }
  return data;
}

let toastTimer;
function toast(text) {
  const t = $("#toast");
  t.textContent = text; t.hidden = false;
  clearTimeout(toastTimer);
  toastTimer = setTimeout(() => (t.hidden = true), 3200);
}
const run = async (fn) => { try { await fn(); } catch (e) { toast(e.message); } };

/* ---------- navigation ---------- */
function go(path) { history.pushState(null, "", path); render(); scrollTo(0, 0); }
document.addEventListener("click", (e) => {
  const a = e.target.closest("a[data-link]");
  if (a && !e.ctrlKey && !e.metaKey) { e.preventDefault(); closeLayer(); go(a.getAttribute("href")); }
});
addEventListener("popstate", () => { closeLayer(); render(); });

function isDark() {
  const t = document.documentElement.dataset.theme;
  return t ? t === "dark" : matchMedia("(prefers-color-scheme: dark)").matches;
}
function drawNav() {
  const owner = location.pathname.startsWith("/s/") && pageData;
  $("#nav").innerHTML = `<button class="btn" id="nSearch" aria-label="Search"><svg width="15" height="15" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2.2" stroke-linecap="round" style="vertical-align:-2px"><circle cx="11" cy="11" r="7"/><path d="m20 20-4-4"/></svg></button>` +
    (owner ? `<button class="btn" id="nCopy">Copy link</button>` : "") +
    `<button class="btn" id="nTheme">${isDark() ? "Light" : "Dark"}</button>` +
    (me ? `<a class="btn" href="/me" data-link><span class="avs">${esc(me.brandName[0].toUpperCase())}</span>My studio</a>`
        : `<button class="btn" id="nIn">Sign in</button>`);
  $("#nSearch").onclick = openSearch;
  $("#nTheme").onclick = () => {
    const next = isDark() ? "light" : "dark";
    document.documentElement.dataset.theme = next;
    try { localStorage.setItem("kz-theme", next); } catch {}
    drawNav();
  };
  if ($("#nCopy")) $("#nCopy").onclick = () => share(pageData.owner.slug);
  if ($("#nIn")) $("#nIn").onclick = () => openAuth("welcome");
}
async function share(slug) {
  const link = `${location.origin}/s/${slug}`;
  try { await navigator.clipboard.writeText(link); toast("Link copied"); } catch { prompt("Copy your link:", link); }
}
function setMusic(src) {
  const b = $("#music");
  if (audio.dataset.src !== (src || "")) {
    audio.pause(); audio.dataset.src = src || "";
    if (src) audio.src = src; else audio.removeAttribute("src");
    b.textContent = "♪ Play music"; b.setAttribute("aria-pressed", "false");
  }
  b.hidden = !src;
}
$("#music").onclick = () => run(async () => {
  if (audio.paused) await audio.play().catch(() => { throw new Error("This music could not be played."); });
  else audio.pause();
});
for (const ev of ["play", "pause"]) audio.addEventListener(ev, () => {
  $("#music").textContent = audio.paused ? "♪ Play music" : "❚❚ Pause music";
  $("#music").setAttribute("aria-pressed", String(!audio.paused));
});

async function loadMe() { me = (await api("/me")).user; }

async function render() {
  const id = ++renderId;
  const path = location.pathname;
  pageData = null; setMusic(null); drawNav();
  try {
    if (path.startsWith("/s/")) await renderPage(decodeURIComponent(path.slice(3).replace(/\/$/, "")), id);
    else if (path === "/me") await renderStudio(id);
    else await renderHome(id);
  } catch (e) {
    if (id !== renderId) return;
    main.innerHTML = `<section class="hero"><h1>Not here</h1><p>${esc(e.message)}</p><div class="row"><a class="btn go" href="/" data-link>Go to studio.kazi</a></div></section>`;
  }
}

const studioCards = (list) => list.map((s) => `<a class="studio" href="/s/${esc(s.slug)}" data-link>
  ${s.coverKind === "video" ? `<video src="${esc(s.cover)}#t=0.1" muted preload="metadata"></video>` : `<img src="${esc(s.cover)}" alt="" loading="lazy">`}
  <div><strong>${esc(s.brandName)}</strong><small>${esc(s.description)}</small></div></a>`).join("");

async function renderHome(id) {
  document.title = "studio.kazi";
  main.innerHTML = `<section class="hero"><p class="eyebrow">studio.kazi</p><h1>Your brand, your soul.</h1>
    <p>Put your photos and videos on your own page, then share one link.</p>
    <div class="row"><button class="btn go" id="hAdd">+ Add your work</button>
    ${me ? `<a class="btn" href="/s/${esc(me.slug)}" data-link>View my page</a>` : `<button class="btn" id="hIn">Sign in</button>`}</div></section>
    <div id="explore"></div>`;
  $("#hAdd").onclick = () => startAdd();
  if ($("#hIn")) $("#hIn").onclick = () => openAuth("welcome");
  const { studios } = await api("/discover");
  if (id !== renderId) return;
  $("#explore").innerHTML = studios.length ? `<h2 class="sec">Discover studios</h2><div class="studios">${studioCards(studios)}</div>`
    : `<div class="empty">No studios yet. Be the first to share your work.</div>`;
}

/* ---------- a shared page ---------- */
async function renderPage(slug, id) {
  const data = await api("/pages/" + encodeURIComponent(slug));
  if (id !== renderId) return;
  pageData = data; filter = "all";
  const o = data.owner;
  document.title = `${o.brandName} · studio.kazi`;
  drawNav(); setMusic(o.music);
  main.innerHTML = `<section class="hero"><p class="eyebrow">studio.kazi</p><h1>${esc(o.brandName)}</h1><p>${esc(o.description)}</p>
    ${data.mine && !o.published ? `<p class="hint">Your page is hidden. Only you can see it.</p>` : ""}
    ${o.whatsapp ? `<div class="row"><a class="btn wa" target="_blank" rel="noopener" href="https://wa.me/${esc(o.whatsapp.slice(1))}?text=${encodeURIComponent("Hello " + o.brandName + ", I saw your work on studio.kazi.")}">WhatsApp us</a></div>` : ""}</section>
    <div class="sectors" id="chips"></div><div id="grid"></div>`;
  drawGrid();
}
const visible = () => pageData.media.filter((m) => filter === "all" || m.sectorId === filter);
function drawGrid() {
  const used = new Set(pageData.media.map((m) => m.sectorId));
  const sectors = pageData.sectors.filter((s) => pageData.mine || used.has(s.id));
  $("#chips").innerHTML = [{ id: "all", name: "All" }, ...sectors].map((s) =>
    `<button class="chip ${filter === s.id ? "on" : ""}" data-s="${esc(s.id)}" aria-pressed="${filter === s.id}">${esc(s.name)}</button>`).join("") +
    `<button class="chip add" id="addChip">+ Add</button>`;
  $$("#chips [data-s]").forEach((b) => (b.onclick = () => { filter = b.dataset.s; drawGrid(); }));
  $("#addChip").onclick = () => startAdd(pageData.mine && filter !== "all" ? filter : "");
  const items = visible(), grid = $("#grid");
  if (!items.length) { grid.className = "empty"; grid.textContent = "No work here yet."; return; }
  grid.className = "grid";
  grid.innerHTML = items.map((m, i) => `<button class="tile reveal" data-i="${i}" aria-label="Open ${esc(m.title || m.kind)}">
    ${m.kind === "image" ? `<img src="${m.url}" alt="${esc(m.title)}" loading="lazy">` : `<video src="${m.url}#t=0.1" muted playsinline preload="metadata"></video><span class="play">▶</span>`}
    ${pageData.mine && !m.isPublic ? `<span class="badge">Hidden</span>` : ""}
    ${m.title ? `<span class="cap">${esc(m.title)}</span>` : ""}</button>`).join("");
  const io = new IntersectionObserver((es) => es.forEach((e) => { if (e.isIntersecting) { e.target.classList.add("in"); io.unobserve(e.target); } }));
  $$(".tile", grid).forEach((t) => { io.observe(t); t.onclick = () => openViewer(items, +t.dataset.i); });
}

/* ---------- pop-up plumbing ---------- */
let cleanup = null, opener = null;
function openLayer(html, onClose) {
  closeLayer();
  opener = document.activeElement;
  layer.innerHTML = html;
  document.body.classList.add("modal");
  cleanup = onClose || null;
  document.body.style.overflow = "hidden";
  const first = $("input:not([type=file]),button", layer);
  if (first) first.focus({ preventScroll: true });
}
function closeLayer() {
  if (!layer.innerHTML) return;
  if (cleanup) cleanup();
  cleanup = null; layer.innerHTML = "";
  document.body.classList.remove("modal");
  document.body.style.overflow = "";
  if (opener?.isConnected) opener.focus({ preventScroll: true });
}
document.addEventListener("keydown", (e) => { if (e.key === "Escape") closeLayer(); });

/* ---------- country code selector ---------- */
const COUNTRIES = [["UG","Uganda","256"],["KE","Kenya","254"],["TZ","Tanzania","255"],["RW","Rwanda","250"],["BI","Burundi","257"],["SS","South Sudan","211"],["CD","DR Congo","243"],["ET","Ethiopia","251"],["SO","Somalia","252"],["SD","Sudan","249"],["EG","Egypt","20"],["NG","Nigeria","234"],["GH","Ghana","233"],["CI","Côte d’Ivoire","225"],["SN","Senegal","221"],["CM","Cameroon","237"],["ZA","South Africa","27"],["ZM","Zambia","260"],["ZW","Zimbabwe","263"],["MW","Malawi","265"],["MZ","Mozambique","258"],["BW","Botswana","267"],["NA","Namibia","264"],["AO","Angola","244"],["MA","Morocco","212"],["DZ","Algeria","213"],["GB","United Kingdom","44"],["IE","Ireland","353"],["US","United States","1"],["CA","Canada","1"],["FR","France","33"],["DE","Germany","49"],["NL","Netherlands","31"],["BE","Belgium","32"],["IT","Italy","39"],["ES","Spain","34"],["SE","Sweden","46"],["NO","Norway","47"],["CH","Switzerland","41"],["AE","United Arab Emirates","971"],["SA","Saudi Arabia","966"],["QA","Qatar","974"],["TR","Türkiye","90"],["IN","India","91"],["PK","Pakistan","92"],["CN","China","86"],["JP","Japan","81"],["KR","South Korea","82"],["MY","Malaysia","60"],["AU","Australia","61"],["NZ","New Zealand","64"],["BR","Brazil","55"],["MX","Mexico","52"]];
const flag = (c) => String.fromCodePoint(...[...c].map((x) => 127397 + x.charCodeAt(0)));

function phoneField(host, value = "") {
  let country = [...COUNTRIES].sort((a, b) => b[2].length - a[2].length).find((c) => value.startsWith("+" + c[2])) || COUNTRIES[0];
  const rest = value ? value.slice(country[2].length + 1) : "";
  host.innerHTML = `<div class="ph"><button type="button" class="btn cc" aria-label="Country code" aria-expanded="false"></button>
    <input class="adin" type="tel" inputmode="numeric" autocomplete="tel-national" placeholder="772 123456" aria-label="WhatsApp number" value="${esc(rest)}">
    <div class="cclist" hidden><input class="adin" placeholder="Search country" aria-label="Search country"><ul></ul></div></div>`;
  const btn = $(".cc", host), list = $(".cclist", host), search = $("input", list), num = $("input[type=tel]", host);
  const label = () => (btn.textContent = `${flag(country[0])} +${country[2]} ▾`);
  const fill = () => {
    const q = search.value.toLowerCase();
    $("ul", list).innerHTML = COUNTRIES.filter((c) => c[1].toLowerCase().includes(q) || c[2].startsWith(q.replace("+", "")))
      .map((c) => `<li><button type="button" data-c="${c[0]}">${flag(c[0])} ${esc(c[1])}<span>+${c[2]}</span></button></li>`).join("");
    $$("[data-c]", list).forEach((b) => (b.onclick = () => { country = COUNTRIES.find((c) => c[0] === b.dataset.c); label(); toggle(false); num.focus(); }));
  };
  const toggle = (open) => { list.hidden = !open; btn.setAttribute("aria-expanded", open); if (open) { search.value = ""; fill(); search.focus(); } };
  btn.onclick = () => toggle(list.hidden);
  search.oninput = fill;
  search.onkeydown = (e) => { if (e.key === "Enter") { e.preventDefault(); $("[data-c]", list)?.click(); } };
  label();
  return () => { const n = num.value.replace(/\D/g, "").replace(/^0+/, ""); return n ? `+${country[2]}${n}` : ""; };
}

/* ---------- sign in / sign up ---------- */
let afterLogin = null;
function openAuth(step = "welcome", note = "", email = "") {
  openLayer(`<div class="wrapm" id="authm"><div class="aub" role="dialog" aria-modal="true" aria-label="Sign in or sign up">
    <div class="aup"><img src="/friends.jpg" alt="Two friends looking at a phone together"><div class="aupt"><h2>Your brand, your soul.</h2><p>Share your work with one link.</p></div></div>
    <div class="auf"><button class="spx auclose" aria-label="Close">×</button><div id="auBody"></div></div></div></div>`);
  $(".auclose", layer).onclick = closeLayer;
  authStep(step, note, email);
}
function authStep(step, note, email = "") {
  const box = $("#auBody");
  if (step === "welcome") {
    box.innerHTML = `<div id="auWel"><h2 class="auwh">Welcome to studio.kazi</h2><p class="auwp">Sign in, or create your page in a minute.</p>
      <button class="btn aub1" id="wIn">Sign in</button><button class="btn aub2" id="wUp">Sign up</button></div>`;
    $("#wIn").onclick = () => authStep("login");
    $("#wUp").onclick = () => authStep("signup");
    return;
  }
  const up = step === "signup";
  box.innerHTML = `<form id="auForm" novalidate><button type="button" class="lnk2" id="back">‹ Back</button>
    <h2 class="auft">${up ? "Create your account" : "Sign in"}</h2>${note ? `<p class="hint">${esc(note)}</p>` : ""}
    ${up ? `<div class="seg2" role="group" aria-label="Account type"><button type="button" class="btn on" data-t="personal" aria-pressed="true">Personal</button><button type="button" class="btn" data-t="business" aria-pressed="false">Business</button></div>
      <div class="fld"><label for="aName">Name or brand name</label><input class="adin" id="aName" maxlength="30" autocomplete="name"></div>` : ""}
    <div class="fld"><label for="aMail">Email</label><input class="adin" id="aMail" type="email" autocomplete="email" value="${esc(email)}"></div>
    <div class="fld"><label for="aPw">Password</label><div class="pw"><input class="adin" id="aPw" type="password" autocomplete="${up ? "new-password" : "current-password"}"><button type="button" class="pws">Show</button></div>${up ? `<div class="hint">At least 8 characters</div>` : ""}</div>
    ${up ? `<div class="fld" id="waF" hidden><label>WhatsApp number</label><div id="waH"></div></div>` : ""}
    <p class="aue" id="aErr" role="alert"></p><button class="btn aub1" id="aGo">${up ? "Sign up" : "Sign in"}</button>
    <p class="auS">${up ? "Already have an account?" : "New here?"} <button type="button" class="lnk" id="swap">${up ? "Sign in" : "Sign up"}</button></p></form>`;
  let type = "personal", readPhone = () => "";
  $("#back").onclick = () => authStep("welcome");
  $("#swap").onclick = () => authStep(up ? "login" : "signup");
  $(".pws", box).onclick = (e) => { const i = $("#aPw"); i.type = i.type === "password" ? "text" : "password"; e.target.textContent = i.type === "password" ? "Show" : "Hide"; };
  if (up) {
    readPhone = phoneField($("#waH"));
    $$("[data-t]", box).forEach((b) => (b.onclick = () => {
      type = b.dataset.t;
      $$("[data-t]", box).forEach((x) => { x.classList.toggle("on", x === b); x.setAttribute("aria-pressed", x === b); });
      $("#waF").hidden = type !== "business";
    }));
  }
  $("#auForm").onsubmit = async (e) => {
    e.preventDefault();
    const btn = $("#aGo"), err = $("#aErr"), mail = $("#aMail").value.trim(), password = $("#aPw").value;
    err.textContent = ""; btn.disabled = true;
    try {
      if (up) {
        await api("/auth/signup", { method: "POST", json: { brandName: $("#aName").value, email: mail, password, accountType: type, whatsapp: readPhone() } });
        box.innerHTML = `<div class="welcome"><div class="adchk">✓</div><h2 class="auwh">Welcome to studio.kazi</h2><p class="auwp">Your account is ready. Sign in to start.</p></div>`;
        setTimeout(() => { if (box.isConnected) authStep("login", "", mail); }, 3000);
      } else {
        await api("/auth/login", { method: "POST", json: { email: mail, password } });
        await loadMe(); closeLayer();
        const next = afterLogin; afterLogin = null;
        if (next) next(); else render();
        toast(`Welcome back, ${me.brandName}`);
      }
    } catch (ex) { err.textContent = ex.message; btn.disabled = false; }
  };
  $(up ? "#aName" : email ? "#aPw" : "#aMail").focus({ preventScroll: true });
}

/* ---------- uploading ---------- */
async function uploadFile(file, fields, onProgress) {
  const up = await api("/uploads", { method: "POST", json: { ...fields, mime: file.type, size: file.size } });
  try {
    for (let n = 1; n <= up.parts; n++) {
      const chunk = file.slice((n - 1) * up.partSize, n * up.partSize);
      for (let attempt = 1; ; attempt++) {
        try { await api(`/uploads/${up.id}/parts/${n}`, { method: "PUT", raw: chunk }); break; }
        catch (e) { if (attempt >= 3) throw e; await new Promise((r) => setTimeout(r, 1000 * attempt)); }
      }
      onProgress?.(n / up.parts);
    }
    await api(`/uploads/${up.id}/complete`, { method: "POST" });
  } catch (e) {
    api(`/uploads/${up.id}`, { method: "DELETE" }).catch(() => {});
    throw e;
  }
}

function startAdd(sectorId = "") {
  if (!me) { afterLogin = () => startAdd(); return openAuth("welcome"); }
  run(() => addWizard(sectorId));
}
async function addWizard(sectorId) {
  const mine = await api("/pages/" + me.slug);
  const st = { step: 1, sector: sectorId || "", files: [], title: "", description: "", isPublic: true, busy: false, dir: "inR" };
  openLayer(`<div class="wrapm" id="ad"><div class="adb" role="dialog" aria-modal="true" aria-label="Add your work">
    <div class="adh"><span id="adStep"></span><button class="spx" id="adX" aria-label="Close">×</button></div><div class="adbar"><i></i></div>
    <div class="adbody"></div><div class="adf"></div></div></div>`, () => { st.closed = true; });
  $("#adX").onclick = closeLayer;
  const body = $(".adbody", layer), foot = $(".adf", layer);
  const move = (d) => { st.step += d; st.dir = d > 0 ? "inR" : "inL"; draw(); };
  function draw() {
    $("#adStep").textContent = `Step ${st.step} of 4`;
    $(".adbar i", layer).style.width = st.step * 25 + "%";
    body.className = "adbody " + st.dir;
    foot.innerHTML = st.step < 4 ? `${st.step > 1 ? `<button class="btn" id="adB">Back</button>` : ""}<button class="btn go" id="adN">${st.step === 3 ? "Upload" : "Next"}</button>` : "";
    if ($("#adB")) $("#adB").onclick = () => move(-1);
    if (st.step === 1) {
      body.innerHTML = `<h2>Choose a category</h2><p class="adp">Where should this work appear?</p>
        <div class="adchips">${mine.sectors.map((s) => `<button class="chip ${st.sector === s.id ? "on" : ""}" data-s="${s.id}" aria-pressed="${st.sector === s.id}">${esc(s.name)}</button>`).join("")}</div>
        <div class="ph"><input class="adin" id="newS" maxlength="24" placeholder="Or name a new category" aria-label="New category"><button class="btn" id="newB">Add</button></div>`;
      $$("[data-s]", body).forEach((b) => (b.onclick = () => { st.sector = b.dataset.s; st.dir = ""; draw(); }));
      $("#newB").onclick = () => run(async () => {
        const { sector } = await api("/sectors", { method: "POST", json: { name: $("#newS").value } });
        if (!mine.sectors.some((s) => s.id === sector.id)) mine.sectors.push(sector);
        st.sector = sector.id; st.dir = ""; draw();
      });
      $("#adN").disabled = !st.sector;
      $("#adN").onclick = () => move(1);
    } else if (st.step === 2) {
      body.innerHTML = `<h2>Choose your files</h2><p class="adp">Photos and videos are kept at full quality.</p>
        <label class="adz"><strong>Tap to choose</strong><span>or drag files here</span><span>Photos up to 25 MB · videos up to 500 MB</span><input type="file" id="fi" multiple accept="${ACCEPT}"></label>
        <ul class="files">${st.files.map((f) => `<li><span>${esc(f.name)}</span><span>${(f.size / 1048576).toFixed(1)} MB</span></li>`).join("")}</ul>`;
      const pick = (list) => { if (list.length) { st.files = [...list].slice(0, 20); st.dir = ""; draw(); } };
      $("#fi").onchange = (e) => pick(e.target.files);
      const z = $(".adz", body);
      z.ondragover = (e) => { e.preventDefault(); z.classList.add("drag"); };
      z.ondragleave = () => z.classList.remove("drag");
      z.ondrop = (e) => { e.preventDefault(); pick(e.dataTransfer.files); };
      $("#adN").disabled = !st.files.length;
      $("#adN").onclick = () => move(1);
    } else if (st.step === 3) {
      body.innerHTML = `<h2>Describe it</h2><p class="adp">Shown at the bottom of the viewer.</p>
        <div class="fld"><label for="ti">Title (optional)</label><input class="adin" id="ti" maxlength="80" value="${esc(st.title)}"></div>
        <div class="fld"><label for="de">Description (optional)</label><textarea class="adin" id="de" maxlength="300">${esc(st.description)}</textarea></div>
        <label class="check"><input type="checkbox" id="pu" ${st.isPublic ? "checked" : ""}> Show on my public page</label>`;
      $("#ti").oninput = (e) => (st.title = e.target.value);
      $("#de").oninput = (e) => (st.description = e.target.value);
      $("#pu").onchange = (e) => (st.isPublic = e.target.checked);
      $("#adN").onclick = () => { move(1); upload(); };
    } else {
      body.innerHTML = `<div class="addone"><h2 id="upH">Uploading…</h2><p class="adp" id="upP">Keep this window open.</p><div class="prog"><i></i></div></div>`;
    }
  }
  async function upload() {
    const total = st.files.length, errors = [];
    let done = 0;
    for (const [i, file] of st.files.entries()) {
      if (st.closed) break;
      $("#upP").textContent = `${i + 1} of ${total}: ${file.name}`;
      try {
        await uploadFile(file, { purpose: "work", sectorId: st.sector, title: st.title, description: st.description, isPublic: st.isPublic },
          (p) => { const bar = $(".prog i", layer); if (bar) bar.style.width = ((i + p) / total) * 100 + "%"; });
        done++;
      } catch (e) { errors.push(`${file.name}: ${e.message}`); }
    }
    await loadMe();
    if (st.closed) { if (done) render(); return; }
    body.innerHTML = `<div class="addone">${done ? `<div class="adchk">✓</div>` : ""}<h2>${done ? `${done} added` : "Nothing was added"}</h2>
      ${errors.map((e) => `<p class="aue">${esc(e)}</p>`).join("")}</div>`;
    foot.innerHTML = `<button class="btn" id="more">Add more</button><button class="btn go" id="see">View my page</button>`;
    $("#more").onclick = () => run(() => addWizard(st.sector));
    $("#see").onclick = () => { closeLayer(); go("/s/" + me.slug); };
  }
  draw();
}

/* ---------- viewer (status style) ---------- */
function openViewer(items, start) {
  let i = start, t = 0, last = 0, raf = 0, held = false, ended = false, poll = 0, down = null, musicWasOn = false;
  openLayer(`<div id="viewer" role="dialog" aria-modal="true" aria-label="Viewer"><div id="stage">
    <div id="lbArt"></div><div id="shade"></div><div id="segs">${items.map(() => `<span class="seg"><i></i></span>`).join("")}</div>
    <div id="lbTop"><span class="av"></span><span class="who"><strong>${esc(pageData.owner.brandName)}</strong><small id="vCount"></small></span>
      <button class="lbb" id="vSound" aria-label="Sound" hidden>🔇</button><button class="lbb" id="vX" aria-label="Close">×</button></div>
    <div id="lbCap"></div><div id="endc" hidden></div></div></div>`, () => {
    cancelAnimationFrame(raf); clearInterval(poll); document.removeEventListener("keydown", keys);
    if (musicWasOn) audio.play().catch(() => {});
  });
  const stage = $("#stage"), art = $("#lbArt"), cap = $("#lbCap"), end = $("#endc"), segs = $$(".seg i", layer);
  const video = () => $("video", art);
  function show(n) {
    if (n >= items.length) return finish();
    i = Math.max(0, n); t = 0; ended = false; end.hidden = true; end.innerHTML = "";
    const m = items[i];
    segs.forEach((s, k) => (s.style.width = k < i ? "100%" : "0"));
    $("#vCount").textContent = `${i + 1} of ${items.length}`;
    art.innerHTML = m.kind === "image" ? `<img class="full" src="${m.url}" alt="${esc(m.title)}">` : `<video src="${m.url}" playsinline autoplay></video>`;
    $("#vSound").hidden = m.kind !== "video";
    const v = video();
    if (v) {
      if (!audio.paused) { musicWasOn = true; audio.pause(); }
      v.onended = () => show(i + 1);
      v.play().catch(() => { v.muted = true; v.play().catch(() => {}); $("#vSound").textContent = "🔇"; });
      $("#vSound").textContent = v.muted ? "🔇" : "🔊";
    }
    cap.classList.remove("open");
    cap.innerHTML = `<h3>${esc(m.title)}</h3><p>${esc(m.description)}</p><div class="cb">${EMOJIS.map((e) => `<button class="rb" data-e="${e}" aria-label="React ${e}">${e}<i>${m.reactions[e] || ""}</i></button>`).join("")}</div>`;
    $$("[data-e]", cap).forEach((b) => (b.onclick = (ev) => {
      ev.stopPropagation(); fly(b.dataset.e);
      run(async () => { const r = await api(`/media/${m.id}/react`, { method: "POST", json: { emoji: b.dataset.e } }); counts(m, r.reactions, false); });
    }));
  }
  function counts(m, next, animate) {
    if (animate) for (const e of EMOJIS) if ((next[e] || 0) > (m.reactions[e] || 0)) fly(e);
    m.reactions = next;
    if (items[i] === m) $$("[data-e]", cap).forEach((b) => ($("i", b).textContent = next[b.dataset.e] || ""));
  }
  function fly(e) {
    const s = document.createElement("span");
    s.className = "fl"; s.textContent = e; s.style.left = 15 + Math.random() * 70 + "%";
    stage.append(s); setTimeout(() => s.remove(), 1300);
  }
  function finish() {
    ended = true; video()?.pause(); segs.forEach((s) => (s.style.width = "100%"));
    const others = pageData.sectors.filter((s) => s.id !== filter && pageData.media.some((m) => m.sectorId === s.id));
    end.hidden = false;
    end.innerHTML = `<h3>You've seen it all</h3><div class="adchips">${others.map((s) => `<button class="chip" data-s="${s.id}">${esc(s.name)}</button>`).join("")}</div>
      <button class="btn go" id="again">Watch again</button><button class="btn chip" id="shut">Back to page</button><div id="more" style="width:100%"></div>`;
    $("#again").onclick = () => show(0);
    $("#shut").onclick = closeLayer;
    $$("[data-s]", end).forEach((b) => (b.onclick = () => { filter = b.dataset.s; drawGrid(); openViewer(visible(), 0); }));
    api("/discover?exclude=" + encodeURIComponent(pageData.owner.slug)).then(({ studios }) => {
      if (studios.length && $("#more", end)) $("#more", end).innerHTML = `<p>More studios to discover</p><div class="studios">${studioCards(studios.slice(0, 4))}</div>`;
    }).catch(() => {});
  }
  function tick(now) {
    const dt = last ? now - last : 0; last = now;
    if (!ended) {
      const v = video();
      if (v) segs[i].style.width = v.duration ? (v.currentTime / v.duration) * 100 + "%" : "0";
      else if (!held && !cap.classList.contains("open") && $("img", art)?.complete) {
        t += dt; segs[i].style.width = Math.min(100, t / 60) + "%";
        if (t >= 6000) show(i + 1);
      }
    }
    raf = requestAnimationFrame(tick);
  }
  function keys(e) {
    if (e.key === "ArrowRight" && !ended) show(i + 1);
    if (e.key === "ArrowLeft") show(i - 1);
  }
  document.addEventListener("keydown", keys);
  $("#vX").onclick = closeLayer;
  $("#vSound").onclick = () => { const v = video(); if (v) { v.muted = !v.muted; $("#vSound").textContent = v.muted ? "🔇" : "🔊"; } };
  cap.onclick = () => cap.classList.toggle("open");
  // tap left/right, hold to pause, swipe down to close
  stage.onpointerdown = (e) => {
    if (e.target.closest("button,a,#lbCap,#endc")) return;
    down = { x: e.clientX, y: e.clientY, at: Date.now() };
    held = true; video()?.pause();
    down.timer = setTimeout(() => $("#viewer").classList.add("hold"), 250);
  };
  stage.onpointerup = stage.onpointercancel = (e) => {
    if (!down) return;
    const d = down; down = null; held = false; clearTimeout(d.timer);
    $("#viewer").classList.remove("hold"); video()?.play().catch(() => {});
    if (e.type === "pointercancel") return;
    const dx = e.clientX - d.x, dy = e.clientY - d.y;
    if (dy > 90) return closeLayer();
    if (Math.abs(dx) > 60) return show(dx < 0 ? i + 1 : i - 1);
    const r = stage.getBoundingClientRect();
    if (Date.now() - d.at < 250) show(e.clientX < r.left + r.width / 3 ? i - 1 : i + 1);
  };
  poll = setInterval(() => {
    if (ended || document.hidden) return;
    const m = items[i];
    api(`/media/${m.id}/reactions`).then((r) => counts(m, r.reactions, true)).catch(() => {});
  }, 5000);
  show(start);
  raf = requestAnimationFrame(tick);
}

/* ---------- search ---------- */
function openSearch() {
  openLayer(`<div class="wrapm" id="sp" style="opacity:1;align-items:flex-start"><div class="spb" style="transform:none" role="dialog" aria-modal="true" aria-label="Search">
    <div class="spi">⌕<input id="sq" placeholder="${pageData ? "Search this page" : "Search studios"}" autocomplete="off" aria-label="Search"><button class="spx" id="sx" aria-label="Close">×</button></div>
    <ul id="spr"></ul></div></div>`);
  const q = $("#sq"), list = $("#spr"), page = pageData;
  let timer, seq = 0;
  $("#sx").onclick = closeLayer;
  $("#sp").onclick = (e) => { if (e.target.id === "sp") closeLayer(); };
  async function find() {
    const term = q.value.trim().toLowerCase(), mine = ++seq;
    if (page) {
      const names = Object.fromEntries(page.sectors.map((s) => [s.id, s.name]));
      const found = page.media.filter((m) => `${m.title} ${m.description} ${names[m.sectorId] || ""}`.toLowerCase().includes(term)).slice(0, 20);
      list.innerHTML = found.length ? found.map((m, i) => `<li><button class="sri" data-i="${i}">${m.kind === "image" ? `<img class="th" src="${m.url}" alt="" style="object-fit:contain">` : `<span class="th">▶</span>`}<span>${esc(m.title || "Untitled")}<small>${esc(names[m.sectorId] || "")}</small></span></button></li>`).join("") : `<li class="spe">Nothing found</li>`;
      $$("[data-i]", list).forEach((b) => (b.onclick = () => openViewer(found, +b.dataset.i)));
    } else {
      const { studios } = await api("/discover?q=" + encodeURIComponent(term));
      if (mine !== seq) return;
      list.innerHTML = studios.length ? studios.map((s) => `<li><a class="sri" href="/s/${esc(s.slug)}" data-link><span>${esc(s.brandName)}<small>${esc(s.description)}</small></span></a></li>`).join("") : `<li class="spe">Nothing found</li>`;
    }
  }
  q.oninput = () => { clearTimeout(timer); timer = setTimeout(() => run(find), 200); };
  q.onkeydown = (e) => { if (e.key === "Enter") $(".sri", list)?.click(); };
  run(find);
}

/* ---------- My studio ---------- */
async function renderStudio(id) {
  document.title = "My studio · studio.kazi";
  if (!me) {
    main.innerHTML = `<section class="hero"><h1>My studio</h1><p>Sign in to manage your page.</p><div class="row"><button class="btn go" id="mIn">Sign in</button></div></section>`;
    $("#mIn").onclick = () => openAuth("welcome");
    return;
  }
  await loadMe();
  const data = await api("/pages/" + me.slug);
  if (id !== renderId) return;
  const names = [{ id: "", name: "No category" }, ...data.sectors];
  main.innerHTML = `<section class="hero"><p class="eyebrow">My studio</p><h1>${esc(me.brandName)}</h1>
      <div class="row"><button class="btn go" id="mAdd">+ Add work</button><a class="btn" href="/s/${esc(me.slug)}" data-link>View my page</a><button class="btn" id="mCopy">Copy link</button><button class="btn" id="mOut">Sign out</button></div></section>
    <form class="panel" id="prof"><h2>Your page</h2>
      <div class="fld"><label for="pName">Brand name</label><input class="adin" id="pName" maxlength="30" value="${esc(me.brandName)}"></div>
      <div class="fld"><label for="pSlug">Your link: ${esc(location.host)}/s/…</label><input class="adin" id="pSlug" maxlength="30" value="${esc(me.slug)}"></div>
      <div class="fld"><label for="pDesc">Short description</label><textarea class="adin" id="pDesc" maxlength="260">${esc(me.description)}</textarea><div class="hint" id="words"></div></div>
      <div class="fld"><label for="pType">Account type</label><select class="adin" id="pType"><option value="personal">Personal</option><option value="business">Business (adds a WhatsApp button)</option></select></div>
      <div class="fld" id="pWaF"><label>WhatsApp number</label><div id="pWa"></div></div>
      <label class="check"><input type="checkbox" id="pPub" ${me.published ? "checked" : ""}> My page is visible to anyone with the link</label>
      <button class="btn go">Save</button></form>
    <section class="panel"><h2>Background music</h2><p class="adp">${me.music ? "Your music is set. Visitors tap to play it." : "Upload your own MP3, M4A, OGG or WAV (up to 15 MB)."}</p>
      ${me.music ? `<audio controls src="${esc(me.music)}" style="width:100%"></audio>` : ""}
      <div class="row"><label class="btn">${me.music ? "Replace music" : "Choose music"}<input type="file" id="mFile" accept="audio/*" hidden></label>${me.music ? `<button class="btn danger" id="mDel">Remove</button>` : ""}<span class="hint" id="mProg"></span></div></section>
    <section class="panel"><h2>Categories</h2><div class="adchips">${data.sectors.map((s) => `<span class="chip chipx">${esc(s.name)}<button data-del="${s.id}" aria-label="Remove ${esc(s.name)}">×</button></span>`).join("")}</div>
      <form class="ph" id="cat"><input class="adin" id="cName" maxlength="24" placeholder="New category" aria-label="New category"><button class="btn">Add</button></form></section>
    <section class="panel"><h2>Your work (${data.media.length})</h2>
      <div class="hint">${(me.used / 1048576).toFixed(1)} MB of ${Math.round(me.quota / 1048576)} MB used</div><div class="meter"><i style="width:${Math.min(100, (me.used / me.quota) * 100)}%"></i></div>
      ${data.media.map((m) => `<div class="work" data-id="${m.id}">${m.kind === "image" ? `<img src="${m.url}" alt="" loading="lazy">` : `<video src="${m.url}#t=0.1" muted preload="metadata"></video>`}
        <div><div class="two"><input class="adin" data-f="title" maxlength="80" placeholder="Title" aria-label="Title" value="${esc(m.title)}">
          <select class="adin" data-f="sectorId" aria-label="Category">${names.map((s) => `<option value="${s.id}" ${(m.sectorId || "") === s.id ? "selected" : ""}>${esc(s.name)}</option>`).join("")}</select></div>
          <textarea class="adin" data-f="description" maxlength="300" placeholder="Description" aria-label="Description">${esc(m.description)}</textarea>
          <label class="check"><input type="checkbox" data-f="isPublic" ${m.isPublic ? "checked" : ""}> Show on my public page</label>
          <button class="btn" data-save>Save</button> <button class="btn danger" data-remove>Delete</button></div></div>`).join("")}</section>`;
  const readPhone = phoneField($("#pWa"), me.whatsapp);
  const type = $("#pType"), desc = $("#pDesc");
  type.value = me.accountType;
  const sync = () => ($("#pWaF").hidden = type.value !== "business");
  const count = () => { const n = desc.value.trim() ? desc.value.trim().split(/\s+/).length : 0; $("#words").textContent = `${n} of 25 words`; $("#words").classList.toggle("danger", n > 25); };
  type.onchange = sync; desc.oninput = count; sync(); count();
  const again = async (msg) => { await loadMe(); drawNav(); await renderStudio(renderId); toast(msg); };
  $("#mAdd").onclick = () => startAdd();
  $("#mCopy").onclick = () => share(me.slug);
  $("#mOut").onclick = () => run(async () => { await api("/auth/logout", { method: "POST" }); me = null; go("/"); });
  $("#prof").onsubmit = (e) => { e.preventDefault(); run(async () => {
    await api("/me", { method: "PATCH", json: { brandName: $("#pName").value, slug: $("#pSlug").value, description: desc.value, accountType: type.value, whatsapp: readPhone(), published: $("#pPub").checked } });
    await again("Saved");
  }); };
  $("#mFile").onchange = (e) => run(async () => {
    const f = e.target.files[0]; if (!f) return;
    await uploadFile(f, { purpose: "music" }, (p) => ($("#mProg").textContent = `Uploading ${Math.round(p * 100)}%`));
    await again("Music saved");
  });
  if ($("#mDel")) $("#mDel").onclick = () => run(async () => { await api("/me/music", { method: "DELETE" }); await again("Music removed"); });
  $("#cat").onsubmit = (e) => { e.preventDefault(); run(async () => { await api("/sectors", { method: "POST", json: { name: $("#cName").value } }); await again("Category added"); }); };
  $$("[data-del]").forEach((b) => (b.onclick = () => run(async () => {
    if (!confirm("Remove this category? The work in it stays on your page.")) return;
    await api("/sectors/" + b.dataset.del, { method: "DELETE" }); await again("Category removed");
  })));
  $$(".work").forEach((row) => {
    $("[data-save]", row).onclick = () => run(async () => {
      const f = (n) => $(`[data-f=${n}]`, row);
      await api("/media/" + row.dataset.id, { method: "PATCH", json: { title: f("title").value, sectorId: f("sectorId").value, description: f("description").value, isPublic: f("isPublic").checked } });
      toast("Saved");
    });
    $("[data-remove]", row).onclick = () => run(async () => {
      if (!confirm("Delete this for good?")) return;
      await api("/media/" + row.dataset.id, { method: "DELETE" }); await again("Deleted");
    });
  });
}

run(async () => { await loadMe(); }).then(render);
