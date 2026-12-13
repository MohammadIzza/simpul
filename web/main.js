/* global maplibregl, pmtiles */

const state = {
  map: null,
  meta: null,
  hasBasemapPmtiles: false,
  activeBasemap: "satellite", // "satellite" | "dark" | "osm"
  activeRegion: "MER", // "ALL" | "MER" | "SEM" | "SIN" | "KEL" | "AGU"
  pickMode: true,
  rightTab: "desa", // "desa" | "ruas" | "gunung"
  desaRiskFilter: "all", // "all" | "kritis" | "tinggi"
  selectedRuas: new Map(), // ruas_id -> { ruas_id, nama }
  ruasGeoJsonIndex: new Map(),
  desaList: [],
  ruasList: [],
  gunungList: [],
  lastSimulation: null,
  layerVisibility: {
    hazard: true,
    roads: true,
    settlements: true,
    fasilitas: true,
  },
};

const REGION_VIEWS = {
  ALL: { center: [108.5, -3.5], zoom: 4.5, label: "Seluruh Wilayah Gunung Api Indonesia (5 Koridor)" },
  MER: { center: [110.435, -7.625], zoom: 11.4, label: "Gunung Merapi — Kabupaten Sleman, DI Yogyakarta" },
  SEM: { center: [113.020, -8.165], zoom: 10.6, label: "Gunung Semeru — Kabupaten Lumajang, Jawa Timur" },
  SIN: { center: [98.430, 3.145], zoom: 11.0, label: "Gunung Sinabung — Kabupaten Karo, Sumatera Utara" },
  KEL: { center: [112.220, -7.935], zoom: 10.5, label: "Gunung Kelud — Kabupaten Kediri & Blitar, Jawa Timur" },
  AGU: { center: [115.510, -8.395], zoom: 10.8, label: "Gunung Agung — Kabupaten Karangasem, Bali" },
};

const BASEMAP_LAYERS = {
  satellite: ["bm-satellite", "bm-sat-roads", "bm-sat-labels"],
  dark: ["bm-dark"],
  osm: ["bm-osm"],
};

const LAYER_GROUPS = {
  hazard: ["zona-bahaya-fill", "zona-bahaya-outline", "gunung-halo", "gunung-circle"],
  roads: ["ruas-casing", "ruas-line", "ruas-bridge-marker"],
  settlements: ["desa-fill", "desa-outline"],
  fasilitas: ["fasilitas-circle"],
};

function fmtNum(val) {
  if (val === null || val === undefined) return "-";
  return new Intl.NumberFormat("en-US").format(val);
}

function fmtMeters(m) {
  if (m === null || m === undefined) return "-";
  if (m >= 1000) return `${(m / 1000).toFixed(2)} km`;
  return `${Math.round(m)} m`;
}

async function fetchJson(url, options = {}) {
  const res = await fetch(url, options);
  if (!res.ok) {
    const errText = await res.text();
    throw new Error(`HTTP ${res.status}: ${errText}`);
  }
  return res.json();
}

async function checkLocalPmtiles() {
  const badge = document.getElementById("pmtiles-badge");
  try {
    const res = await fetch("/basemap/aoi.pmtiles", { method: "HEAD" });
    if (res.ok) {
      state.hasBasemapPmtiles = true;
      badge.textContent = "Satellite + Local PMTiles + PostGIS MVT";
      return true;
    }
  } catch {
    // lanjutkan dengan basemap publik gratis + PostGIS MVT
  }
  state.hasBasemapPmtiles = false;
  badge.textContent = "Satellite Imagery + PostGIS MVT";
  return false;
}

