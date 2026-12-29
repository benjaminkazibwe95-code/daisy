import { neon } from "@neondatabase/serverless";
import { SCHEMA } from "./schema.js";

const PART_SIZE = 8 * 1024 * 1024;
const LIMITS = { image: 25 * 1024 * 1024, video: 500 * 1024 * 1024, music: 15 * 1024 * 1024 };
const DEFAULT_QUOTA = 1024 * 1024 * 1024; // per account; R2 free tier is 10 GB in total
const SESSION_DAYS = 30;
const MAX_WORDS = 25;
const REACTIONS = { "❤️": "love", "🔥": "fire", "👏": "clap", "😍": "wow" };
const EMOJI = Object.fromEntries(Object.entries(REACTIONS).map(([e, k]) => [k, e]));
const UUID = /^[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}$/;
const TYPES = {
  "image/jpeg": ["image", "jpg"], "image/png": ["image", "png"], "image/webp": ["image", "webp"],
  "image/gif": ["image", "gif"], "image/avif": ["image", "avif"],
  "video/mp4": ["video", "mp4"], "video/webm": ["video", "webm"], "video/quicktime": ["video", "mov"],
  "audio/mpeg": ["music", "mp3"], "audio/mp4": ["music", "m4a"], "audio/x-m4a": ["music", "m4a"],
  "audio/ogg": ["music", "ogg"], "audio/wav": ["music", "wav"], "audio/x-wav": ["music", "wav"],
};

class HttpError extends Error {
  constructor(status, message) { super(message); this.status = status; }
}
const fail = (status, message) => { throw new HttpError(status, message); };

const json = (data, status = 200, headers = {}) =>
  new Response(JSON.stringify(data), {
    status,
    headers: { "content-type": "application/json; charset=utf-8", "cache-control": "no-store", ...headers },
  });

let ready = null;
function migrate(sql) {
  ready ??= (async () => {
    const found = await sql`select to_regclass('public.app_throttle') is not null as done`; // the last table created
    if (!found[0].done) for (const s of SCHEMA) await sql.query(s);
  })()
    .catch((e) => { ready = null; throw e; });
  return ready;
}

const uid = () => crypto.randomUUID();
const secret = () => (crypto.randomUUID() + crypto.randomUUID()).replace(/-/g, "");
async function sha256(text) {
  const d = await crypto.subtle.digest("SHA-256", new TextEncoder().encode(text));
  return [...new Uint8Array(d)].map((b) => b.toString(16).padStart(2, "0")).join("");
}
const str = (v, max) => (typeof v === "string" ? v.trim().slice(0, max) : "");
const description = (v) => str(v, 300);
function brand(v) {
  const t = str(v, 30);
  if (t.length < 2) fail(400, "Your name or brand name needs 2 to 30 characters.");
  return t;
}
function brandDescription(v) {
  const t = str(v, 260);
  if (t && t.split(/\s+/).length > MAX_WORDS) fail(400, `Keep the description to ${MAX_WORDS} words or fewer.`);
  return t;
}
function phone(v) {
  const t = str(v, 24).replace(/[\s()-]/g, "");
  if (t && !/^\+[1-9]\d{9,14}$/.test(t)) fail(400, "Enter a valid WhatsApp number.");
  return t;
}
const slugify = (s) =>
  s.toLowerCase().normalize("NFKD").replace(/[\u0300-\u036f]/g, "").replace(/[^a-z0-9]+/g, "-").replace(/^-+|-+$/g, "").slice(0, 30).replace(/-+$/, "");

async function body(request) {
  try {
    const b = await request.json();
    if (b && typeof b === "object") return b;
  } catch {}
  fail(400, "The request could not be read.");
}

