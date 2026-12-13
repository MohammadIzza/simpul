/* global maplibregl, pmtiles, basemaps */
// SIMPUL — antarmuka peta. Semua aset dan data disajikan dari origin sendiri (offline, CSP connect-src 'self').

const ORIGIN = window.location.origin;
const BASEMAP_FLAVORS = ["light", "dark"];
const BASEMAP_SWITCH_ZOOM = 8.5;
const BASEMAP_BG = { light: "#eef0f3", dark: "#1f2933" };

const LABEL_JENIS = {
  rumah_sakit: "Rumah sakit",
  puskesmas: "Puskesmas",
  klinik: "Klinik",
  sekolah: "Sekolah",
  titik_kumpul: "Titik kumpul",
  shelter: "Shelter",
  kantor_pemerintah: "Kantor pemerintah",
};
const WARNA_JENIS = {
  rumah_sakit: "#dc2626",
  puskesmas: "#3b82f6",
  klinik: "#06b6d4",
  sekolah: "#a855f7",
  titik_kumpul: "#22c55e",
  shelter: "#16a34a",
  kantor_pemerintah: "#737373",
};
const LABEL_BOBOT = {
  pop: "Penduduk terisolasi",
  faskes: "Fasilitas terputus",
  bahaya: "Paparan bahaya",
  detour: "Tambahan waktu tempuh",
  jembatan: "Jembatan",
};
const BOBOT_CADANGAN = { pop: 0.35, faskes: 0.2, bahaya: 0.2, detour: 0.15, jembatan: 0.1 };

const LAPISAN = [
  { id: "zona", label: "Radius rekomendasi MAGMA", sw: "sw-zone", layers: ["zona-fill", "zona-line"] },
  { id: "ruas", label: "Ruas jalan (skor)", sw: "sw-ruas", layers: ["ruas-casing", "ruas-line"] },
  { id: "desa", label: "Batas desa", sw: "sw-desa", layers: ["desa-fill", "desa-line", "desa-label"] },
  { id: "fasilitas", label: "Fasilitas", sw: "sw-fas", layers: ["fasilitas-circle"] },
  { id: "gunung", label: "Gunung api (MAGMA)", sw: "sw-gunung", layers: ["gunung-circle", "gunung-label"] },
];

const state = {
  map: null,
  meta: null,
  adaBasemap: false,
  basemap: "light",
  aoi: null, // kode AOI aktif; null = semua
  jenis: new Set(),
  bobot: { ...BOBOT_CADANGAN },
  prioritas: [],
  ruasAktif: null,
  desaAktif: null,
  versiTile: "0",
};

/* ===================== util ===================== */
const $ = (id) => document.getElementById(id);
const nf = new Intl.NumberFormat("id-ID");
const fmt = (v, d = 0) =>
  v === null || v === undefined || Number.isNaN(v)
    ? "–"
    : new Intl.NumberFormat("id-ID", { maximumFractionDigits: d, minimumFractionDigits: 0 }).format(v);
const fmtMenit = (s) => (s === null || s === undefined ? "–" : `${fmt(s / 60, s < 600 ? 1 : 0)} mnt`);
const fmtWaktu = (t) => {
  if (!t) return "–";
  const d = new Date(t);
  return Number.isNaN(d.getTime())
    ? String(t)
    : d.toLocaleString("id-ID", { day: "numeric", month: "short", year: "numeric", hour: "2-digit", minute: "2-digit" });
};
const esc = (s) =>
  String(s ?? "").replace(/[&<>"']/g, (c) => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;" })[c]);
const LABEL_HIGHWAY = {
  motorway: "Jalan tol", trunk: "Jalan arteri", primary: "Jalan primer", secondary: "Jalan sekunder",
  tertiary: "Jalan tersier", unclassified: "Jalan desa", residential: "Jalan lingkungan",
  living_street: "Jalan lingkungan", track: "Jalan tanah", service: "Jalan akses",
};
const jenisJalan = (h) => LABEL_HIGHWAY[String(h || "").replace(/_link$/, "")] || "Jalan";
// Ruas tak bernama di OSM diberi label jenis jalan + desa lokasinya
const namaRuas = (r) =>
  r?.nama || `${r?.is_jembatan ? "Jembatan" : jenisJalan(r?.highway)}${r?.desa ? ` di ${r.desa}` : " tanpa nama"}`;

class GalatApi extends Error {
  constructor(status, kode, detail) {
    super(detail || kode || `HTTP ${status}`);
    this.status = status;
    this.kode = kode;
  }
}

async function api(path, opts = {}) {
  const res = await fetch(path, {
    ...opts,
    headers: { Accept: "application/json", ...(opts.body ? { "Content-Type": "application/json" } : {}), ...(opts.headers || {}) },
  });
  let body = null;
  try {
    body = await res.json();
  } catch {
    /* tanpa badan JSON */
  }
  if (!res.ok) throw new GalatApi(res.status, body?.error, body?.detail);
  return body;
}

function sibuk(teks) {
  $("map-busy").classList.toggle("hidden", !teks);
  if (teks) $("map-busy-text").textContent = teks;
}

function kelasLevel(status) {
  const s = String(status || "").toLowerCase();
  if (s.includes("awas") || s.includes("iv")) return "lv4";
  if (s.includes("siaga") || s.includes("iii")) return "lv3";
  if (s.includes("waspada") || s.includes("ii")) return "lv2";
  if (s.includes("normal") || s.includes("level i")) return "lv1";
  return "";
}