function buildMapStyle(origin) {
  const sources = {
    esri_satellite: {
      type: "raster",
      tiles: [
        "https://server.arcgisonline.com/ArcGIS/rest/services/World_Imagery/MapServer/tile/{z}/{y}/{x}",
      ],
      tileSize: 256,
      maxzoom: 18,
      attribution: "Tiles &copy; Esri &mdash; Esri, Maxar, Earthstar Geographics",
    },
    esri_roads: {
      type: "raster",
      tiles: [
        "https://services.arcgisonline.com/ArcGIS/rest/services/Reference/World_Transportation/MapServer/tile/{z}/{y}/{x}",
      ],
      tileSize: 256,
      maxzoom: 18,
    },
    esri_labels: {
      type: "raster",
      tiles: [
        "https://services.arcgisonline.com/ArcGIS/rest/services/Reference/World_Boundaries_and_Places/MapServer/tile/{z}/{y}/{x}",
      ],
      tileSize: 256,
      maxzoom: 18,
    },
    carto_dark: {
      type: "raster",
      tiles: [
        "https://a.basemaps.cartocdn.com/dark_all/{z}/{x}/{y}@2x.png",
        "https://b.basemaps.cartocdn.com/dark_all/{z}/{x}/{y}@2x.png",
        "https://c.basemaps.cartocdn.com/dark_all/{z}/{x}/{y}@2x.png",
      ],
      tileSize: 256,
      maxzoom: 19,
      attribution: "&copy; OpenStreetMap contributors &copy; CARTO",
    },
    osm_standard: {
      type: "raster",
      tiles: ["https://tile.openstreetmap.org/{z}/{x}/{y}.png"],
      tileSize: 256,
      maxzoom: 19,
      attribution: "&copy; OpenStreetMap contributors",
    },
    desa: {
      type: "vector",
      tiles: [`${origin}/tiles/desa/{z}/{x}/{y}.mvt`],
      minzoom: 5,
      maxzoom: 16,
    },
    zona_bahaya: {
      type: "vector",
      tiles: [`${origin}/tiles/zona_bahaya/{z}/{x}/{y}.mvt`],
      minzoom: 4,
      maxzoom: 16,
    },
    ruas_jalan: {
      type: "vector",
      tiles: [`${origin}/tiles/ruas_jalan/{z}/{x}/{y}.mvt`],
      minzoom: 6,
      maxzoom: 16,
    },
    fasilitas: {
      type: "vector",
      tiles: [`${origin}/tiles/fasilitas/{z}/{x}/{y}.mvt`],
      minzoom: 6,
      maxzoom: 16,
    },
    gunung_api: {
      type: "vector",
      tiles: [`${origin}/tiles/gunung_api/{z}/{x}/{y}.mvt`],
      minzoom: 3,
      maxzoom: 16,
    },
    simulasi_highlight: {
      type: "geojson",
      data: { type: "FeatureCollection", features: [] },
    },
    rute_evakuasi: {
      type: "geojson",
      data: { type: "FeatureCollection", features: [] },
    },
  };

  const layers = [
    {
      id: "background",
      type: "background",
      paint: { "background-color": "#0e1726" },
    },
    // Basemap 1: Satelit Esri World Imagery + Reference Roads & Labels (Default)
    {
      id: "bm-satellite",
      type: "raster",
      source: "esri_satellite",
      layout: { visibility: "visible" },
    },
    {
      id: "bm-sat-roads",
      type: "raster",
      source: "esri_roads",
      layout: { visibility: "visible" },
      paint: { "raster-opacity": 0.65 },
    },
    {
      id: "bm-sat-labels",
      type: "raster",
      source: "esri_labels",
      layout: { visibility: "visible" },
      paint: { "raster-opacity": 0.92 },
    },
    // Basemap 2: Dark Tactical Map (CARTO Dark Matter)
    {
      id: "bm-dark",
      type: "raster",
      source: "carto_dark",
      layout: { visibility: "none" },
    },
    // Basemap 3: OpenStreetMap Standard
    {
      id: "bm-osm",
      type: "raster",
      source: "osm_standard",
      layout: { visibility: "none" },
    },
  ];

  if (state.hasBasemapPmtiles) {
    sources.protomaps = {
      type: "vector",
      url: `pmtiles://${origin}/basemap/aoi.pmtiles`,
      attribution: "&copy; OpenStreetMap &bull; Protomaps",
    };
  }

  layers.push(
    {
      id: "desa-fill",
      type: "fill",
      source: "desa",
      "source-layer": "desa",
      paint: {
        "fill-color": [
          "interpolate",
          ["linear"],
          ["coalesce", ["get", "skor_risiko"], 0],
          0,
          "#10b981",
          40,
          "#eab308",
          65,
          "#f97316",
          80,
          "#ef4444",
        ],
        "fill-opacity": 0.22,
      },
    },
    {
      id: "desa-outline",
      type: "line",
      source: "desa",
      "source-layer": "desa",
      paint: {
        "line-color": "#f8fafc",
        "line-width": 1.3,
        "line-opacity": 0.8,
        "line-dasharray": [3, 2],
      },
    },
    {
      id: "zona-bahaya-fill",
      type: "fill",
      source: "zona_bahaya",
      "source-layer": "zona_bahaya",
      paint: {
        "fill-color": [
          "match",
          ["get", "level_aktivitas"],
          4,
          "#dc2626",
          3,
          "#f97316",
          2,
          "#eab308",
          "#38bdf8",
        ],
        "fill-opacity": 0.2,
      },
    },
    {
      id: "zona-bahaya-outline",
      type: "line",
      source: "zona_bahaya",
      "source-layer": "zona_bahaya",
      paint: {
        "line-color": [
          "match",
          ["get", "level_aktivitas"],
          4,
          "#ef4444",
          3,
          "#fb923c",
          2,
          "#facc15",
          "#38bdf8",
        ],
        "line-width": 2.2,
        "line-dasharray": [4, 3],
      },
    },
    {
      id: "ruas-casing",
      type: "line",
      source: "ruas_jalan",
      "source-layer": "ruas_jalan",
      layout: { "line-cap": "round", "line-join": "round" },
      paint: {
        "line-color": "#020617",
        "line-opacity": 0.85,
        "line-width": ["interpolate", ["linear"], ["zoom"], 10, 5.5, 14, 10],
      },
    },
    {
      id: "ruas-line",
      type: "line",
      source: "ruas_jalan",
      "source-layer": "ruas_jalan",
      layout: { "line-cap": "round", "line-join": "round" },
      paint: {
        "line-color": [
          "match",
          ["get", "kelas_kerentanan"],
          "kritis",
          "#ef4444",
          "tinggi",
          "#f97316",
          "sedang",
          "#facc15",
          "#22c55e",
        ],
        "line-width": ["interpolate", ["linear"], ["zoom"], 10, 3.2, 14, 6.5],
      },
    },
    {
      id: "ruas-bridge-marker",
      type: "line",
      source: "ruas_jalan",
      "source-layer": "ruas_jalan",
      filter: ["==", ["get", "is_jembatan_kritis"], true],
      paint: {
        "line-color": "#ffffff",
        "line-width": 1.8,
        "line-dasharray": [2, 2],
      },
    },
    {
      id: "rute-evakuasi-line",
      type: "line",
      source: "rute_evakuasi",
      layout: { "line-cap": "round", "line-join": "round" },
      paint: {
        "line-color": "#22d3ee",
        "line-width": 5.5,
        "line-opacity": 0.95,
      },
    },
    {
      id: "simulasi-cut-line",
      type: "line",
      source: "simulasi_highlight",
      layout: { "line-cap": "round", "line-join": "round" },
      paint: {
        "line-color": "#ff1744",
        "line-width": 7.5,
        "line-dasharray": [1.5, 1.5],
      },
    },
    {
      id: "fasilitas-circle",
      type: "circle",
      source: "fasilitas",
      "source-layer": "fasilitas",
      paint: {
        "circle-radius": ["interpolate", ["linear"], ["zoom"], 10, 6, 14, 9],
        "circle-color": [
          "match",
          ["get", "kategori"],
          "faskes",
          "#2563eb",
          "evakuasi",
          "#10b981",
          "posko",
          "#9333ea",
          "logistik",
          "#f59e0b",
          "#cbd5e1",
        ],
        "circle-stroke-color": "#ffffff",
        "circle-stroke-width": 2.2,
      },
    },
    {
      id: "gunung-halo",
      type: "circle",
      source: "gunung_api",
      "source-layer": "gunung_api",
      paint: {
        "circle-radius": 18,
        "circle-color": "#ef4444",
        "circle-opacity": 0.34,
      },
    },
    {
      id: "gunung-circle",
      type: "circle",
      source: "gunung_api",
      "source-layer": "gunung_api",
      paint: {
        "circle-radius": 9,
        "circle-color": [
          "match",
          ["get", "level_aktivitas"],
          4,
          "#dc2626",
          3,
          "#f97316",
          2,
          "#eab308",
          "#38bdf8",
        ],
        "circle-stroke-color": "#ffffff",
        "circle-stroke-width": 2.4,
      },
    }
  );

  return {
    version: 8,
    name: "SIMPUL Decision Support Satellite Map",
    sources,
    layers,
  };
}