async function throttle(sql, request, name, limit, seconds) {
  const ip = request.headers.get("cf-connecting-ip") || "local";
  const bucket = await sha256(name + "|" + ip);
  const rows = await sql`
    insert into public.app_throttle (bucket, hits, window_start) values (${bucket}, 1, now())
    on conflict (bucket) do update set
      hits = case when public.app_throttle.window_start < now() - make_interval(secs => ${seconds}) then 1 else public.app_throttle.hits + 1 end,
      window_start = case when public.app_throttle.window_start < now() - make_interval(secs => ${seconds}) then now() else public.app_throttle.window_start end
    returning hits`;
  if (rows[0].hits > limit) fail(429, "Too many attempts. Please wait a few minutes and try again.");
}

/* ---------- sign-in (Neon Auth checks the password; we hold the session) ---------- */

async function neonAuth(env, origin, path, payload) {
  if (!env.NEON_AUTH_URL) fail(503, "Sign-in is not set up yet: NEON_AUTH_URL is missing in Cloudflare.");
  const res = await fetch(env.NEON_AUTH_URL.replace(/\/+$/, "") + path, {
    method: "POST",
    headers: { "content-type": "application/json", origin },
    body: JSON.stringify(payload),
  });
  const data = await res.json().catch(() => ({}));
  if (!res.ok) {
    const code = String(data.code || "");
    if (code.includes("ORIGIN")) fail(503, `Sign-in is not set up yet: add ${origin} to the trusted domains in Neon Auth.`);
    if (code.includes("ALREADY_EXISTS")) fail(409, "That email already has an account. Please sign in.");
    if (code === "EMAIL_NOT_VERIFIED") fail(403, "Please verify your email first, then sign in.");
    if (res.status === 429) fail(429, "Too many attempts. Please wait a few minutes.");
    if (path.startsWith("/sign-in") && res.status < 500) fail(401, "Wrong email or password.");
    if (res.status < 500 && data.message) fail(400, data.message);
    fail(502, "The sign-in service did not respond. Please try again.");
  }
  return data;
}

function cookie(value, maxAge) {
  return `kz_session=${value}; Path=/; HttpOnly; Secure; SameSite=Lax; Max-Age=${maxAge}`;
}
const readToken = (request) => /(?:^|;\s*)kz_session=([a-f0-9]{64})/.exec(request.headers.get("cookie") || "")?.[1];

/* the app's names for a row of public.profiles */
const profile = (r) => r && { ...r, id: r.user_id, whatsapp: r.whatsapp_number ? "+" + r.whatsapp_number : "" };

async function currentUser(sql, request) {
  const token = readToken(request);
  if (!token) return null;
  const rows = await sql`
    select u.* from public.app_sessions s join public.profiles u on u.user_id = s.user_id
    where s.token_hash = ${await sha256(token)} and s.expires_at > now()`;
  return profile(rows[0]) || null;
}

async function createProfile(sql, { id, email, brandName, accountType, whatsapp }) {
  let base = slugify(brandName);
  if (base.length < 3) base = base ? `${base}-studio` : "studio";
  for (let i = 0; i < 6; i++) {
    const slug = i ? `${base.slice(0, 25).replace(/-+$/, "")}-${secret().slice(0, 4)}` : base;
    const rows = await sql`
      insert into public.profiles (user_id, account_type, brand_name, slug, whatsapp_number)
      values (${id}, ${accountType}, ${brandName}, ${slug}, ${whatsapp.slice(1) || null})
      on conflict do nothing returning *`;
    if (rows[0]) {
      for (const [n, name] of ["Photography", "Film", "Portraits", "Design"].entries()) {
        await sql`insert into public.sectors (id, owner_id, name, sort_order) values (${uid()}, ${id}, ${name}, ${n}) on conflict do nothing`;
      }
      return profile(rows[0]);
    }
    const mine = await sql`select * from public.profiles where user_id = ${id}`;
    if (mine[0]) return profile(mine[0]);
  }
  fail(500, "Could not create your page. Please try again.");
}

/* ---------- shapes sent to the browser ---------- */

const meOut = (u, used, quota) => ({
  accountType: u.account_type, brandName: u.brand_name, slug: u.slug,
  description: u.description, whatsapp: u.whatsapp, published: u.published,
  music: u.music_key ? `/a/${u.slug}?v=${u.music_key.slice(-12)}` : null,
  used, quota,
});
const mediaOut = (m, reactions = {}) => ({
  id: m.id, kind: m.kind, url: `/m/${m.id}`, title: m.title, description: m.description,
  sectorId: m.sector_id, isPublic: !m.is_hidden, size: Number(m.size), reactions,
});