/* ===================== basemap lokal ===================== */
async function cekPmtiles() {
  try {
    const res = await fetch("/basemap/aoi.pmtiles", { method: "HEAD" });
    state.adaBasemap = res.ok;
  } catch {
    state.adaBasemap = false;
  }
}

function lapisanBasemap() {
  if (!state.adaBasemap || typeof basemaps === "undefined") return [];
  const out = [];
  for (const flavor of BASEMAP_FLAVORS) {
    const vis = flavor === state.basemap ? "visible" : "none";
    for (const [src, minz] of [
      ["pm_indonesia", 0],
      ["pm_aoi", BASEMAP_SWITCH_ZOOM],
    ]) {
      for (const l of basemaps.layers(src, basemaps.namedFlavor(flavor), { lang: "id" })) {
        if (l.type === "background") continue;
        // Label dari arsip Indonesia hanya di zoom rendah agar tidak dobel dengan arsip AOI
        const atas = src === "pm_indonesia" && l.type === "symbol" ? BASEMAP_SWITCH_ZOOM : 24;
        const lo = Math.max(l.minzoom ?? 0, minz);
        const hi = Math.min(l.maxzoom ?? 24, atas);
        if (lo >= hi) continue;
        out.push({ ...l, id: `bm-${flavor}-${src}-${l.id}`, minzoom: lo, maxzoom: hi, layout: { ...(l.layout || {}), visibility: vis } });
      }
    }
  }
  return out;
}

function setBasemap(mode) {
  if (!BASEMAP_FLAVORS.includes(mode)) return;
  state.basemap = mode;
  document.querySelectorAll("[data-basemap]").forEach((b) => b.classList.toggle("active", b.dataset.basemap === mode));
  const map = state.map;
  if (!map || !map.isStyleLoaded()) return;
  map.setPaintProperty("background", "background-color", BASEMAP_BG[mode]);
  for (const layer of map.getStyle().layers) {
    const m = /^bm-(dark|light)-/.exec(layer.id);
    if (m) map.setLayoutProperty(layer.id, "visibility", m[1] === mode ? "visible" : "none");
  }
  map.setSprite(`${ORIGIN}/vendor/sprites/${mode}`);
  const halo = mode === "dark" ? "#111111" : "#ffffff";
  const teks = mode === "dark" ? "#f5f5f5" : "#111111";
  for (const id of ["gunung-label", "desa-label"]) {
    map.setPaintProperty(id, "text-halo-color", halo);
    map.setPaintProperty(id, "text-color", teks);
  }
}

/* ===================== gaya peta ===================== */
function urlTile(layer) {
  return `${ORIGIN}/tiles/${layer}/{z}/{x}/{y}.pbf?v=${state.versiTile}`;
}

const KOSONG = { type: "FeatureCollection", features: [] };