function setBasemap(mode) {
  state.activeBasemap = mode;
  document.querySelectorAll("[data-basemap]").forEach((btn) => {
    btn.classList.toggle("active", btn.dataset.basemap === mode);
  });
  for (const [key, layerIds] of Object.entries(BASEMAP_LAYERS)) {
    const vis = key === mode ? "visible" : "none";
    for (const lid of layerIds) {
      if (state.map?.getLayer(lid)) {
        state.map.setLayoutProperty(lid, "visibility", vis);
      }
    }
  }
}

function getScopedDesa() {
  if (state.activeRegion === "ALL") return state.desaList;
  return state.desaList.filter((d) => d.kode_gunung_terdekat === state.activeRegion);
}

function getScopedRuas() {
  if (state.activeRegion === "ALL") return state.ruasList;
  return state.ruasList.filter((r) => r.kode_gunung_terdekat === state.activeRegion);
}

function updateQuickRoadDropdown() {
  const selRuas = document.getElementById("quick-road-select");
  const scoped = getScopedRuas();
  selRuas.innerHTML =
    '<option value="">+ Tambah ruas jalan ke simulasi…</option>' +
    scoped
      .map(
        (r) =>
          `<option value="${r.ruas_id}">#${r.ruas_id} ${r.nama} (Skor ${r.skor_kerentanan}${r.is_jembatan_kritis ? " • Jembatan Kritis" : ""})</option>`
      )
      .join("");
}

function setRegion(regionCode, shouldFly = true) {
  const code = REGION_VIEWS[regionCode] ? regionCode : "ALL";
  state.activeRegion = code;

  document.querySelectorAll("[data-region]").forEach((btn) => {
    btn.classList.toggle("active", btn.dataset.region === code);
  });

  const selGunung = document.getElementById("select-gunung-focus");
  if (code !== "ALL" && selGunung) {
    selGunung.value = code;
    updateMagmaPanel(code);
  } else if (state.gunungList.length > 0) {
    updateMagmaPanel(state.gunungList[0].kode_gunung);
  }

  document.getElementById("aoi-name").textContent = REGION_VIEWS[code].label;
  document.getElementById("left-desa-count").textContent = `${getScopedDesa().length} desa`;
  document.getElementById("left-ruas-count").textContent = `${getScopedRuas().length} ruas`;

  updateQuickRoadDropdown();
  if (!state.lastSimulation) updateTopKpis(null);
  renderRightTable();

  if (shouldFly && state.map) {
    const v = REGION_VIEWS[code];
    state.map.flyTo({ center: v.center, zoom: v.zoom, duration: 1100 });
  }
}

function updateTopKpis(simData = null) {
  const kpiExposed = document.getElementById("kpi-exposed");
  const kpiExposedLabel = document.getElementById("kpi-exposed-label");
  const kpiRoads = document.getElementById("kpi-critical-roads");
  const kpiRoadsLabel = document.getElementById("kpi-roads-label");
  const kpiFac = document.getElementById("kpi-facilities");
  const kpiFacLabel = document.getElementById("kpi-facilities-label");

  if (simData && simData.ringkasan) {
    const r = simData.ringkasan;
    const totalAffected = (r.jiwa_terisolasi || 0) + (r.jiwa_terdampak_detour || 0);
    kpiExposed.textContent = fmtNum(totalAffected);
    kpiExposed.classList.toggle("alert", (r.jiwa_terisolasi || 0) > 0);
    kpiExposedLabel.textContent =
      r.jiwa_terisolasi > 0
        ? `Affected (${fmtNum(r.jiwa_terisolasi)} isolated)`
        : "Population affected";

    kpiRoads.textContent = fmtNum(r.jumlah_ruas_terputus);
    kpiRoads.classList.add("alert");
    kpiRoadsLabel.textContent = "Disrupted roads";

    kpiFac.textContent = fmtNum(r.fasilitas_terputus);
    kpiFac.classList.toggle("alert", (r.fasilitas_terputus || 0) > 0);
    kpiFacLabel.textContent = "Facilities disconnected";
    return;
  }

  const ring = state.meta?.ringkasan || {};
  const scopedDesa = getScopedDesa();
  const scopedRuas = getScopedRuas();
  const highRiskPop = scopedDesa
    .filter((d) => Number(d.skor_risiko) >= 65)
    .reduce((acc, d) => acc + Number(d.populasi || 0), 0);
  const totalScopedPop = scopedDesa.reduce((acc, d) => acc + Number(d.populasi || 0), 0);
  const criticalCount = scopedRuas.filter((r) => r.kelas_kerentanan === "kritis" || r.is_jembatan_kritis).length;

  kpiExposed.textContent = fmtNum(highRiskPop || totalScopedPop || ring.total_populasi || 0);
  kpiExposed.classList.remove("alert");
  kpiExposedLabel.textContent = "Potentially exposed";

  kpiRoads.textContent = fmtNum(criticalCount || ring.ruas_kritis || 0);
  kpiRoads.classList.remove("alert");
  kpiRoadsLabel.textContent = "Critical roads";

  const facApprox = state.activeRegion === "ALL" ? ring.jumlah_fasilitas || 0 : Math.max(3, Math.round(scopedRuas.length / 3));
  kpiFac.textContent = fmtNum(facApprox);
  kpiFac.classList.remove("alert");
  kpiFacLabel.textContent = "Facilities at risk";
}