async function reactionMap(sql, userId) {
  const rows = await sql`
    select r.work_id, r.kind, r.total from public.reactions r
    join public.works w on w.id = r.work_id where w.owner_id = ${userId}`;
  const out = {};
  for (const r of rows) (out[r.work_id] ??= {})[EMOJI[r.kind]] = Number(r.total);
  return out;
}

async function usedBytes(sql, userId) {
  const rows = await sql`
    select (coalesce((select sum(size) from public.works where owner_id = ${userId}), 0)
          + coalesce((select sum(size) from public.app_uploads where user_id = ${userId}), 0)
          + coalesce((select music_size from public.profiles where user_id = ${userId}), 0))::bigint as used`;
  return Number(rows[0].used);
}

/* ---------- uploads (resumable parts, original bytes, never re-encoded) ---------- */

function looksRight(mime, bytes) {
  const b = new Uint8Array(bytes.slice(0, 16));
  const at = (i, s) => [...s].every((c, k) => b[i + k] === c.charCodeAt(0));
  switch (mime) {
    case "image/jpeg": return b[0] === 0xff && b[1] === 0xd8 && b[2] === 0xff;
    case "image/png": return b[0] === 0x89 && at(1, "PNG");
    case "image/gif": return at(0, "GIF8");
    case "image/webp": return at(0, "RIFF") && at(8, "WEBP");
    case "audio/wav": case "audio/x-wav": return at(0, "RIFF") && at(8, "WAVE");
    case "image/avif": case "video/mp4": case "audio/mp4": case "audio/x-m4a": return at(4, "ftyp");
    case "video/quicktime": return at(4, "ftyp") || at(4, "moov") || at(4, "wide") || at(4, "mdat");
    case "video/webm": return b[0] === 0x1a && b[1] === 0x45 && b[2] === 0xdf && b[3] === 0xa3;
    case "audio/ogg": return at(0, "OggS");
    case "audio/mpeg": return at(0, "ID3") || (b[0] === 0xff && (b[1] & 0xe0) === 0xe0);
    default: return false;
  }
}

async function abortUpload(sql, env, up) {
  try { await env.MEDIA.resumeMultipartUpload(up.r2_key, up.r2_upload_id).abort(); } catch {}
  await sql`delete from public.app_uploads where id = ${up.id}`;
}

async function ownSector(sql, user, id) {
  const rows = UUID.test(id) ? await sql`select id from public.sectors where id = ${id} and owner_id = ${user.id}` : [];
  return rows[0]?.id || fail(400, "Choose a category.");
}

async function startUpload(sql, env, user, b) {
  const type = TYPES[b.mime];
  if (!type) fail(415, "Use a JPG, PNG, WebP, GIF or AVIF photo, an MP4, MOV or WebM video, or MP3, M4A, OGG or WAV music.");
  const [kind, ext] = type;
  const purpose = b.purpose === "music" ? "music" : "work";
  if ((purpose === "music") !== (kind === "music")) fail(415, purpose === "music" ? "Choose an audio file." : "Choose a photo or a video.");
  const size = Number(b.size);
  if (!Number.isInteger(size) || size <= 0) fail(400, "That file is empty.");
  if (size > LIMITS[kind]) fail(413, `That file is too large. The limit is ${LIMITS[kind] / 1048576} MB.`);

  const stale = await sql`select * from public.app_uploads where user_id = ${user.id} and created_at < now() - interval '1 day'`;
  for (const up of stale) await abortUpload(sql, env, up);
  const quota = Number(env.QUOTA_BYTES) || DEFAULT_QUOTA;
  if ((await usedBytes(sql, user.id)) + size > quota) fail(413, "You have used all your storage space. Delete some work to add more.");

  let sectorId = null;
  if (purpose === "work" && b.sectorId) sectorId = await ownSector(sql, user, b.sectorId);
  const meta = { kind, sectorId, title: str(b.title, 80), description: description(b.description), isPublic: b.isPublic !== false };
  const id = uid();
  const key = `u/${await sha256(user.id).then((h) => h.slice(0, 24))}/${purpose}/${id}.${ext}`;
  const mp = await env.MEDIA.createMultipartUpload(key, { httpMetadata: { contentType: b.mime } });
  await sql`insert into public.app_uploads (id, user_id, r2_key, r2_upload_id, purpose, mime, size, meta)
    values (${id}, ${user.id}, ${key}, ${mp.uploadId}, ${purpose}, ${b.mime}, ${size}, ${JSON.stringify(meta)})`;
  return { id, partSize: PART_SIZE, parts: Math.ceil(size / PART_SIZE) };
}