function gayaPeta() {
  const sources = {
    ruas: { type: "vector", tiles: [urlTile("ruas")], minzoom: 8, maxzoom: 15 },
    desa: { type: "vector", tiles: [urlTile("desa")], minzoom: 8, maxzoom: 15 },
    zona: { type: "vector", tiles: [urlTile("zona")], minzoom: 5, maxzoom: 14 },
    fasilitas: { type: "vector", tiles: [urlTile("fasilitas")], minzoom: 9, maxzoom: 15 },
    gunung: { type: "vector", tiles: [urlTile("gunung")], minzoom: 3, maxzoom: 12 },
    "sim-sisi": { type: "geojson", data: KOSONG },
    "sim-desa": { type: "geojson", data: KOSONG },
    "sim-putus": { type: "geojson", data: KOSONG },
    "pilih-desa": { type: "geojson", data: KOSONG },
  };
  if (state.adaBasemap) {
    sources.pm_indonesia = {
      type: "vector",
      url: `pmtiles://${ORIGIN}/basemap/indonesia.pmtiles`,
      attribution: '&copy; <a href="https://www.openstreetmap.org/copyright">OpenStreetMap</a> &middot; Protomaps',
    };
    sources.pm_aoi = { type: "vector", url: `pmtiles://${ORIGIN}/basemap/aoi.pmtiles` };
  }
  const skorWarna = ["interpolate", ["linear"], ["get", "skor"], 0, "#a3a3a3", 0.25, "#fbbf24", 0.5, "#f97316", 0.75, "#dc2626", 1, "#7f1d1d"];
  const layers = [
    { id: "background", type: "background", paint: { "background-color": BASEMAP_BG[state.basemap] } },
    ...lapisanBasemap(),
    { id: "zona-fill", type: "fill", source: "zona", "source-layer": "zona", paint: { "fill-color": "#f43f5e", "fill-opacity": 0.08 } },
    { id: "zona-line", type: "line", source: "zona", "source-layer": "zona", paint: { "line-color": "#f43f5e", "line-width": 1.4, "line-dasharray": [3, 2] } },
    { id: "desa-fill", type: "fill", source: "desa", "source-layer": "desa", paint: { "fill-color": "#000", "fill-opacity": 0 } },
    { id: "desa-line", type: "line", source: "desa", "source-layer": "desa", paint: { "line-color": "#737373", "line-width": ["interpolate", ["linear"], ["zoom"], 9, 0.3, 14, 1], "line-opacity": 0.6 } },
    { id: "sim-desa-fill", type: "fill", source: "sim-desa", paint: { "fill-color": ["match", ["get", "status"], "penuh", "#dc2626", "#f97316"], "fill-opacity": 0.14 } },
    { id: "sim-desa-line", type: "line", source: "sim-desa", paint: { "line-color": ["match", ["get", "status"], "penuh", "#dc2626", "#f97316"], "line-width": 1.5 } },
    { id: "pilih-desa-line", type: "line", source: "pilih-desa", paint: { "line-color": "#0d0d0d", "line-width": 2.5 } },
    {
      id: "ruas-casing", type: "line", source: "ruas", "source-layer": "ruas",
      filter: [">", ["get", "skor"], 0],
      layout: { "line-cap": "round", "line-join": "round" },
      paint: { "line-color": "#ffffff", "line-width": ["interpolate", ["linear"], ["zoom"], 9, 1.5, 14, 6], "line-opacity": 0.9 },
    },
    {
      id: "ruas-line", type: "line", source: "ruas", "source-layer": "ruas",
      layout: { "line-cap": "round", "line-join": "round", "line-sort-key": ["get", "skor"] },
      paint: {
        "line-color": skorWarna,
        "line-width": ["interpolate", ["linear"], ["zoom"], 9, ["case", [">", ["get", "skor"], 0.2], 1.6, 0.6], 14, ["case", [">", ["get", "skor"], 0.2], 4.5, 2]],
        "line-opacity": ["case", [">", ["get", "skor"], 0], 0.95, 0.55],
      },
    },
    { id: "sim-sisi-line", type: "line", source: "sim-sisi", paint: { "line-color": "#6366f1", "line-width": 2.5, "line-opacity": 0.85 } },
    { id: "sim-putus-halo", type: "line", source: "sim-putus", layout: { "line-cap": "round" }, paint: { "line-color": "#ffffff", "line-width": 10 } },
    { id: "sim-putus-line", type: "line", source: "sim-putus", layout: { "line-cap": "round" }, paint: { "line-color": "#0d0d0d", "line-width": 5, "line-dasharray": [1.2, 0.8] } },
    {
      id: "fasilitas-circle", type: "circle", source: "fasilitas", "source-layer": "fasilitas",
      paint: {
        "circle-color": ["match", ["get", "jenis"], ...Object.entries(WARNA_JENIS).flat(), "#737373"],
        "circle-radius": ["interpolate", ["linear"], ["zoom"], 9, 2.5, 14, 6],
        "circle-stroke-color": "#ffffff",
        "circle-stroke-width": 1.5,
      },
    },
    {
      id: "desa-label", type: "symbol", source: "desa", "source-layer": "desa", minzoom: 12,
      layout: { "text-field": ["get", "nama"], "text-font": ["Noto Sans Regular"], "text-size": 11 },
      paint: { "text-color": "#111111", "text-halo-color": "#ffffff", "text-halo-width": 1.4 },
    },
    { id: "gunung-circle", type: "circle", source: "gunung", "source-layer": "gunung", paint: { "circle-color": "#0d0d0d", "circle-radius": 6, "circle-stroke-color": "#ffffff", "circle-stroke-width": 2 } },
    {
      id: "gunung-label", type: "symbol", source: "gunung", "source-layer": "gunung",
      layout: {
        "text-field": ["format", ["get", "nama"], { "font-scale": 1 }, "\n", {}, ["get", "status_mentah"], { "font-scale": 0.8 }],
        "text-font": ["Noto Sans Medium"],
        "text-size": 12,
        "text-offset": [0, 1.1],
        "text-anchor": "top",
      },
      paint: { "text-color": "#111111", "text-halo-color": "#ffffff", "text-halo-width": 1.6 },
    },
  ];
  return {
    version: 8,
    name: "SIMPUL",
    glyphs: `${ORIGIN}/vendor/fonts/{fontstack}/{range}.pbf`,
    sprite: `${ORIGIN}/vendor/sprites/${state.basemap}`,
    sources,
    layers,
  };
}

/* ===================== panel kiri ===================== */
function renderAoi() {
  const el = $("aoi-switch");
  const aoi = state.meta?.aoi || [];
  el.innerHTML = "";
  const tombol = (kode, label, sub) => {
    const b = document.createElement("button");
    b.type = "button";
    b.dataset.aoi = kode ?? "";
    b.innerHTML = `${esc(label)}${sub ? `<small>${esc(sub)}</small>` : ""}`;
    b.classList.toggle("active", (state.aoi ?? "") === (kode ?? ""));
    b.addEventListener("click", () => pilihAoi(kode));
    el.appendChild(b);
  };
  for (const a of aoi) tombol(a.kode, a.nama.split("—")[0].trim(), a.kode);
  if (aoi.length > 1) tombol(null, "Semua");
}

function pilihAoi(kode, terbang = true) {
  state.aoi = kode;
  document.querySelectorAll("#aoi-switch button").forEach((b) => b.classList.toggle("active", b.dataset.aoi === (kode ?? "")));
  renderKpi();
  if (terbang) {
    const daftar = (state.meta?.aoi || []).filter((a) => !kode || a.kode === kode);
    if (daftar.length && state.map) {
      const b = daftar.reduce((acc, a) => [Math.min(acc[0], a.bbox[0]), Math.min(acc[1], a.bbox[1]), Math.max(acc[2], a.bbox[2]), Math.max(acc[3], a.bbox[3])], [180, 90, -180, -90]);
      state.map.fitBounds([[b[0], b[1]], [b[2], b[3]]], { padding: 30, duration: 900 });
    }
  }
  muatPrioritas();
}