function updateSelectedRuasUI() {
  const entries = Array.from(state.selectedRuas.values());
  const valEl = document.getElementById("selected-infra-value");
  const miniEl = document.getElementById("selected-road-mini");
  const btnRun = document.getElementById("btn-run-sim");
  const btnReset = document.getElementById("btn-reset-sim");
  const statusPill = document.getElementById("sim-status-pill");

  btnRun.disabled = entries.length === 0;
  btnReset.classList.toggle("hidden", entries.length === 0 && !state.lastSimulation);

  if (entries.length === 0) {
    valEl.innerHTML = '<span class="muted-placeholder">Belum ada ruas dipilih (klik ruas di peta)</span>';
    miniEl.textContent = "Klik ruas di peta untuk memilih";
    if (!state.lastSimulation) {
      statusPill.className = "status-pill status-normal";
      statusPill.textContent = "Normal operation";
    }
  } else {
    valEl.innerHTML = entries
      .map(
        (r) => `
        <span class="selected-chip-light">
          <span>${r.nama}</span>
          <button type="button" data-remove-ruas="${r.ruas_id}" title="Hapus">&times;</button>
        </span>
      `
      )
      .join("");
    miniEl.textContent = `${entries.length} ruas dipilih: ${entries.map((e) => `#${e.ruas_id}`).join(", ")}`;

    if (!state.lastSimulation) {
      statusPill.className = "status-pill status-pending";
      statusPill.textContent = `Ready (${entries.length} road${entries.length > 1 ? "s" : ""} selected)`;
    }
  }

  valEl.querySelectorAll("[data-remove-ruas]").forEach((btn) => {
    btn.addEventListener("click", () => {
      state.selectedRuas.delete(Number(btn.dataset.removeRuas));
      updateSelectedRuasUI();
    });
  });

  // Update GeoJSON highlight on map
  const features = [];
  for (const r of entries) {
    const feat = state.ruasGeoJsonIndex.get(r.ruas_id);
    if (feat) features.push(feat);
  }
  const src = state.map?.getSource("simulasi_highlight");
  if (src) src.setData({ type: "FeatureCollection", features });
}

function toggleRuasSelection(ruasId, nama) {
  const id = Number(ruasId);
  if (state.selectedRuas.has(id)) {
    state.selectedRuas.delete(id);
  } else {
    state.selectedRuas.set(id, { ruas_id: id, nama: nama || `Ruas #${id}` });
  }
  updateSelectedRuasUI();
}

function renderImpactAnalysis(data) {
  state.lastSimulation = data;
  const r = data.ringkasan;

  const statusPill = document.getElementById("sim-status-pill");
  statusPill.className = "status-pill status-disrupted";
  statusPill.textContent = "Road disrupted";

  const isolatedList = (data.detail_desa || []).filter((d) => d.status === "terisolasi");
  const detourList = (data.detail_desa || []).filter((d) => d.status === "detour");

  const elSet = document.getElementById("impact-settlements");
  if (isolatedList.length > 0) {
    elSet.className = "impact-val danger";
    elSet.textContent = `${isolatedList.length} desa terisolasi (${isolatedList.map((d) => d.nama).join(", ")})`;
  } else if (detourList.length > 0) {
    elSet.className = "impact-val";
    elSet.textContent = `0 terisolasi, ${detourList.length} desa terdampak detour (${detourList.map((d) => d.nama).join(", ")})`;
  } else {
    elSet.className = "impact-val ok";
    elSet.textContent = "Tidak ada desa yang terisolasi";
  }

  const elPop = document.getElementById("impact-population");
  const totalPop = (r.jiwa_terisolasi || 0) + (r.jiwa_terdampak_detour || 0);
  elPop.className = r.jiwa_terisolasi > 0 ? "impact-val danger" : "impact-val";
  elPop.textContent =
    totalPop > 0
      ? `${fmtNum(r.jiwa_terisolasi)} jiwa terisolasi, ${fmtNum(r.jiwa_terdampak_detour)} jiwa terdampak detour (Skor dampak: ${r.skor_dampak_skenario} / ${r.kelas_dampak})`
      : "0 jiwa terdampak signifikan";

  const elFac = document.getElementById("impact-facilities");
  const facs = data.detail_fasilitas_terputus || [];
  elFac.className = facs.length > 0 ? "impact-val danger" : "impact-val ok";
  elFac.textContent =
    facs.length > 0
      ? `${facs.length} fasilitas terputus (${facs.map((f) => f.nama).join(", ")})`
      : "Seluruh faskes & posko utama masih terhubung";

  const elRoutes = document.getElementById("impact-routes");
  if (isolatedList.length > 0 && detourList.length === 0) {
    elRoutes.className = "impact-val danger";
    elRoutes.textContent = `Tidak tersedia rute alternatif untuk ${isolatedList.map((d) => d.nama).join(", ")} (komponen graf terpecah ${r.komponen_terpisah_awal} → ${r.komponen_terpisah_akhir})`;
  } else if (detourList.length > 0) {
    elRoutes.className = "impact-val";
    elRoutes.textContent = `Tersedia dengan tambahan jarak rata-rata +${fmtMeters(r.delta_jarak_rata_m)} (maks +${fmtMeters(r.delta_jarak_maks_m)})`;
  } else {
    elRoutes.className = "impact-val ok";
    elRoutes.textContent = "Rute alternatif penuh tersedia tanpa hambatan berarti";
  }

  updateTopKpis(data);
  renderRightTable();
  document.getElementById("btn-reset-sim").classList.remove("hidden");
}