async function ownUpload(sql, user, id) {
  const rows = await sql`select * from public.app_uploads where id = ${id} and user_id = ${user.id}`;
  return rows[0] || fail(404, "That upload has expired. Please start again.");
}

async function uploadPart(sql, env, user, request, id, n) {
  const up = await ownUpload(sql, user, id);
  const size = Number(up.size);
  const count = Math.ceil(size / PART_SIZE);
  if (n < 1 || n > count) fail(400, "Unexpected file part.");
  const expected = n < count ? PART_SIZE : size - PART_SIZE * (count - 1);
  if (Number(request.headers.get("content-length") || 0) > expected) fail(400, "Unexpected file part.");
  const bytes = await request.arrayBuffer();
  if (bytes.byteLength !== expected) fail(400, "Part of the file was lost on the way. Please try again.");
  if (n === 1 && !looksRight(up.mime, bytes)) {
    await abortUpload(sql, env, up);
    fail(415, "That file does not match its type. It may be damaged or renamed.");
  }
  const part = await env.MEDIA.resumeMultipartUpload(up.r2_key, up.r2_upload_id).uploadPart(n, bytes);
  await sql`insert into public.app_upload_parts (upload_id, part_number, etag) values (${id}, ${n}, ${part.etag})
    on conflict (upload_id, part_number) do update set etag = excluded.etag`;
}

async function completeUpload(sql, env, user, id) {
  const up = await ownUpload(sql, user, id);
  const rows = await sql`select part_number, etag from public.app_upload_parts where upload_id = ${id} order by part_number`;
  if (rows.length !== Math.ceil(Number(up.size) / PART_SIZE)) fail(400, "The upload is not finished yet.");
  await env.MEDIA.resumeMultipartUpload(up.r2_key, up.r2_upload_id)
    .complete(rows.map((r) => ({ partNumber: r.part_number, etag: r.etag })));
  const meta = JSON.parse(up.meta);
  let item = null;
  if (up.purpose === "music") {
    if (user.music_key) await env.MEDIA.delete(user.music_key);
    await sql`update public.profiles set music_key = ${up.r2_key}, music_size = ${up.size} where user_id = ${user.id}`;
  } else {
    const added = await sql`
      insert into public.works (id, owner_id, sector_id, kind, original_key, mime, size, title, description, is_hidden)
      values (${id}, ${user.id}, ${meta.sectorId}, ${meta.kind}, ${up.r2_key}, ${up.mime}, ${up.size},
              ${meta.title}, ${meta.description}, ${!meta.isPublic}) returning *`;
    item = mediaOut(added[0]);
  }
  await sql`delete from public.app_uploads where id = ${id}`;
  return { ok: true, item };
}

/* ---------- serving files from the private bucket ---------- */