function renderKpi() {
  const aoi = (state.meta?.aoi || []).filter((a) => !state.aoi || a.kode === state.aoi);
  const pop = aoi.reduce((s, a) => s + Number(a.penduduk || 0), 0);
  const desa = aoi.reduce((s, a) => s + Number(a.jumlah_desa || 0), 0);
  $("kpi-pop").textContent = aoi.length ? nf.format(Math.round(pop)) : "–";
  $("kpi-desa").textContent = aoi.length ? nf.format(desa) : "–";
  $("kpi-pop-sub").textContent = aoi.map((a) => a.kabupaten?.join?.(", ") || a.kode).join(" · ") || "WorldPop";
}

function renderJenis() {
  const el = $("jenis-chips");
  el.innerHTML = "";
  for (const j of state.meta?.jenis_fasilitas || Object.keys(LABEL_JENIS)) {
    const b = document.createElement("button");
    b.type = "button";
    b.className = `chip${state.jenis.has(j) ? " on" : ""}`;
    b.textContent = LABEL_JENIS[j] || j;
    b.addEventListener("click", () => {
      if (state.jenis.has(j)) {
        if (state.jenis.size === 1) return; // minimal satu jenis
        state.jenis.delete(j);
      } else state.jenis.add(j);
      b.classList.toggle("on", state.jenis.has(j));
      muatPrioritas();
      if (state.ruasAktif) simulasi(state.ruasAktif, false);
    });
    el.appendChild(b);
  }
}

let timerBobot = null;
function renderBobot() {
  const el = $("bobot-sliders");
  el.innerHTML = "";
  for (const [k, v] of Object.entries(state.bobot)) {
    const row = document.createElement("div");
    row.className = "slider-row";
    row.innerHTML = `<label for="w-${k}">${esc(LABEL_BOBOT[k] || k)}</label><output id="o-${k}">${v.toFixed(2)}</output>
      <input type="range" id="w-${k}" min="0" max="1" step="0.05" value="${v}" />`;
    row.querySelector("input").addEventListener("input", (e) => {
      state.bobot[k] = Number(e.target.value);
      row.querySelector("output").textContent = state.bobot[k].toFixed(2);
      clearTimeout(timerBobot);
      timerBobot = setTimeout(muatPrioritas, 300);
    });
    el.appendChild(row);
  }
}

function renderLapisan() {
  const el = $("layer-toggles");
  el.innerHTML = "";
  for (const l of LAPISAN) {
    const lab = document.createElement("label");
    lab.className = "toggle";
    lab.innerHTML = `<input type="checkbox" checked /> ${esc(l.label)} <span class="sw ${l.sw}"></span>`;
    lab.querySelector("input").addEventListener("change", (e) => {
      for (const id of l.layers) if (state.map?.getLayer(id)) state.map.setLayoutProperty(id, "visibility", e.target.checked ? "visible" : "none");
    });
    el.appendChild(lab);
  }
}

function renderSumber() {
  const el = $("source-list");
  const ds = state.meta?.dataset || [];
  if (!ds.length) {
    el.innerHTML = (state.meta?.atribusi || ["© OpenStreetMap contributors", "MAGMA Indonesia – PVMBG"]).map((a) => `<li>${esc(a)}</li>`).join("");
    return;
  }
  el.innerHTML = ds
    .map((d) => `<li><b>${esc(d.nama)}</b> ${d.lisensi ? `· ${esc(d.lisensi)}` : ""}<span class="mono">${esc(d.versi || "")}${d.diunduh_pada ? ` · ${esc(fmtWaktu(d.diunduh_pada))}` : ""}</span></li>`)
    .join("");
}

async function muatGunung() {
  const el = $("magma-body");
  try {
    const res = await api("/api/gunung-api?aoi_only=true");
    const daftar = res.data || [];
    if (!daftar.length) {
      el.innerHTML = '<p class="muted">Belum ada gunung api di area kajian.</p>';
      return;
    }
    el.innerHTML = daftar
      .map(
        (g) => `<div class="gunung" data-kode="${esc(g.kode)}">
          <div class="gunung-top"><span><span class="gunung-nama">${esc(g.nama)}</span><span class="gunung-kode">${esc(g.kode)}</span></span>
          <span class="badge ${kelasLevel(g.status)}">${esc(g.status)}</span></div>
          ${g.rekomendasi ? `<p class="gunung-rek">${esc(g.rekomendasi)}</p>` : ""}
          <p class="gunung-waktu">Pembaruan MAGMA ${esc(fmtWaktu(g.waktu_pembaruan_magma))}${g.basi ? ' · <span class="badge basi">data basi</span>' : ""}</p>
        </div>`,
      )
      .join("");
    el.querySelectorAll(".gunung").forEach((card) => {
      card.addEventListener("click", () => {
        card.classList.toggle("open");
        const g = daftar.find((x) => x.kode === card.dataset.kode);
        if (g?.koordinat && state.map) state.map.flyTo({ center: g.koordinat, zoom: Math.max(state.map.getZoom(), 10.5) });
      });
    });
    if (res.meta?.penafian) $("magma-disclaimer").textContent = res.meta.penafian;
  } catch (e) {
    el.innerHTML = `<div class="kosong" style="margin:0"><b>Status MAGMA belum tersedia</b>${e.status === 503 ? "Data belum ditarik atau lebih dari 24 jam." : "API tidak terjangkau."} Lihat <a href="https://magma.esdm.go.id" target="_blank" rel="noopener">magma.esdm.go.id</a>.</div>`;
  }
}