function resetSimulation() {
  state.selectedRuas.clear();
  state.lastSimulation = null;
  updateSelectedRuasUI();
  updateTopKpis(null);
  renderRightTable();

  document.getElementById("impact-settlements").className = "impact-val";
  document.getElementById("impact-settlements").textContent =
    "Pilih ruas jalan dan jalankan simulasi untuk menghitung desa terisolasi";
  document.getElementById("impact-population").className = "impact-val";
  document.getElementById("impact-population").textContent = "-";
  document.getElementById("impact-facilities").className = "impact-val";
  document.getElementById("impact-facilities").textContent = "-";
  document.getElementById("impact-routes").className = "impact-val";
  document.getElementById("impact-routes").textContent = "-";

  const ruteSrc = state.map?.getSource("rute_evakuasi");
  if (ruteSrc) ruteSrc.setData({ type: "FeatureCollection", features: [] });
}

async function runSimulation() {
  const ruasIds = Array.from(state.selectedRuas.keys());
  if (ruasIds.length === 0) return;

  const targetMode = document.getElementById("target-mode").value;
  try {
    const data = await fetchJson("/api/simulasi/keterputusan", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({
        ruas_ids: ruasIds,
        target_mode: targetMode,
        simpan_log: true,
      }),
    });
    renderImpactAnalysis(data);
  } catch (err) {
    alert(`Gagal menjalankan simulasi: ${err.message}`);
  }
}

async function runVolcanoRadiusSimulation() {
  const select = document.getElementById("select-gunung-focus");
  const kode = select.value || state.gunungList[0]?.kode_gunung;
  if (!kode) return;
  const volcano = state.gunungList.find((g) => g.kode_gunung === kode);
  const radiusKm = volcano ? Number(volcano.radius_bahaya_km) : 7.0;

  try {
    const targetMode = document.getElementById("target-mode").value;
    const data = await fetchJson("/api/simulasi/radius-gunung", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({
        kode_gunung: kode,
        radius_km: radiusKm,
        target_mode: targetMode,
        simpan_log: true,
      }),
    });

    state.selectedRuas.clear();
    for (const r of data.ruas_terputus || []) {
      state.selectedRuas.set(r.ruas_id, { ruas_id: r.ruas_id, nama: r.nama });
    }
    updateSelectedRuasUI();
    renderImpactAnalysis(data);

    if (volcano) {
      state.map?.flyTo({ center: [volcano.lon, volcano.lat], zoom: 11.4 });
    }
  } catch (err) {
    alert(`Simulasi radius bahaya gagal: ${err.message}`);
  }
}

async function showVillageEvacuationRoute(desaId) {
  try {
    const blocked = Array.from(state.selectedRuas.keys()).join(",");
    const url = blocked
      ? `/api/desa/${encodeURIComponent(desaId)}/rute-evakuasi?blokir_ruas=${blocked}`
      : `/api/desa/${encodeURIComponent(desaId)}/rute-evakuasi`;
    const data = await fetchJson(url);

    const src = state.map?.getSource("rute_evakuasi");
    if (!src) return;
    if (data.terisolasi || !data.rute) {
      src.setData({ type: "FeatureCollection", features: [] });
      alert(`Desa ${data.nama} saat ini TERISOLASI dari titik evakuasi!`);
      return;
    }

    src.setData({
      type: "FeatureCollection",
      features: [
        {
          type: "Feature",
          geometry: data.rute.geojson,
          properties: { desa_id: desaId, jarak_m: data.rute.jarak_m },
        },
      ],
    });
  } catch (err) {
    alert(`Gagal memuat rute evakuasi: ${err.message}`);
  }
}

