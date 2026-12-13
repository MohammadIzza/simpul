"""
Mesin graf jalan SIMPUL (networkx, dalam memori).

Langkah analisis yang diimplementasikan di sini (lihat dokumen spesifikasi):
- Langkah 1 (muat): graf tak berarah sederhana; sisi paralel u–v disimpan sebagai daftar
  ruas, bobot = waktu tempuh terkecil. Sisi dengan dua ruas paralel tidak pernah memutus graf.
- Langkah 3: Dijkstra multi-sumber berlabel per jenis fasilitas (waktu + fasilitas terdekat).
- Langkah 4: simulasi satu ruas putus tanpa menyalin graf.
- Langkah 5: pra-hitung dampak semua graph bridge sekaligus lewat hutan komponen
  2-edge-connected (O(V + E)).

Modul ini murni (tanpa I/O basis data) sehingga dapat diuji langsung; pemuatan dari
PostGIS ada di `app.analisis`.
"""

from __future__ import annotations

import heapq
import logging
import time
from collections import OrderedDict, defaultdict, deque
from dataclasses import dataclass, field
from typing import Any, Iterable

import networkx as nx

logger = logging.getLogger("simpul.graf")

JENIS_FASILITAS = (
    "rumah_sakit",
    "puskesmas",
    "klinik",
    "sekolah",
    "titik_kumpul",
    "shelter",
    "kantor_pemerintah",
)
JENIS_DEFAULT = ("rumah_sakit", "puskesmas", "titik_kumpul")

# Ruas akses dari titik permukiman ke node jalan ditempuh 15 km/jam [ASUMSI]
KECEPATAN_AKSES_MS = 15.0 / 3.6
# Ambang waktu tempuh dasar per jenis fasilitas [ASUMSI]
AMBANG_WAKTU_S = {"puskesmas": 30 * 60, "rumah_sakit": 60 * 60, "klinik": 30 * 60, "titik_kumpul": 30 * 60}
# Status desa terisolasi penuh bila porsi >= 0,9 [ASUMSI]
AMBANG_PORSI_PENUH = 0.9
# Perubahan waktu di bawah ini dianggap nol (pembulatan float)
EPS_WAKTU_S = 1.0


def kunci_sisi(u: int, v: int) -> tuple[int, int]:
    return (u, v) if u <= v else (v, u)


def dijkstra_berlabel(
    G: nx.Graph,
    sumber: dict[int, int],
    sisi_hilang: tuple[int, int] | None = None,
    bobot_ganti: float | None = None,
) -> tuple[dict[int, float], dict[int, int]]:
    """
    Dijkstra multi-sumber yang juga mengembalikan label (ID fasilitas terdekat) per node.

    sumber      : {node_id: fasilitas_id}
    sisi_hilang : sisi (u, v) yang dianggap putus. Bila `bobot_ganti` diisi, sisi itu tidak
                  dihapus tetapi bobotnya diganti (kasus ruas paralel).
    """
    adj = G._adj  # akses langsung untuk kecepatan
    jarak: dict[int, float] = {}
    label: dict[int, int] = {}
    heap: list[tuple[float, int, int]] = []
    for node, fid in sumber.items():
        if node in adj:
            heapq.heappush(heap, (0.0, node, fid))
    su, sv = sisi_hilang if sisi_hilang else (None, None)
    while heap:
        d, n, fid = heapq.heappop(heap)
        if n in jarak:
            continue
        jarak[n] = d
        label[n] = fid
        for m, attr in adj[n].items():
            if m in jarak:
                continue
            w = attr["w"]
            if sisi_hilang is not None and ((n == su and m == sv) or (n == sv and m == su)):
                if bobot_ganti is None:
                    continue
                w = bobot_ganti
            heapq.heappush(heap, (d + w, m, fid))
    return jarak, label


@dataclass
class Titik:
    """Titik populasi; hanya titik yang punya akses jalan yang masuk analisis graf."""

    id: int
    kode_desa: str
    populasi: float
    node: int
    akses_s: float


@dataclass
class Fasilitas:
    id: int
    jenis: str
    nama: str
    bobot_kritis: int
    node: int | None


@dataclass
class Desa:
    kode_desa: str
    nama: str
    kecamatan: str | None
    kabupaten: str | None
    penduduk: float
    penduduk_tanpa_akses_jalan: float = 0.0