async function muatHealth() {
  const el = $("health");
  try {
    const res = await api("/api/health");
    const d = res.data;
    el.className = `health ${d.status}`;
    const g = d.graf || {};
    $("health-text").textContent = g.termuat ? `Graf ${nf.format(g.ruas)} ruas · ${d.status}` : "Graf belum termuat";
    $("kpi-ruas").textContent = g.termuat ? nf.format(g.ruas) : "–";
    $("kpi-ruas-sub").textContent = g.termuat ? `${nf.format(g.graph_bridge)} bridge · ${g.versi_graf || "OSM"}` : "OpenStreetMap";
  } catch (e) {
    el.className = "health down";
    $("health-text").textContent = e.status === 503 ? "Basis data tidak siap" : "API tidak terjangkau";
  }
}

/* ===================== prioritas ===================== */
function paramPrioritas(limit = 100) {
  const p = new URLSearchParams({ limit: String(limit) });
  for (const j of state.jenis) p.append("jenis_faskes", j);
  p.set("w_pop", state.bobot.pop);
  p.set("w_faskes", state.bobot.faskes);
  p.set("w_bahaya", state.bobot.bahaya);
  p.set("w_detour", state.bobot.detour);
  p.set("w_jembatan", state.bobot.jembatan);
  if (state.aoi) p.set("aoi", state.aoi);
  return p;
}

async function muatPrioritas() {
  const ol = $("prio-list");
  $("btn-csv").href = `/api/prioritas.csv?${paramPrioritas(200)}`;
  if (Object.values(state.bobot).every((v) => v === 0)) {
    ol.innerHTML = '<li class="empty"><p class="galat">Semua bobot nol. Naikkan minimal satu bobot.</p></li>';
    return;
  }
  try {
    const res = await api(`/api/prioritas?${paramPrioritas()}`);
    state.prioritas = res.data || [];
    $("prio-meta").textContent = `${nf.format(state.prioritas.length)} ruas teratas · graf ${res.meta?.versi_graf || "–"}`;
    ol.innerHTML = state.prioritas
      .map(
        (r) => `<li class="prio-item${r.ruas_id === state.ruasAktif ? " sel" : ""}" data-id="${r.ruas_id}">
          <span class="prio-rank">${r.peringkat}</span>
          <span style="min-width:0"><div class="prio-nama">${esc(namaRuas(r))}</div>
            <div class="prio-sub">${r.kecamatan ? `<span>Kec. ${esc(r.kecamatan)}</span>` : ""}<span>${fmt(r.penduduk_terisolasi)} jiwa</span><span>${fmt(r.fasilitas_terputus)} fasilitas</span>
            ${r.is_graph_bridge ? '<span class="tag">tanpa alternatif</span>' : ""}${(r.zona || []).length ? '<span class="tag">zona</span>' : ""}</div></span>
          <span class="prio-skor"><b>${r.skor.toFixed(3)}</b><div class="bar"><i style="width:${Math.round(r.skor * 100)}%"></i></div></span>
        </li>`,
      )
      .join("");
    ol.querySelectorAll(".prio-item").forEach((li) =>
      li.addEventListener("click", () => {
        const r = state.prioritas.find((x) => x.ruas_id === Number(li.dataset.id));
        if (r?.centroid && state.map) state.map.flyTo({ center: r.centroid, zoom: Math.max(state.map.getZoom(), 13) });
        simulasi(Number(li.dataset.id));
      }),
    );
    const top = state.prioritas[0];
    $("kpi-top").textContent = top ? namaRuas(top) : "–";
    $("kpi-top-sub").textContent = top ? `skor ${top.skor.toFixed(3)} · ${fmt(top.penduduk_terisolasi)} jiwa` : "";
    $("kpi-top").onclick = top ? () => ol.querySelector(".prio-item")?.click() : null;
  } catch (e) {
    $("prio-meta").textContent = "";
    ol.innerHTML = e.status === 503
      ? '<li class="kosong"><b>Analisis belum dihitung</b>Jalankan ETL, lalu <code>POST /api/admin/hitung-ulang</code>.</li>'
      : `<li class="kosong"><b>Gagal memuat</b>${esc(e.message)}</li>`;
    $("kpi-top").textContent = "–";
    $("kpi-top-sub").textContent = "";
  }
}

/* ===================== simulasi ===================== */
function pilihTab(tab) {
  document.querySelectorAll(".tab").forEach((t) => t.classList.toggle("active", t.dataset.tab === tab));
  document.querySelectorAll(".tabpane").forEach((p) => p.classList.toggle("active", p.id === `tab-${tab}`));
}

function setOverlay(id, data) {
  state.map?.getSource(id)?.setData(data || KOSONG);
}

function bersihkanSimulasi() {
  state.ruasAktif = null;
  for (const id of ["sim-putus", "sim-sisi", "sim-desa"]) setOverlay(id);
  $("sim-body").classList.add("hidden");
  $("sim-empty").classList.remove("hidden");
  document.querySelectorAll(".prio-item.sel").forEach((x) => x.classList.remove("sel"));
}