function renderRightTable() {
  const body = document.getElementById("right-table-body");
  const colTitle = document.getElementById("right-col-title");
  const simByDesa = new Map();
  for (const d of state.lastSimulation?.detail_desa || []) {
    simByDesa.set(d.desa_id, d);
  }

  if (state.rightTab === "desa") {
    colTitle.textContent = "Desa / Permukiman";
    let items = [...getScopedDesa()];
    if (state.desaRiskFilter === "kritis") {
      items = items.filter((d) => Number(d.skor_risiko) >= 75 || simByDesa.get(d.desa_id)?.status === "terisolasi");
    } else if (state.desaRiskFilter === "tinggi") {
      items = items.filter((d) => Number(d.skor_risiko) >= 50);
    }

    if (items.length === 0) {
      body.innerHTML = '<div class="gis-empty">Tidak ada desa sesuai filter.</div>';
      return;
    }

    body.innerHTML = items
      .map((d) => {
        const sim = simByDesa.get(d.desa_id);
        let statusLabel = "Aman";
        let statusCls = "st-ok";
        if (sim?.status === "terisolasi") {
          statusLabel = "Terisolasi";
          statusCls = "st-danger";
        } else if (sim?.status === "detour") {
          statusLabel = "Detour";
          statusCls = "st-warn";
        } else if (Number(d.skor_risiko) >= 75) {
          statusLabel = "Kritis";
          statusCls = "st-danger";
        } else if (Number(d.skor_risiko) >= 50) {
          statusLabel = "Tinggi";
          statusCls = "st-warn";
        }

        return `
          <div class="gis-row" data-type="desa" data-id="${d.desa_id}" data-lon="${d.lon}" data-lat="${d.lat}">
            <div class="gis-row-main">
              <div class="gis-row-title"><span class="row-badge-icon">D</span>${d.nama}</div>
              <div class="gis-row-sub">${d.kabupaten || d.kecamatan || "-"} &bull; ${fmtNum(d.populasi)} jiwa</div>
            </div>
            <div class="gis-row-status ${statusCls}">${statusLabel}</div>
          </div>
        `;
      })
      .join("");
  } else if (state.rightTab === "ruas") {
    colTitle.textContent = "Ruas Jalan";
    body.innerHTML = getScopedRuas()
      .map((r) => {
        const isSelected = state.selectedRuas.has(Number(r.ruas_id));
        let statusLabel = r.kelas_kerentanan;
        let statusCls = "st-ok";
        if (isSelected) {
          statusLabel = "Terputus";
          statusCls = "st-danger";
        } else if (r.kelas_kerentanan === "kritis") {
          statusCls = "st-danger";
        } else if (r.kelas_kerentanan === "tinggi" || r.kelas_kerentanan === "sedang") {
          statusCls = "st-warn";
        }

        return `
          <div class="gis-row" data-type="ruas" data-id="${r.ruas_id}" data-nama="${r.nama}" data-lon="${r.mid_lon}" data-lat="${r.mid_lat}">
            <div class="gis-row-main">
              <div class="gis-row-title"><span class="row-badge-icon road">R</span>${r.nama}</div>
              <div class="gis-row-sub">Skor ${r.skor_kerentanan} &bull; ${fmtMeters(r.panjang_m)}</div>
            </div>
            <div class="gis-row-status ${statusCls}">${statusLabel}</div>
          </div>
        `;
      })
      .join("");
  } else {
    colTitle.textContent = "Gunung Api MAGMA";
    body.innerHTML = state.gunungList
      .map((g) => {
        const cls = g.level_aktivitas >= 3 ? "st-danger" : g.level_aktivitas === 2 ? "st-warn" : "st-ok";
        return `
          <div class="gis-row" data-type="gunung" data-id="${g.kode_gunung}" data-lon="${g.lon}" data-lat="${g.lat}">
            <div class="gis-row-main">
              <div class="gis-row-title"><span class="row-badge-icon volc">G</span>${g.nama}</div>
              <div class="gis-row-sub">Radius ${g.radius_bahaya_km} km &bull; ${fmtNum(g.elevasi_mdpl)} mdpl</div>
            </div>
            <div class="gis-row-status ${cls}">Lvl ${g.level_aktivitas}</div>
          </div>
        `;
      })
      .join("");
  }

  body.querySelectorAll(".gis-row").forEach((row) => {
    row.addEventListener("click", () => {
      const lon = Number(row.dataset.lon);
      const lat = Number(row.dataset.lat);
      if (!Number.isNaN(lon) && !Number.isNaN(lat)) {
        state.map?.flyTo({ center: [lon, lat], zoom: row.dataset.type === "gunung" ? 11.2 : 13.0 });
      }
      if (row.dataset.type === "ruas") {
        toggleRuasSelection(Number(row.dataset.id), row.dataset.nama);
        renderRightTable();
      } else if (row.dataset.type === "desa") {
        showVillageEvacuationRoute(row.dataset.id);
      } else if (row.dataset.type === "gunung") {
        setRegion(row.dataset.id, true);
      }
    });
  });
}

function updateMagmaPanel(kodeGunung) {
  const g = state.gunungList.find((item) => item.kode_gunung === kodeGunung) || state.gunungList[0];
  if (!g) return;

  document.getElementById("magma-level-pill").textContent = `Level ${g.level_aktivitas}`;
  document.getElementById("magma-summary-text").textContent =
    g.rekomendasi || g.laporan_terakhir || `${g.nama} (${g.status_aktivitas}) - radius ${g.radius_bahaya_km} km.`;
  const btn = document.getElementById("btn-sim-volcano");
  btn.disabled = false;
  btn.textContent = `Simulasi Radius ${g.radius_bahaya_km} km (${g.kode_gunung})`;
}

function applyLayerVisibility(groupKey, visible) {
  state.layerVisibility[groupKey] = visible;
  const vis = visible ? "visible" : "none";
  for (const lid of LAYER_GROUPS[groupKey] || []) {
    if (state.map?.getLayer(lid)) {
      state.map.setLayoutProperty(lid, "visibility", vis);
    }
  }
}