async function serveObject(request, env, key, cache) {
  const object = await env.MEDIA.get(key, { range: request.headers, onlyIf: request.headers });
  if (!object) return new Response("Not found", { status: 404 });
  const headers = new Headers();
  object.writeHttpMetadata(headers);
  headers.set("etag", object.httpEtag);
  headers.set("accept-ranges", "bytes");
  headers.set("cache-control", cache);
  headers.set("x-content-type-options", "nosniff");
  headers.set("content-security-policy", "default-src 'none'; sandbox");
  if (!("body" in object) || !object.body) return new Response(null, { status: 304, headers });
  let status = 200;
  const r = object.range;
  if (r && request.headers.has("range")) {
    let offset = r.offset ?? 0;
    let length = r.length ?? object.size - offset;
    if (r.suffix !== undefined) {
      length = Math.min(r.suffix, object.size);
      offset = object.size - length;
    }
    headers.set("content-range", `bytes ${offset}-${offset + length - 1}/${object.size}`);
    headers.set("content-length", String(length));
    status = 206;
  } else {
    headers.set("content-length", String(object.size));
  }
  return new Response(object.body, { status, headers });
}

async function visibleMedia(sql, request, id) {
  const rows = await sql`
    select w.*, p.published from public.works w join public.profiles p on p.user_id = w.owner_id where w.id = ${id}`;
  const m = rows[0];
  if (!m) return null;
  if (!m.is_hidden && m.published) return { ...m, open: true };
  const user = await currentUser(sql, request);
  return user && user.id === m.owner_id ? { ...m, open: false } : null;
}

/* ---------- routes ---------- */