let nomorSimulasi = 0;
async function simulasi(ruasId, pindahTab = true) {
  const nomor = ++nomorSimulasi;
  state.ruasAktif = ruasId;
  document.querySelectorAll(".prio-item").forEach((x) => x.classList.toggle("sel", Number(x.dataset.id) === ruasId));
  if (pindahTab) pilihTab("simulasi");
  sibuk("Menyimulasikan ruas putus…");
  try {
    const res = await api("/api/simulasi", {
      method: "POST",
      body: JSON.stringify({ ruas_id: ruasId, jenis_faskes: [...state.jenis], sertakan_geometri: true }),
    });
    if (nomor !== nomorSimulasi) return;
    const d = res.data;
    const g = d.geometri || {};
    setOverlay("sim-putus", g.ruas_putus ? { type: "FeatureCollection", features: [g.ruas_putus] } : KOSONG);
    setOverlay("sim-sisi", g.ruas_sisi_terputus);
    setOverlay("sim-desa", g.desa_terdampak);
    renderSimulasi(d, res.meta || {});
  } catch (e) {
    if (nomor !== nomorSimulasi) return;
    $("sim-empty").classList.add("hidden");
    $("sim-body").classList.remove("hidden");
    $("sim-body").innerHTML = `<p class="galat">Simulasi gagal: ${esc(e.message)}</p>`;
  } finally {
    if (nomor === nomorSimulasi) sibuk(null);
  }
}

function renderSimulasi(d, meta) {
  const r = d.ruas || {};
  const s = d.ringkasan || {};
  const prio = state.prioritas.find((x) => x.ruas_id === r.ruas_id);
  const tags = [
    r.is_graph_bridge ? '<span class="badge lv4">Bridge graf — memutus jaringan</span>' : '<span class="badge info">Ada jalur alternatif</span>',
    r.is_jembatan ? '<span class="badge indigo">Jembatan</span>' : "",
    r.highway ? `<span class="badge">${esc(r.highway)}</span>` : "",
  ].join("");
  const komponen = prio
    ? `<div class="blok"><h4>Komponen skor · ${prio.skor.toFixed(3)} (peringkat ${prio.peringkat})</h4><div class="komponen">${Object.entries(prio.komponen)
        .map(([k, v]) => `<span>${esc(LABEL_BOBOT[k]?.split(" ")[0] || k)}</span><div class="bar"><i style="width:${Math.round(v * 100)}%"></i></div><span class="mono">${v.toFixed(2)}</span>`)
        .join("")}</div></div>`
    : "";
  const akses = Object.entries(d.akses_per_jenis || {})
    .map(
      ([j, a]) => `<div class="baris"><span>${esc(LABEL_JENIS[j] || j)}</span><span class="kanan">${fmt(a.penduduk_tanpa_akses)} jiwa tanpa akses${
        a.tambahan_waktu_rata2_s ? ` · +${fmtMenit(a.tambahan_waktu_rata2_s)}` : ""
      }</span></div>`,
    )
    .join("");
  const desa = (d.desa || [])
    .slice(0, 40)
    .map(
      (x) => `<div class="baris klik" data-desa="${esc(x.kode_desa)}"><span>${esc(x.nama)}<small>${esc(x.kecamatan || "")}${
        x.kehilangan_akses_ke?.length ? ` · kehilangan ${x.kehilangan_akses_ke.map((j) => LABEL_JENIS[j] || j).join(", ")}` : ""
      }</small></span><span class="kanan">${
        x.status === "waktu_bertambah"
          ? `<span class="badge lv2">+${fmtMenit(Math.max(0, ...Object.values(x.tambahan_waktu_s || {})))}</span>`
          : `<span class="badge ${x.status === "penuh" ? "lv4" : "lv3"}">${esc(x.status)}</span>`
      } ${fmt(x.penduduk_terisolasi ?? x.penduduk_terdampak)}</span></div>`,
    )
    .join("");
  const fas = [...(d.fasilitas_terputus || []), ...(d.fasilitas_kehilangan_pengguna || [])]
    .slice(0, 30)
    .map((f) => `<div class="baris"><span>${esc(f.nama || "(tanpa nama)")}<small>${esc(LABEL_JENIS[f.jenis] || f.jenis)}</small></span><span class="kanan">${f.penduduk_hilang ? `−${fmt(f.penduduk_hilang)} pengguna` : "terputus"}</span></div>`)
    .join("");
  $("sim-empty").classList.add("hidden");
  const el = $("sim-body");
  el.classList.remove("hidden");
  el.innerHTML = `
    <article class="karcis">
      <span class="id">RUAS #${r.ruas_id} · ${fmt(r.panjang_m)} m</span>
      <h3>${esc(namaRuas(r))}</h3>
      <div class="karcis-tags">${tags}</div>
      <div class="grid-angka">
        <div><b>${fmt(s.penduduk_terisolasi)}</b><span>jiwa terisolasi</span></div>
        <div><b>${fmt(s.desa_terisolasi_penuh)} / ${fmt(s.desa_terisolasi_sebagian)}</b><span>desa penuh / sebagian</span></div>
        <div><b>${fmt(s.fasilitas_terputus)}</b><span>fasilitas terputus</span></div>
        <div><b>${fmt(s.tambahan_orang_jam, 1)}</b><span>tambahan orang·jam</span></div>
      </div>
      <p class="hint">${esc(d.metode || meta.metode || "")}${meta.durasi_ms ? ` · ${fmt(meta.durasi_ms)} ms` : ""}</p>
      <div style="display:flex;gap:8px;margin-top:10px"><button type="button" class="btn-ghost" id="btn-sim-hapus">Hapus simulasi</button></div>
    </article>
    ${komponen}
    ${akses ? `<div class="blok"><h4>Akses per jenis fasilitas</h4>${akses}</div>` : ""}
    ${desa ? `<div class="blok"><h4>Desa terdampak (${fmt((d.desa || []).length)})</h4>${desa}</div>` : ""}
    ${fas ? `<div class="blok"><h4>Fasilitas terdampak</h4>${fas}</div>` : ""}
    ${s.penduduk_sisi_lain_kehilangan_akses ? `<p class="disclaimer">Sisi lain jaringan juga kehilangan akses fasilitas yang hanya ada di sisi terputus: ${fmt(s.penduduk_sisi_lain_kehilangan_akses)} jiwa.</p>` : ""}
  `;
  $("btn-sim-hapus").addEventListener("click", bersihkanSimulasi);
  el.querySelectorAll("[data-desa]").forEach((b) => b.addEventListener("click", () => muatDesa(b.dataset.desa)));
}