@dataclass
class _Agregat:
    """Jumlah per himpunan node: penduduk, node, fasilitas per jenis, bobot kritis per jenis."""

    pop: float = 0.0
    nodes: int = 0
    fas: dict[str, int] = field(default_factory=dict)
    bobot: dict[str, int] = field(default_factory=dict)

    def tambah(self, other: "_Agregat") -> None:
        self.pop += other.pop
        self.nodes += other.nodes
        for k, n in other.fas.items():
            self.fas[k] = self.fas.get(k, 0) + n
        for k, n in other.bobot.items():
            self.bobot[k] = self.bobot.get(k, 0) + n

    def kurang(self, other: "_Agregat") -> "_Agregat":
        return _Agregat(
            pop=self.pop - other.pop,
            nodes=self.nodes - other.nodes,
            fas={k: n - other.fas.get(k, 0) for k, n in self.fas.items()},
            bobot={k: n - other.bobot.get(k, 0) for k, n in self.bobot.items()},
        )


class GrafJalan:
    """Graf jalan + populasi + fasilitas dalam memori, siap untuk simulasi dan pra-hitung."""

    def __init__(self, versi_graf: str = "tidak-diketahui") -> None:
        self.versi_graf = versi_graf
        self.G: nx.Graph = nx.Graph()
        self.ruas_uv: dict[int, tuple[int, int]] = {}
        self.titik: list[Titik] = []
        self.node_titik: dict[int, list[int]] = defaultdict(list)
        self.fasilitas: dict[int, Fasilitas] = {}
        self.node_fas: dict[int, list[int]] = defaultdict(list)
        self.desa: dict[str, Desa] = {}
        self.komponen: dict[int, int] = {}
        self.agregat_komponen: dict[int, _Agregat] = {}
        self.bridges: set[tuple[int, int]] = set()
        self.dasar: dict[str, tuple[dict[int, float], dict[int, int]]] = {}
        self.dimuat_pada: float | None = None
        self.durasi_muat_s: float | None = None
        self._cache: OrderedDict[tuple, dict[str, Any]] = OrderedDict()

    # ------------------------------------------------------------------ Muat
    def bangun(
        self,
        ruas: Iterable[tuple[int, int, int, float]],
        titik: Iterable[dict[str, Any]],
        fasilitas: Iterable[dict[str, Any]],
        desa: Iterable[dict[str, Any]],
    ) -> "GrafJalan":
        """ruas: (ruas_id, u, v, waktu_tempuh_s). Membangun graf dan seluruh struktur dasar."""
        t0 = time.perf_counter()
        G = self.G
        for ruas_id, u, v, w in ruas:
            u, v, w = int(u), int(v), float(w)
            self.ruas_uv[int(ruas_id)] = (u, v)
            if u == v:
                continue  # loop tidak memengaruhi keterhubungan
            if G.has_edge(u, v):
                attr = G[u][v]
                attr["ruas"].append((w, int(ruas_id)))
                attr["ruas"].sort()
                attr["w"] = attr["ruas"][0][0]
            else:
                G.add_edge(u, v, w=w, ruas=[(w, int(ruas_id))])

        for d in desa:
            self.desa[d["kode_desa"]] = Desa(
                kode_desa=d["kode_desa"],
                nama=d["nama"],
                kecamatan=d.get("kecamatan"),
                kabupaten=d.get("kabupaten"),
                penduduk=float(d.get("penduduk") or 0),
            )

        for t in titik:
            node = t.get("node_id")
            pop = float(t.get("populasi") or 0)
            if pop <= 0:
                continue
            if node is None or t.get("tanpa_akses_jalan") or node not in G:
                desa_obj = self.desa.get(t["kode_desa"])
                if desa_obj:
                    desa_obj.penduduk_tanpa_akses_jalan += pop
                continue
            idx = len(self.titik)
            self.titik.append(
                Titik(
                    id=int(t["id"]),
                    kode_desa=t["kode_desa"],
                    populasi=pop,
                    node=int(node),
                    akses_s=float(t.get("jarak_snap_m") or 0) / KECEPATAN_AKSES_MS,
                )
            )
            self.node_titik[int(node)].append(idx)

        for f in fasilitas:
            node = f.get("node_id")
            node = int(node) if node is not None and int(node) in G else None
            fas = Fasilitas(
                id=int(f["id"]),
                jenis=f["jenis"],
                nama=f.get("nama") or f["jenis"].replace("_", " ").title(),
                bobot_kritis=int(f.get("bobot_kritis") or 1),
                node=node,
            )
            self.fasilitas[fas.id] = fas
            if node is not None:
                self.node_fas[node].append(fas.id)

        # Komponen terhubung & agregat per komponen
        for cid, nodes in enumerate(nx.connected_components(G)):
            agg = _Agregat()
            for n in nodes:
                self.komponen[n] = cid
                self._tambah_node(agg, n)
            self.agregat_komponen[cid] = agg

        # Graph bridge: hanya sisi dengan satu ruas (sisi paralel tidak pernah memutus graf)
        self.bridges = {kunci_sisi(u, v) for u, v in nx.bridges(G) if len(G[u][v]["ruas"]) == 1}

        # Kondisi dasar (Langkah 3) untuk semua jenis fasilitas yang ada
        for jenis in JENIS_FASILITAS:
            sumber = self._sumber(jenis)
            if sumber:
                self.dasar[jenis] = dijkstra_berlabel(G, sumber)

        self.durasi_muat_s = round(time.perf_counter() - t0, 2)
        self.dimuat_pada = time.time()
        logger.info(
            "Graf dibangun: %d node, %d sisi, %d ruas, %d bridge, %d titik, %d fasilitas (%.1fs).",
            G.number_of_nodes(), G.number_of_edges(), len(self.ruas_uv), len(self.bridges),
            len(self.titik), len(self.fasilitas), self.durasi_muat_s,
        )
        return self

    def _sumber(self, jenis: str) -> dict[int, int]:
        sumber: dict[int, int] = {}
        for fid, f in self.fasilitas.items():
            if f.jenis == jenis and f.node is not None and f.node not in sumber:
                sumber[f.node] = fid
        return sumber

    def _tambah_node(self, agg: _Agregat, n: int) -> None:
        agg.nodes += 1
        for idx in self.node_titik.get(n, ()):
            agg.pop += self.titik[idx].populasi
        for fid in self.node_fas.get(n, ()):
            f = self.fasilitas[fid]
            agg.fas[f.jenis] = agg.fas.get(f.jenis, 0) + 1
            agg.bobot[f.jenis] = agg.bobot.get(f.jenis, 0) + f.bobot_kritis

    # --------------------------------------------------------------- Ringkas
    def stats(self) -> dict[str, Any]:
        return {
            "termuat": self.G.number_of_nodes() > 0,
            "versi_graf": self.versi_graf,
            "node": self.G.number_of_nodes(),
            "sisi": self.G.number_of_edges(),
            "ruas": len(self.ruas_uv),
            "graph_bridge": len(self.bridges),
            "titik_populasi": len(self.titik),
            "fasilitas": len(self.fasilitas),
            "desa": len(self.desa),
            "durasi_muat_s": self.durasi_muat_s,
        }

    def is_graph_bridge(self, ruas_id: int) -> bool:
        uv = self.ruas_uv.get(ruas_id)
        return bool(uv) and kunci_sisi(*uv) in self.bridges

    def waktu_titik(self, idx: int, jenis: str, jarak: dict[int, float] | None = None) -> float | None:
        t = self.titik[idx]
        d = (jarak if jarak is not None else self.dasar.get(jenis, ({}, {}))[0]).get(t.node)
        return None if d is None else d + t.akses_s

    # ------------------------------------------------------- Akses dasar desa
    def akses_dasar_desa(self) -> list[dict[str, Any]]:
        """Langkah 3: per desa & jenis, waktu rata-rata berbobot penduduk, porsi dalam ambang, tanpa jalur."""
        acc: dict[tuple[str, str], list[float]] = defaultdict(lambda: [0.0, 0.0, 0.0, 0.0])
        for jenis in JENIS_FASILITAS:
            jarak = self.dasar.get(jenis, ({}, {}))[0]
            ambang = AMBANG_WAKTU_S.get(jenis)
            for idx, t in enumerate(self.titik):
                a = acc[(t.kode_desa, jenis)]
                d = jarak.get(t.node)
                if d is None:
                    a[3] += t.populasi
                    continue
                waktu = d + t.akses_s
                a[0] += t.populasi * waktu
                a[1] += t.populasi
                if ambang is not None and waktu <= ambang:
                    a[2] += t.populasi
        out = []
        for (kode, jenis), (sum_tw, pop, dalam, tanpa) in acc.items():
            ambang = AMBANG_WAKTU_S.get(jenis)
            out.append(
                {
                    "kode_desa": kode,
                    "jenis": jenis,
                    "waktu_rata2_s": sum_tw / pop if pop else None,
                    "porsi_dalam_ambang": (dalam / pop) if (pop and ambang is not None) else None,
                    "ambang_s": ambang,
                    "penduduk_tanpa_jalur": tanpa,
                }
            )
        return out

    # ------------------------------------------------------------- Simulasi
    def simulasi(self, ruas_id: int, jenis_faskes: Iterable[str] = JENIS_DEFAULT) -> dict[str, Any]:
        """Langkah 4: dampak satu ruas putus. Hasil di-cache LRU per (ruas_id, jenis, versi_graf)."""
        jenis = tuple(j for j in dict.fromkeys(jenis_faskes) if j in JENIS_FASILITAS) or JENIS_DEFAULT
        kunci = (int(ruas_id), jenis, self.versi_graf)
        if kunci in self._cache:
            self._cache.move_to_end(kunci)
            return self._cache[kunci]
        if ruas_id not in self.ruas_uv:
            raise KeyError(ruas_id)

        t0 = time.perf_counter()
        u, v = self.ruas_uv[ruas_id]
        if u == v or not self.G.has_edge(u, v):
            hasil = self._hasil_kosong(jenis, "loop")
        elif kunci_sisi(u, v) in self.bridges:
            hasil = self._simulasi_bridge(u, v, jenis)
        else:
            daftar = self.G[u][v]["ruas"]
            bobot_ganti = None
            if len(daftar) > 1:
                sisa = [w for w, rid in daftar if rid != ruas_id]
                bobot_ganti = min(sisa)
            hasil = self._simulasi_detour(u, v, jenis, bobot_ganti)
        hasil["durasi_ms"] = round((time.perf_counter() - t0) * 1000)
        hasil["is_graph_bridge"] = kunci_sisi(u, v) in self.bridges

        self._cache[kunci] = hasil
        if len(self._cache) > 256:
            self._cache.popitem(last=False)
        return hasil

    def _hasil_kosong(self, jenis: tuple[str, ...], metode: str) -> dict[str, Any]:
        return {
            "metode": metode,
            "ringkasan": {
                "desa_terisolasi_penuh": 0,
                "desa_terisolasi_sebagian": 0,
                "penduduk_terisolasi": 0,
                "fasilitas_terputus": 0,
                "fasilitas_kehilangan_pengguna": 0,
                "penduduk_waktu_bertambah": 0,
                "tambahan_orang_jam": 0.0,
            },
            "desa": [],
            "fasilitas_terputus": [],
            "fasilitas_kehilangan_pengguna": [],
            "akses_per_jenis": {j: {"penduduk_tanpa_akses": 0, "tambahan_waktu_rata2_s": 0} for j in jenis},
            "node_sisi_terputus": [],
        }

    def sisi_kecil(self, u: int, v: int) -> set[int]:
        """BFS bergantian dari u dan v tanpa sisi (u, v); berhenti saat salah satu sisi habis."""
        adj = self.G._adj
        seen = ({u}, {v})
        queues = (deque([u]), deque([v]))
        while True:
            for i in (0, 1):
                q = queues[i]
                if not q:
                    return seen[i]
                n = q.popleft()
                for m in adj[n]:
                    if (n == u and m == v) or (n == v and m == u):
                        continue
                    if m not in seen[i]:
                        if m in seen[1 - i]:
                            raise ValueError("sisi bukan graph bridge")
                        seen[i].add(m)
                        q.append(m)

    def _simulasi_bridge(self, u: int, v: int, jenis: tuple[str, ...]) -> dict[str, Any]:
        S = self.sisi_kecil(u, v)
        agg_s = _Agregat()
        for n in S:
            self._tambah_node(agg_s, n)
        total = self.agregat_komponen[self.komponen[u]]
        agg_besar = total.kurang(agg_s)

        # Aturan simetris: penduduk sebuah sisi kehilangan akses ke T bila sisi itu tidak memuat T
        # padahal komponen semula memuatnya.
        hilang_kecil = {j for j in JENIS_FASILITAS if total.fas.get(j, 0) > 0 and agg_s.fas.get(j, 0) == 0}
        hilang_besar = {j for j in JENIS_FASILITAS if total.fas.get(j, 0) > 0 and agg_besar.fas.get(j, 0) == 0}

        # Penduduk per desa di sisi terputus
        pop_desa_s: dict[str, float] = defaultdict(float)
        pop_desa_total: dict[str, float] = defaultdict(float)
        for t in self.titik:
            pop_desa_total[t.kode_desa] += t.populasi
        for n in S:
            for idx in self.node_titik.get(n, ()):
                t = self.titik[idx]
                pop_desa_s[t.kode_desa] += t.populasi

        desa_out = []
        for kode, pop in sorted(pop_desa_s.items(), key=lambda kv: -kv[1]):
            d = self.desa.get(kode)
            tot = pop_desa_total.get(kode) or pop
            porsi = pop / tot if tot else 0.0
            desa_out.append(
                {
                    "kode_desa": kode,
                    "nama": d.nama if d else kode,
                    "kecamatan": d.kecamatan if d else None,
                    "penduduk_total": round(tot),
                    "penduduk_terisolasi": round(pop),
                    "porsi": round(porsi, 3),
                    "status": "penuh" if porsi >= AMBANG_PORSI_PENUH else "sebagian",
                    "kehilangan_akses_ke": [j for j in jenis if j in hilang_kecil],
                    "masih_terjangkau": [j for j in jenis if agg_s.fas.get(j, 0) > 0],
                }
            )

        fas_terputus = [
            {"id": f.id, "nama": f.nama, "jenis": f.jenis}
            for n in S
            for fid in self.node_fas.get(n, ())
            for f in (self.fasilitas[fid],)
        ]

        # Fasilitas di sisi lain yang pada kondisi dasar menjadi tujuan terdekat penduduk sisi terputus
        hilang_pengguna: dict[int, float] = defaultdict(float)
        for j in jenis:
            label = self.dasar.get(j, ({}, {}))[1]
            for n in S:
                fid = label.get(n)
                if fid is None or self.fasilitas[fid].node in S:
                    continue
                for idx in self.node_titik.get(n, ()):
                    hilang_pengguna[fid] += self.titik[idx].populasi
        kehilangan = [
            {"id": fid, "nama": self.fasilitas[fid].nama, "jenis": self.fasilitas[fid].jenis,
             "penduduk_hilang": round(p)}
            for fid, p in sorted(hilang_pengguna.items(), key=lambda kv: -kv[1])
        ]

        akses = {}
        for j in jenis:
            tanpa = (agg_s.pop if j in hilang_kecil else 0.0) + (agg_besar.pop if j in hilang_besar else 0.0)
            akses[j] = {"penduduk_tanpa_akses": round(tanpa), "tambahan_waktu_rata2_s": None}

        return {
            "metode": "komponen terhubung setelah ruas dihapus (BFS sisi terkecil)",
            "ringkasan": {
                "desa_terisolasi_penuh": sum(1 for d in desa_out if d["status"] == "penuh"),
                "desa_terisolasi_sebagian": sum(1 for d in desa_out if d["status"] == "sebagian"),
                "penduduk_terisolasi": round(agg_s.pop),
                "fasilitas_terputus": len(fas_terputus),
                "fasilitas_kehilangan_pengguna": len(kehilangan),
                "penduduk_waktu_bertambah": 0,
                "tambahan_orang_jam": 0.0,
                "penduduk_sisi_lain_kehilangan_akses": round(agg_besar.pop) if (hilang_besar & set(jenis)) else 0,
            },
            "desa": desa_out,
            "fasilitas_terputus": fas_terputus,
            "fasilitas_kehilangan_pengguna": kehilangan,
            "akses_per_jenis": akses,
            "node_sisi_terputus": list(S),
        }

    def _simulasi_detour(
        self, u: int, v: int, jenis: tuple[str, ...], bobot_ganti: float | None
    ) -> dict[str, Any]:
        """Ruas bukan graph bridge: hitung ulang Dijkstra berlabel dan bandingkan dengan kondisi dasar."""
        akses: dict[str, Any] = {}
        desa_dt: dict[str, dict[str, list[float]]] = defaultdict(lambda: defaultdict(lambda: [0.0, 0.0]))
        pop_terdampak_titik: dict[int, float] = {}
        total_orang_detik = 0.0
        hilang_pengguna: dict[int, float] = defaultdict(float)

        for j in jenis:
            dasar = self.dasar.get(j)
            if not dasar:
                akses[j] = {"penduduk_tanpa_akses": 0, "tambahan_waktu_rata2_s": None}
                continue
            jarak0, label0 = dasar
            jarak1, label1 = dijkstra_berlabel(self.G, self._sumber(j), (u, v), bobot_ganti)
            pop_naik = 0.0
            orang_detik = 0.0
            tanpa = 0.0
            for idx, t in enumerate(self.titik):
                d0 = jarak0.get(t.node)
                if d0 is None:
                    continue
                d1 = jarak1.get(t.node)
                if d1 is None:
                    tanpa += t.populasi
                    continue
                dt = d1 - d0
                if label1.get(t.node) != label0.get(t.node):
                    hilang_pengguna[label0[t.node]] += t.populasi
                if dt > EPS_WAKTU_S:
                    pop_naik += t.populasi
                    orang_detik += t.populasi * dt
                    pop_terdampak_titik[idx] = t.populasi
                    acc = desa_dt[t.kode_desa][j]
                    acc[0] += t.populasi
                    acc[1] += t.populasi * dt
            total_orang_detik += orang_detik
            akses[j] = {
                "penduduk_tanpa_akses": round(tanpa),
                "penduduk_waktu_bertambah": round(pop_naik),
                "tambahan_waktu_rata2_s": round(orang_detik / pop_naik, 1) if pop_naik else 0,
                "tambahan_orang_jam": round(orang_detik / 3600, 1),
            }

        desa_out = []
        for kode, per_jenis in desa_dt.items():
            d = self.desa.get(kode)
            pop = max(p for p, _ in per_jenis.values())
            beban = sum(s for _, s in per_jenis.values())
            desa_out.append(
                {
                    "kode_desa": kode,
                    "nama": d.nama if d else kode,
                    "kecamatan": d.kecamatan if d else None,
                    "penduduk_total": round(d.penduduk) if d else None,
                    "penduduk_terdampak": round(pop),
                    "status": "waktu_bertambah",
                    "tambahan_waktu_s": {jj: round(s / p, 1) for jj, (p, s) in per_jenis.items() if p},
                    "_beban": beban,
                }
            )
        desa_out.sort(key=lambda x: -x["_beban"])
        for x in desa_out:
            x.pop("_beban")

        kehilangan = [
            {"id": fid, "nama": self.fasilitas[fid].nama, "jenis": self.fasilitas[fid].jenis,
             "penduduk_hilang": round(p)}
            for fid, p in sorted(hilang_pengguna.items(), key=lambda kv: -kv[1])
            if p >= 1
        ]
        hasil = self._hasil_kosong(jenis, "jarak Dijkstra berlabel berbobot waktu tempuh, dibanding kondisi dasar")
        hasil["ringkasan"].update(
            {
                "fasilitas_kehilangan_pengguna": len(kehilangan),
                "penduduk_waktu_bertambah": round(sum(pop_terdampak_titik.values())),
                "tambahan_orang_jam": round(total_orang_detik / 3600, 1),
                "ruas_paralel": bobot_ganti is not None,
            }
        )
        hasil["desa"] = desa_out[:100]
        hasil["fasilitas_kehilangan_pengguna"] = kehilangan
        hasil["akses_per_jenis"] = akses
        return hasil

    # -------------------------------------------------- Pra-hitung (Langkah 5)
    def pra_hitung_bridge(self) -> tuple[dict[int, dict[str, Any]], dict[int, int]]:
        """
        Dampak semua graph bridge sekaligus lewat hutan komponen 2-edge-connected.

        Kembalian: ({ruas_id: dampak}, {node_id: id_komponen_2ec}).
        """
        G = self.G
        view = nx.restricted_view(G, [], list(self.bridges))
        komp2: dict[int, int] = {}
        agg2: list[_Agregat] = []
        for cid, nodes in enumerate(nx.connected_components(view)):
            agg = _Agregat()
            for n in nodes:
                komp2[n] = cid
                self._tambah_node(agg, n)
            agg2.append(agg)

        # Hutan T: simpul = komponen 2EC, sisi = bridge
        tetangga: dict[int, list[tuple[int, tuple[int, int]]]] = defaultdict(list)
        for a, b in self.bridges:
            ca, cb = komp2[a], komp2[b]
            tetangga[ca].append((cb, (a, b)))
            tetangga[cb].append((ca, (a, b)))

        hasil: dict[int, dict[str, Any]] = {}
        dikunjungi: set[int] = set()
        for start in sorted(tetangga, key=lambda c: -agg2[c].nodes):
            if start in dikunjungi:
                continue
            # Kumpulkan pohon, pilih akar = komponen dengan node terbanyak
            pohon = []
            stack = [start]
            dikunjungi.add(start)
            while stack:
                c = stack.pop()
                pohon.append(c)
                for nb, _ in tetangga[c]:
                    if nb not in dikunjungi:
                        dikunjungi.add(nb)
                        stack.append(nb)
            akar = max(pohon, key=lambda c: agg2[c].nodes)

            # DFS iteratif dari akar: urutan & induk
            induk: dict[int, tuple[int, tuple[int, int]] | None] = {akar: None}
            urutan = []
            stack = [akar]
            while stack:
                c = stack.pop()
                urutan.append(c)
                for nb, sisi in tetangga[c]:
                    if nb not in induk:
                        induk[nb] = (c, sisi)
                        stack.append(nb)

            sub: dict[int, _Agregat] = {}
            for c in reversed(urutan):
                agg = _Agregat()
                agg.tambah(agg2[c])
                for nb, _ in tetangga[c]:
                    if induk.get(nb) and induk[nb][0] == c:
                        agg.tambah(sub[nb])
                sub[c] = agg
            total = sub[akar]

            for c in urutan:
                if induk[c] is None:
                    continue
                _, (a, b) = induk[c]
                anak = sub[c]
                lain = total.kurang(anak)
                kecil, besar = (anak, lain) if anak.nodes <= lain.nodes else (lain, anak)
                tanpa = {}
                for j in JENIS_FASILITAS:
                    if total.fas.get(j, 0) == 0:
                        continue
                    p = (kecil.pop if kecil.fas.get(j, 0) == 0 else 0.0) + (
                        besar.pop if besar.fas.get(j, 0) == 0 else 0.0
                    )
                    if p > 0:
                        tanpa[j] = round(p, 1)
                ruas_id = G[a][b]["ruas"][0][1]
                hasil[ruas_id] = {
                    "populasi_terisolasi": kecil.pop,
                    "populasi_tanpa_faskes": tanpa,
                    "fasilitas_terputus": {j: n for j, n in kecil.bobot.items() if n > 0},
                    "jumlah_fasilitas_terputus": sum(n for n in kecil.fas.values() if n > 0),
                    "node_sisi_kecil": kecil.nodes,
                }
        return hasil, komp2

    def desa_terdampak_bridge(self, ruas_id: int) -> list[dict[str, Any]]:
        u, v = self.ruas_uv[ruas_id]
        S = self.sisi_kecil(u, v)
        pop: dict[str, float] = defaultdict(float)
        for n in S:
            for idx in self.node_titik.get(n, ()):
                t = self.titik[idx]
                pop[t.kode_desa] += t.populasi
        out = []
        for kode, p in sorted(pop.items(), key=lambda kv: -kv[1]):
            tot = self.desa[kode].penduduk if kode in self.desa else 0
            out.append({"kode_desa": kode, "populasi": round(p), "porsi": round(p / tot, 3) if tot else None})
        return out

    def kandidat_detour(self, jumlah: int, sampel_k: int, seed: int = 42) -> list[int]:
        """Ruas bukan bridge dengan edge betweenness tertinggi (sampel k sumber)."""
        if self.G.number_of_nodes() == 0:
            return []
        k = min(sampel_k, self.G.number_of_nodes())
        eb = nx.edge_betweenness_centrality(self.G, k=k, weight="w", seed=seed)
        urut = sorted(eb.items(), key=lambda kv: -kv[1])
        out = []
        for (a, b), _ in urut:
            if kunci_sisi(a, b) in self.bridges:
                continue
            out.append(self.G[a][b]["ruas"][0][1])
            if len(out) >= jumlah:
                break
        return out