async function api(request, env, url, sql) {
  const path = url.pathname.slice(4);
  const method = request.method;
  if (method !== "GET" && method !== "HEAD" && request.headers.get("origin") !== url.origin) {
    fail(403, "This request was blocked for your safety.");
  }
  let m;

  if (path === "/auth/signup" && method === "POST") {
    await throttle(sql, request, "signup", 8, 3600);
    const b = await body(request);
    const email = str(b.email, 200).toLowerCase();
    const password = typeof b.password === "string" ? b.password : "";
    const accountType = b.accountType;
    if (!/^[^\s@]+@[^\s@]+\.[^\s@]+$/.test(email)) fail(400, "Enter a valid email address.");
    if (password.length < 8 || password.length > 128) fail(400, "Your password needs at least 8 characters.");
    const brandName = brand(b.brandName);
    if (accountType !== "personal" && accountType !== "business") fail(400, "Choose personal or business.");
    const whatsapp = accountType === "business" ? phone(b.whatsapp) : "";
    const data = await neonAuth(env, url.origin, "/sign-up/email", { email, password, name: brandName });
    if (!data.user?.id) fail(502, "The sign-in service sent an unexpected reply.");
    await createProfile(sql, { id: data.user.id, email, brandName, accountType, whatsapp });
    return json({ ok: true }); // deliberately no session: the person signs in next
  }

  if (path === "/auth/login" && method === "POST") {
    await throttle(sql, request, "login", 12, 600);
    const b = await body(request);
    const email = str(b.email, 200).toLowerCase();
    const data = await neonAuth(env, url.origin, "/sign-in/email", { email, password: String(b.password || "") });
    if (!data.user?.id) fail(502, "The sign-in service sent an unexpected reply.");
    const existing = await sql`select * from public.profiles where user_id = ${data.user.id}`;
    const user = profile(existing[0]) || (await createProfile(sql, {
      id: data.user.id, email, brandName: [data.user.name, email.split("@")[0], "My studio"].map((n) => str(n, 30)).find((n) => n.length >= 2), accountType: "personal", whatsapp: "",
    }));
    const token = secret();
    await sql`delete from public.app_sessions where expires_at < now()`;
    await sql`insert into public.app_sessions (token_hash, user_id, expires_at)
      values (${await sha256(token)}, ${user.id}, now() + make_interval(days => ${SESSION_DAYS}))`;
    return json({ ok: true, slug: user.slug }, 200, { "set-cookie": cookie(token, SESSION_DAYS * 86400) });
  }

  if (path === "/auth/logout" && method === "POST") {
    const token = readToken(request);
    if (token) await sql`delete from public.app_sessions where token_hash = ${await sha256(token)}`;
    return json({ ok: true }, 200, { "set-cookie": cookie("", 0) });
  }

  if (path === "/discover" && method === "GET") {
    const q = "%" + str(url.searchParams.get("q"), 60).replace(/[\\%_]/g, "\\$&") + "%";
    const skip = str(url.searchParams.get("exclude"), 60);
    const rows = await sql`
      select u.slug, u.brand_name, u.description, c.id as cover, c.kind as cover_kind
      from public.profiles u
      join lateral (select id, kind from public.works where owner_id = u.user_id and not is_hidden
                    order by (kind = 'image') desc, created_at desc limit 1) c on true
      where u.published and u.slug <> ${skip} and (u.brand_name ilike ${q} or u.description ilike ${q})
      order by u.created_at desc limit 12`;
    return json({ studios: rows.map((r) => ({ slug: r.slug, brandName: r.brand_name, description: r.description, cover: `/m/${r.cover}`, coverKind: r.cover_kind })) });
  }

  if ((m = /^\/pages\/([a-z0-9-]{1,60})$/.exec(path)) && method === "GET") {
    const owner = profile((await sql`select * from public.profiles where slug = ${m[1]}`)[0]);
    const user = await currentUser(sql, request);
    const mine = !!owner && user?.id === owner.id;
    if (!owner || (!owner.published && !mine)) fail(404, "This page is not available.");
    const media = await sql`select * from public.works where owner_id = ${owner.id} and (not is_hidden or ${mine}) order by created_at desc`;
    const sectors = await sql`select id, name from public.sectors where owner_id = ${owner.id} order by sort_order, created_at`;
    const counts = await reactionMap(sql, owner.id);
    return json({
      owner: {
        slug: owner.slug, brandName: owner.brand_name, description: owner.description,
        whatsapp: owner.account_type === "business" && owner.whatsapp ? owner.whatsapp : null,
        music: owner.music_key ? `/a/${owner.slug}?v=${owner.music_key.slice(-12)}` : null,
        published: owner.published,
      },
      mine, sectors, media: media.map((x) => mediaOut(x, counts[x.id])),
    });
  }

  if ((m = /^\/media\/([a-f0-9-]{36})\/(react|reactions)$/.exec(path))) {
    const item = await visibleMedia(sql, request, m[1]);
    if (!item) fail(404, "That work is no longer available.");
    if (m[2] === "react" && method === "POST") {
      const { emoji } = await body(request);
      if (!Object.hasOwn(REACTIONS, emoji)) fail(400, "Unknown reaction.");
      await throttle(sql, request, "react", 40, 60);
      await sql`insert into public.reactions (work_id, kind, total) values (${item.id}, ${REACTIONS[emoji]}, 1)
        on conflict (work_id, kind) do update set total = public.reactions.total + 1`;
    }
    const rows = await sql`select kind, total from public.reactions where work_id = ${item.id}`;
    return json({ reactions: Object.fromEntries(rows.map((r) => [EMOJI[r.kind], Number(r.total)])) });
  }

  /* everything below needs a signed-in owner */
  const user = await currentUser(sql, request);
  if (path === "/me" && method === "GET") {
    if (!user) return json({ user: null });
    return json({ user: meOut(user, await usedBytes(sql, user.id), Number(env.QUOTA_BYTES) || DEFAULT_QUOTA) });
  }
  if (!user) fail(401, "Please sign in to continue.");

  if (path === "/me" && method === "PATCH") {
    const b = await body(request);
    const brandName = b.brandName === undefined ? user.brand_name : brand(b.brandName);
    const slug = b.slug === undefined ? user.slug : slugify(str(b.slug, 30));
    if (slug.length < 3) fail(400, "Your link needs at least 3 letters or numbers.");
    const taken = await sql`select 1 from public.profiles where slug = ${slug} and user_id <> ${user.id}`;
    if (taken[0]) fail(409, "That link is already taken. Try another.");
    const accountType = ["personal", "business"].includes(b.accountType) ? b.accountType : user.account_type;
    await sql`update public.profiles set brand_name = ${brandName}, slug = ${slug},
      description = ${b.description === undefined ? user.description : brandDescription(b.description)},
      whatsapp_number = ${(b.whatsapp === undefined ? user.whatsapp : phone(b.whatsapp)).slice(1) || null},
      account_type = ${accountType},
      published = ${b.published === undefined ? user.published : !!b.published}
      where user_id = ${user.id}`;
    return json({ ok: true, slug });
  }

  if (path === "/me/music" && method === "DELETE") {
    if (user.music_key) await env.MEDIA.delete(user.music_key);
    await sql`update public.profiles set music_key = null, music_size = 0 where user_id = ${user.id}`;
    return json({ ok: true });
  }

  if (path === "/sectors" && method === "POST") {
    const name = str((await body(request)).name, 24);
    if (!name) fail(400, "Name the category.");
    const n = await sql`select count(*)::int as n from public.sectors where owner_id = ${user.id}`;
    if (n[0].n >= 30) fail(400, "You can have up to 30 categories.");
    const rows = await sql`insert into public.sectors (id, owner_id, name, sort_order) values (${uid()}, ${user.id}, ${name}, ${n[0].n})
      on conflict (owner_id, name) do update set name = excluded.name returning id, name`;
    return json({ sector: rows[0] });
  }

  if ((m = /^\/sectors\/([a-f0-9-]{36})$/.exec(path)) && method === "DELETE") {
    await sql`delete from public.sectors where id = ${m[1]} and owner_id = ${user.id}`;
    return json({ ok: true }); // work in it stays, without a category
  }

  if ((m = /^\/media\/([a-f0-9-]{36})$/.exec(path))) {
    const item = (await sql`select * from public.works where id = ${m[1]} and owner_id = ${user.id}`)[0];
    if (!item) fail(404, "That work was not found.");
    if (method === "DELETE") {
      await env.MEDIA.delete(item.original_key);
      await sql`delete from public.works where id = ${item.id}`;
      return json({ ok: true });
    }
    if (method === "PATCH") {
      const b = await body(request);
      let sectorId = item.sector_id;
      if (b.sectorId !== undefined) sectorId = b.sectorId ? await ownSector(sql, user, b.sectorId) : null;
      await sql`update public.works set sector_id = ${sectorId},
        title = ${b.title === undefined ? item.title : str(b.title, 80)},
        description = ${b.description === undefined ? item.description : description(b.description)},
        is_hidden = ${b.isPublic === undefined ? item.is_hidden : !b.isPublic}
        where id = ${item.id}`;
      return json({ ok: true });
    }
  }

  if (path === "/uploads" && method === "POST") return json(await startUpload(sql, env, user, await body(request)));
  if ((m = /^\/uploads\/([a-f0-9-]{36})\/parts\/(\d{1,4})$/.exec(path)) && method === "PUT") {
    await uploadPart(sql, env, user, request, m[1], Number(m[2]));
    return json({ ok: true });
  }
  if ((m = /^\/uploads\/([a-f0-9-]{36})\/complete$/.exec(path)) && method === "POST") {
    return json(await completeUpload(sql, env, user, m[1]));
  }
  if ((m = /^\/uploads\/([a-f0-9-]{36})$/.exec(path)) && method === "DELETE") {
    await abortUpload(sql, env, await ownUpload(sql, user, m[1]));
    return json({ ok: true });
  }
  fail(404, "Not found");
}