/* ===================== desa ===================== */
async function muatDesa(kode) {
  pilihTab("desa");
  state.desaAktif = kode;
  const el = $("desa-body");
  el.innerHTML = '<p class="muted">Memuat profil desa…</p>';
  try {
    const { data: d } = await api(`/api/desa/${encodeURIComponent(kode)}`);
    if (state.desaAktif !== kode) return;
    setOverlay("pilih-desa", d.geometri ? { type: "FeatureCollection", features: [{ type: "Feature", geometry: d.geometri, properties: {} }] } : KOSONG);
    const akses = (d.akses_dasar || [])
      .map(
        (a) => `<div class="baris"><span>${esc(LABEL_JENIS[a.jenis] || a.jenis)}<small>ambang ${fmtMenit(a.ambang_s)}</small></span><span class="kanan">${fmtMenit(a.waktu_rata2_s)} · ${
          a.porsi_dalam_ambang === null ? "–" : fmt(a.porsi_dalam_ambang * 100) + "%"
        } dalam ambang</span></div>`,
      )
      .join("");
    const ruas = (d.ruas_kritis || [])
      .map(
        (r) => `<div class="baris klik" data-ruas="${r.ruas_id}"><span>${esc(namaRuas(r))}<small>peringkat ${r.peringkat ?? "–"} · skor ${r.skor ?? "–"}</small></span><span class="kanan">${fmt(
          r.penduduk_desa_terisolasi,
        )} jiwa · ${fmt((r.porsi || 0) * 100)}%</span></div>`,
      )
      .join("");
    const fas = (d.fasilitas_di_desa || []).map((f) => `<div class="baris"><span>${esc(f.nama || "(tanpa nama)")}</span><span class="kanan">${esc(LABEL_JENIS[f.jenis] || f.jenis)}</span></div>`).join("");
    el.innerHTML = `
      <article class="karcis">
        <span class="id">DESA ${esc(d.kode_desa)} · ${esc(d.kode_aoi || "")}</span>
        <h3>${esc(d.nama)}</h3>
        <p class="muted">${esc([d.kecamatan, d.kabupaten, d.provinsi].filter(Boolean).join(", "))}</p>
        <div class="grid-angka">
          <div><b>${fmt(d.penduduk)}</b><span>penduduk (${esc(d.sumber_penduduk || "WorldPop")} ${esc(d.tahun_penduduk || "")})</span></div>
          <div><b>${fmt(d.luas_km2, 2)}</b><span>km²</span></div>
          <div><b>${fmt(d.penduduk_tanpa_akses_jalan)}</b><span>jiwa tanpa akses jalan</span></div>
          <div><b>${fmt((d.ruas_kritis || []).length)}</b><span>ruas kritis</span></div>
        </div>
      </article>
      ${akses ? `<div class="blok"><h4>Akses dasar (jaringan utuh)</h4>${akses}</div>` : ""}
      ${ruas ? `<div class="blok"><h4>Ruas yang bila putus mengisolasi desa ini</h4>${ruas}</div>` : '<div class="blok"><h4>Ruas kritis</h4><p class="muted">Tidak ada ruas tunggal yang mengisolasi desa ini.</p></div>'}
      ${fas ? `<div class="blok"><h4>Fasilitas di desa</h4>${fas}</div>` : ""}
    `;
    el.querySelectorAll("[data-ruas]").forEach((b) => b.addEventListener("click", () => simulasi(Number(b.dataset.ruas))));
  } catch (e) {
    el.innerHTML = `<p class="galat">${esc(e.message)}</p>`;
  }
}

let timerCari = null;
function aturCariDesa() {
  const input = $("desa-search");
  const ul = $("desa-results");
  input.addEventListener("input", () => {
    clearTimeout(timerCari);
    const q = input.value.trim();
    if (q.length < 2) {
      ul.innerHTML = "";
      return;
    }
    timerCari = setTimeout(async () => {
      try {
        const { data } = await api(`/api/desa?q=${encodeURIComponent(q)}&limit=15`);
        ul.innerHTML = data.length
          ? data.map((d) => `<li data-kode="${esc(d.kode_desa)}" data-lon="${d.titik_pusat?.[0] ?? ""}" data-lat="${d.titik_pusat?.[1] ?? ""}">${esc(d.nama)} <span>${esc(d.kecamatan || "")}, ${esc(d.kabupaten || "")} · ${fmt(d.penduduk)} jiwa</span></li>`).join("")
          : '<li class="muted">Tidak ditemukan.</li>';
        ul.querySelectorAll("li[data-kode]").forEach((li) =>
          li.addEventListener("click", () => {
            ul.innerHTML = "";
            input.value = li.firstChild.textContent.trim();
            if (li.dataset.lon && state.map) state.map.flyTo({ center: [Number(li.dataset.lon), Number(li.dataset.lat)], zoom: 13 });
            muatDesa(li.dataset.kode);
          }),
        );
      } catch (e) {
        ul.innerHTML = `<li class="galat">${esc(e.message)}</li>`;
      }
    }, 250);
  });
}