async function loadInitialData() {
  try {
    const [health, meta, gunungData, prioRuas, prioDesa, ruasGeo] = await Promise.all([
      fetchJson("/api/health"),
      fetchJson("/api/meta"),
      fetchJson("/api/gunung-api"),
      fetchJson("/api/prioritas/ruas?limit=100"),
      fetchJson("/api/prioritas/desa?limit=100"),
      fetchJson("/api/layers/ruas_jalan.geojson"),
    ]);

    state.meta = meta;
    state.gunungList = gunungData.items || [];
    state.ruasList = prioRuas.items || [];
    state.desaList = prioDesa.items || [];

    state.ruasGeoJsonIndex.clear();
    for (const feat of ruasGeo.features || []) {
      const rid = Number(feat.properties?.ruas_id ?? feat.id);
      if (!Number.isNaN(rid)) state.ruasGeoJsonIndex.set(rid, feat);
    }

    const healthPill = document.getElementById("health-dot-pill");
    const healthText = document.getElementById("health-text");
    if (health.status === "ok") {
      healthPill.classList.add("online");
      healthText.textContent = "Live PostGIS";
    } else {
      healthPill.classList.add("error");
      healthText.textContent = "Degraded";
    }

    if (meta.aoi) {
      document.getElementById("aoi-name").textContent = meta.aoi.nama;
    }

    document.getElementById("left-desa-count").textContent = `${state.desaList.length} desa`;
    document.getElementById("left-ruas-count").textContent = `${state.ruasList.length} ruas`;

    // Dropdown gunung api
    const selGunung = document.getElementById("select-gunung-focus");
    selGunung.innerHTML = state.gunungList
      .map((g) => `<option value="${g.kode_gunung}">${g.nama} — ${g.kabupaten || g.provinsi} (${g.status_aktivitas})</option>`)
      .join("");

    setRegion("MER", false);
  } catch (err) {
    console.error("Gagal memuat data awal SIMPUL:", err);
    document.getElementById("health-dot-pill").classList.add("error");
    document.getElementById("health-text").textContent = "Offline";
  }
}

function setupMapInteractions(map) {
  for (const lid of ["ruas-line", "fasilitas-circle", "gunung-circle", "desa-fill"]) {
    map.on("mouseenter", lid, () => {
      map.getCanvas().style.cursor = "pointer";
    });
    map.on("mouseleave", lid, () => {
      map.getCanvas().style.cursor = "";
    });
  }

  map.on("click", "ruas-line", (e) => {
    const feat = e.features?.[0];
    if (!feat) return;
    const p = feat.properties;

    if (state.pickMode) {
      toggleRuasSelection(p.ruas_id, p.nama);
      renderRightTable();
      return;
    }

    const popup = new maplibregl.Popup()
      .setLngLat(e.lngLat)
      .setHTML(
        `
        <div class="popup-title">${p.nama}</div>
        <div class="popup-grid">
          <span class="popup-label">ID Ruas</span><span>#${p.ruas_id}</span>
          <span class="popup-label">Kelas</span><span>${p.kelas_jalan}</span>
          <span class="popup-label">Kerentanan</span><span><strong>${p.skor_kerentanan}</strong> (${p.kelas_kerentanan})</span>
          <span class="popup-label">Jiwa Terisolasi</span><span>${fmtNum(Number(p.jiwa_terisolasi))} jiwa</span>
        </div>
        <button id="popup-add-sim" class="popup-btn">Pilih untuk Simulasi Putus</button>
      `
      )
      .addTo(map);
    popup.getElement().querySelector("#popup-add-sim")?.addEventListener("click", () => {
      toggleRuasSelection(p.ruas_id, p.nama);
      renderRightTable();
      popup.remove();
    });
  });

  map.on("click", "gunung-circle", (e) => {
    const feat = e.features?.[0];
    if (!feat) return;
    const p = feat.properties;
    const popup = new maplibregl.Popup()
      .setLngLat(e.lngLat)
      .setHTML(
        `
        <div class="popup-title">${p.nama} (${p.kode_gunung})</div>
        <div class="popup-grid">
          <span class="popup-label">Status</span><span><strong>${p.status_aktivitas}</strong></span>
          <span class="popup-label">Elevasi</span><span>${fmtNum(Number(p.elevasi_mdpl))} mdpl</span>
          <span class="popup-label">Radius Bahaya</span><span>${p.radius_bahaya_km} km</span>
        </div>
        <button id="popup-sim-volc" class="popup-btn">Simulasi Radius ${p.radius_bahaya_km} km</button>
      `
      )
      .addTo(map);
    popup.getElement().querySelector("#popup-sim-volc")?.addEventListener("click", () => {
      document.getElementById("select-gunung-focus").value = p.kode_gunung;
      updateMagmaPanel(p.kode_gunung);
      runVolcanoRadiusSimulation();
      popup.remove();
    });
  });

  map.on("click", "fasilitas-circle", (e) => {
    const feat = e.features?.[0];
    if (!feat) return;
    const p = feat.properties;
    new maplibregl.Popup()
      .setLngLat(e.lngLat)
      .setHTML(
        `
        <div class="popup-title">${p.nama}</div>
        <div class="popup-grid">
          <span class="popup-label">Kategori</span><span>${p.kategori} (${p.subkategori || "-"})</span>
          <span class="popup-label">Kapasitas</span><span>${fmtNum(Number(p.kapasitas || 0))} orang</span>
        </div>
      `
      )
      .addTo(map);
  });

  map.on("click", "desa-fill", (e) => {
    const topHits = map.queryRenderedFeatures(e.point, {
      layers: ["ruas-line", "fasilitas-circle", "gunung-circle"],
    });
    if (topHits.length > 0) return;

    const feat = e.features?.[0];
    if (!feat) return;
    const p = feat.properties;
    const popup = new maplibregl.Popup()
      .setLngLat(e.lngLat)
      .setHTML(
        `
        <div class="popup-title">Desa ${p.nama}</div>
        <div class="popup-grid">
          <span class="popup-label">Kecamatan</span><span>${p.kecamatan || "-"}</span>
          <span class="popup-label">Populasi</span><span>${fmtNum(Number(p.populasi))} jiwa</span>
          <span class="popup-label">Skor Risiko</span><span><strong>${p.skor_risiko}</strong></span>
        </div>
        <button id="popup-evac-route" class="popup-btn">Tampilkan Rute Evakuasi</button>
      `
      )
      .addTo(map);
    popup.getElement().querySelector("#popup-evac-route")?.addEventListener("click", () => {
      showVillageEvacuationRoute(p.desa_id);
      popup.remove();
    });
  });
}