async function health(env, sql) {
  const out = { app: "studio.kazi", ok: false, database: { ok: false }, storage: { ok: false }, signIn: { ok: !!env.NEON_AUTH_URL } };
  if (!env.NEON_AUTH_URL) out.signIn.note = "Add the NEON_AUTH_URL secret";
  if (!sql) out.database.note = "DATABASE_URL is not set yet";
  else {
    try {
      await migrate(sql);
      const rows = await sql`select count(*)::int as tables from information_schema.tables where table_schema = 'public'`;
      const odd = await sql`
        select table_name || '.' || column_name as col from information_schema.columns
        where table_schema = 'public' and is_nullable = 'NO' and column_default is null
          and ((table_name = 'profiles' and column_name not in ('user_id','slug','brand_name'))
            or (table_name = 'sectors' and column_name not in ('owner_id','name'))
            or (table_name = 'works' and column_name not in ('owner_id','kind','original_key'))
            or (table_name = 'reactions' and column_name not in ('work_id','kind')))`;
      out.database = { ok: !odd.length, public_tables: rows[0].tables };
      if (odd.length) out.database.note = "Extra required columns: " + odd.map((o) => o.col).join(", ");
    } catch { out.database.note = "Could not reach the database"; }
  }
  try {
    await env.MEDIA.list({ limit: 1 });
    out.storage.ok = true;
  } catch { out.storage.note = "Could not reach R2 storage"; }
  out.ok = out.database.ok && out.storage.ok && out.signIn.ok;
  return json(out);
}