/* ===================== interaksi peta ===================== */
function aturInteraksi(map) {
  const bisaKlik = ["ruas-line", "fasilitas-circle", "gunung-circle", "desa-fill"];
  const popup = new maplibregl.Popup({ closeButton: false, closeOnClick: false, offset: 8 });

  map.on("mousemove", (e) => {
    const f = map.queryRenderedFeatures(e.point, { layers: bisaKlik.filter((l) => map.getLayer(l)) })[0];
    map.getCanvas().style.cursor = f && f.layer.id !== "desa-fill" ? "pointer" : "";
    if (!f || f.layer.id === "desa-fill") return popup.remove();
    const p = f.properties;
    let html = "";
    if (f.layer.id === "ruas-line") html = `<b>${esc(p.nama || p.highway)}</b><br><span class="muted">skor ${Number(p.skor).toFixed(3)}${p.peringkat ? ` · #${p.peringkat}` : ""}</span>`;
    else if (f.layer.id === "fasilitas-circle") html = `<b>${esc(p.nama || "(tanpa nama)")}</b><br><span class="muted">${esc(LABEL_JENIS[p.jenis] || p.jenis)}</span>`;
    else html = `<b>${esc(p.nama)}</b><br><span class="muted">${esc(p.status_mentah)}</span>`;
    popup.setLngLat(e.lngLat).setHTML(html).addTo(map);
  });
  map.on("mouseout", () => popup.remove());

  map.on("click", async (e) => {
    const kotak = [[e.point.x - 5, e.point.y - 5], [e.point.x + 5, e.point.y + 5]];
    const ruas = map.queryRenderedFeatures(kotak, { layers: ["ruas-line"] })[0];
    if (ruas) {
      tampilkanPanelHasil();
      return simulasi(Number(ruas.id ?? ruas.properties.ruas_id));
    }
    const desa = map.queryRenderedFeatures(e.point, { layers: ["desa-fill"] })[0];
    if (desa) {
      tampilkanPanelHasil();
      return muatDesa(desa.properties.kode_desa);
    }
  });
}

// Tata letak ponsel (satu kolom): panel hasil ada di bawah peta, jadi gulir ke sana setelah klik peta.
const tataLetakPonsel = window.matchMedia("(max-width: 720px)");
function tampilkanPanelHasil() {
  if (!tataLetakPonsel.matches) return;
  const panel = document.querySelector(".panel-right");
  setTimeout(() => panel?.scrollIntoView({ behavior: "smooth", block: "start" }), 350);
}

/* ===================== awal ===================== */
function aturKontrol() {
  document.querySelectorAll(".tab").forEach((t) => t.addEventListener("click", () => pilihTab(t.dataset.tab)));
  document.querySelectorAll("[data-basemap]").forEach((b) => b.addEventListener("click", () => setBasemap(b.dataset.basemap)));
  $("btn-bobot-reset").addEventListener("click", () => {
    state.bobot = { ...(state.meta?.bobot_default || BOBOT_CADANGAN) };
    renderBobot();
    muatPrioritas();
  });
  aturCariDesa();
}

async function init() {
  aturKontrol();
  renderLapisan();
  maplibregl.addProtocol("pmtiles", new pmtiles.Protocol().tile);

  const [, meta] = await Promise.allSettled([cekPmtiles(), api("/api/meta")]);
  if (meta.status === "fulfilled") {
    state.meta = meta.value.data;
    state.versiTile = state.meta.versi_analisis || "0";
    state.bobot = { ...(state.meta.bobot_default || BOBOT_CADANGAN) };
    state.jenis = new Set(state.meta.jenis_faskes_default || ["rumah_sakit", "puskesmas", "titik_kumpul"]);
    state.aoi = state.meta.aoi?.[0]?.kode ?? null;
  } else {
    state.jenis = new Set(["rumah_sakit", "puskesmas", "titik_kumpul"]);
  }
  renderAoi();
  renderKpi();
  renderJenis();
  renderBobot();
  renderSumber();

  const aoi0 = state.meta?.aoi?.find((a) => a.kode === state.aoi);
  const map = new maplibregl.Map({
    container: "map",
    style: gayaPeta(),
    ...(aoi0 ? { bounds: [[aoi0.bbox[0], aoi0.bbox[1]], [aoi0.bbox[2], aoi0.bbox[3]]], fitBoundsOptions: { padding: 30 } } : { center: [110.44, -7.6], zoom: 10.5 }),
    attributionControl: { compact: true },
  });
  map.addControl(new maplibregl.NavigationControl({ visualizePitch: false }), "bottom-right");
  map.addControl(new maplibregl.ScaleControl({ maxWidth: 110, unit: "metric" }), "bottom-right");
  map.on("styleimagemissing", () => {}); // ikon POI opsional pada sprite lokal
  map.on("load", () => aturInteraksi(map));
  state.map = map;
  window.simpulMap = map; // akses debugging dari konsol

  muatHealth();
  muatGunung();
  muatPrioritas();
  setInterval(muatHealth, 60_000);
  setInterval(muatGunung, 5 * 60_000);
}

init();