function setupControls() {
  // Right panel tabs
  document.querySelectorAll(".r-tab").forEach((btn) => {
    btn.addEventListener("click", () => {
      state.rightTab = btn.dataset.rtab;
      document.querySelectorAll(".r-tab").forEach((b) => b.classList.toggle("active", b === btn));
      renderRightTable();
    });
  });

  // Left village risk filter pills
  document.querySelectorAll("#filter-desa-risk .gis-pill").forEach((btn) => {
    btn.addEventListener("click", () => {
      state.desaRiskFilter = btn.dataset.risk;
      document
        .querySelectorAll("#filter-desa-risk .gis-pill")
        .forEach((b) => b.classList.toggle("active", b === btn));
      state.rightTab = "desa";
      document.querySelectorAll(".r-tab").forEach((b) => b.classList.toggle("active", b.dataset.rtab === "desa"));
      renderRightTable();
    });
  });

  // Pick mode toggle (left button + map toolbar button)
  const syncPickUI = () => {
    document.getElementById("btn-pick-mode").classList.toggle("active", state.pickMode);
    document.getElementById("tb-select").classList.toggle("active", state.pickMode);
  };
  document.getElementById("btn-pick-mode").addEventListener("click", () => {
    state.pickMode = !state.pickMode;
    syncPickUI();
  });
  document.getElementById("tb-select").addEventListener("click", () => {
    state.pickMode = !state.pickMode;
    syncPickUI();
  });

  // Region switcher pills (Semua Indonesia / Merapi / Semeru / Sinabung / Kelud / Agung)
  document.querySelectorAll("[data-region]").forEach((btn) => {
    btn.addEventListener("click", () => setRegion(btn.dataset.region, true));
  });

  // Select all critical bridges in active region quickly
  document.getElementById("btn-select-bridges").addEventListener("click", () => {
    for (const r of getScopedRuas()) {
      if (r.is_jembatan_kritis) {
        state.selectedRuas.set(Number(r.ruas_id), { ruas_id: Number(r.ruas_id), nama: r.nama });
      }
    }
    updateSelectedRuasUI();
    renderRightTable();
  });

  // Quick dropdown to add a road to simulation
  document.getElementById("quick-road-select").addEventListener("change", (e) => {
    const rid = Number(e.target.value);
    if (!rid) return;
    const found = state.ruasList.find((r) => Number(r.ruas_id) === rid);
    state.selectedRuas.set(rid, { ruas_id: rid, nama: found?.nama || `Ruas #${rid}` });
    e.target.value = "";
    updateSelectedRuasUI();
    renderRightTable();
  });

  // Volcano selector & simulation triggers
  document.getElementById("select-gunung-focus").addEventListener("change", (e) => {
    setRegion(e.target.value, true);
  });
  document.getElementById("btn-sim-volcano").addEventListener("click", runVolcanoRadiusSimulation);
  document.getElementById("tb-volcano").addEventListener("click", runVolcanoRadiusSimulation);

  // Evacuation route toolbar button (top-risk village in active region)
  document.getElementById("tb-route").addEventListener("click", () => {
    const topDesa = getScopedDesa()[0];
    if (topDesa) {
      state.map?.flyTo({ center: [topDesa.lon, topDesa.lat], zoom: 12.2 });
      showVillageEvacuationRoute(topDesa.desa_id);
    }
  });

  // Reset & Run buttons
  document.getElementById("btn-run-sim").addEventListener("click", runSimulation);
  document.getElementById("btn-reset-sim").addEventListener("click", resetSimulation);
  document.getElementById("tb-reset").addEventListener("click", resetSimulation);

  // Fit AOI (active region)
  document.getElementById("btn-fit-aoi").addEventListener("click", () => {
    const v = REGION_VIEWS[state.activeRegion] || REGION_VIEWS.ALL;
    state.map?.flyTo({ center: v.center, zoom: v.zoom });
  });

  // Bottom color-coded layer pills (Hazard zone / Road network / Settlements)
  document.querySelectorAll("[data-layer-pill]").forEach((btn) => {
    btn.addEventListener("click", () => {
      const key = btn.dataset.layerPill;
      const nextVis = !state.layerVisibility[key];
      btn.classList.toggle("active", nextVis);
      applyLayerVisibility(key, nextVis);
    });
  });

  // Facilities checkbox
  document.getElementById("chk-fasilitas").addEventListener("change", (e) => {
    applyLayerVisibility("fasilitas", e.target.checked);
  });

  // Basemap switcher buttons (Satelit / Dark / OSM)
  document.querySelectorAll("[data-basemap]").forEach((btn) => {
    btn.addEventListener("click", () => setBasemap(btn.dataset.basemap));
  });
}

async function init() {
  setupControls();

  const protocol = new pmtiles.Protocol();
  maplibregl.addProtocol("pmtiles", protocol.tile);

  await checkLocalPmtiles();
  await loadInitialData();

  const aoi = state.meta?.aoi;
  const center = aoi ? [aoi.center_lon, aoi.center_lat] : [110.435, -7.635];
  const zoom = aoi ? aoi.default_zoom : 11.4;

  const map = new maplibregl.Map({
    container: "map",
    style: buildMapStyle(window.location.origin),
    center,
    zoom,
    attributionControl: true,
  });

  map.addControl(new maplibregl.NavigationControl(), "bottom-left");
  map.addControl(new maplibregl.ScaleControl({ maxWidth: 110, unit: "metric" }), "bottom-right");

  map.on("load", () => {
    setupMapInteractions(map);
  });

  state.map = map;
}

init();