const escapeHtml = (s) => s.replace(/[&<>"']/g, (c) => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;" })[c]);

// Every page address loads the same app; shared pages also get a link preview for WhatsApp.
async function page(request, env, url, sql) {
  const res = await env.ASSETS.fetch(new Request(new URL("/", url), { headers: { accept: "text/html" } }));
  let html = await res.text();
  const slug = /^\/s\/([a-z0-9-]{1,60})\/?$/.exec(url.pathname)?.[1];
  if (slug && sql) {
    try {
      await migrate(sql);
      const o = (await sql`select user_id as id, brand_name, description from public.profiles where slug = ${slug} and published`)[0];
      if (o) {
        const cover = (await sql`select id from public.works where owner_id = ${o.id} and not is_hidden and kind = 'image' order by created_at desc limit 1`)[0];
        const title = escapeHtml(`${o.brand_name} · studio.kazi`);
        const desc = escapeHtml(o.description || "Your brand, your soul.");
        const tags = `<meta property="og:title" content="${title}"><meta property="og:description" content="${desc}">` +
          (cover ? `<meta property="og:image" content="${url.origin}/m/${cover.id}">` : "");
        html = html.replace(/<title>.*?<\/title>/, () => `<title>${title}</title>${tags}`);
      }
    } catch {}
  }
  return new Response(html, {
    headers: {
      "content-type": "text/html; charset=utf-8", "cache-control": "no-cache",
      "x-content-type-options": "nosniff", "x-frame-options": "DENY", "referrer-policy": "strict-origin-when-cross-origin",
    },
  });
}

export default {
  async fetch(request, env) {
    const url = new URL(request.url);
    const sql = env.DATABASE_URL ? neon(env.DATABASE_URL) : null;
    try {
      if (url.pathname === "/api/health") return await health(env, sql);

      if (url.pathname.startsWith("/api/") || url.pathname.startsWith("/m/") || url.pathname.startsWith("/a/")) {
        if (!sql) fail(503, "The database is not connected yet.");
        await migrate(sql);
        if (url.pathname.startsWith("/api/")) return await api(request, env, url, sql);
        let m;
        if ((m = /^\/m\/([a-f0-9-]{36})$/.exec(url.pathname))) {
          const item = await visibleMedia(sql, request, m[1]);
          if (!item) return new Response("Not found", { status: 404 });
          return serveObject(request, env, item.original_key, item.open ? "public, max-age=300" : "private, no-store");
        }
        if ((m = /^\/a\/([a-z0-9-]{1,60})$/.exec(url.pathname))) {
          const o = (await sql`select user_id as id, music_key, published from public.profiles where slug = ${m[1]}`)[0];
          if (!o?.music_key || (!o.published && (await currentUser(sql, request))?.id !== o.id)) {
            return new Response("Not found", { status: 404 });
          }
          return serveObject(request, env, o.music_key, "private, max-age=300");
        }
        return new Response("Not found", { status: 404 });
      }

      if (url.pathname === "/" || url.pathname === "/me" || url.pathname.startsWith("/s/")) {
        return await page(request, env, url, sql);
      }
      return env.ASSETS.fetch(request);
    } catch (e) {
      if (e instanceof HttpError) return json({ error: e.message }, e.status);
      console.error(e);
      return json({ error: "Something went wrong on our side. Please try again." }, 500);
    }
  },
};
