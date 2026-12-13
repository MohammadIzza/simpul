"""Mesin graf jaringan jalan in-memory berbasis NetworkX untuk analisis keterputusan SIMPUL."""

from __future__ import annotations

import logging
import math
from dataclasses import dataclass, field
from datetime import datetime, timezone
from typing import TYPE_CHECKING, Any

import networkx as nx

from app.skor import hitung_skor_skenario_simulasi

if TYPE_CHECKING:
    from psycopg_pool import AsyncConnectionPool

logger = logging.getLogger("simpul.graf")


@dataclass
class EdgeInfo:
    ruas_id: int
    u_node: int
    v_node: int
    nama: str
    kelas_jalan: str
    panjang_m: float
    waktu_tempuh_detik: float
    jembatan: bool
    is_jembatan_kritis: bool
    skor_kerentanan: float
    kelas_kerentanan: str


@dataclass
class VillageInfo:
    desa_id: str
    nama: str
    kecamatan: str
    populasi: int
    simpul_terdekat: int | None
    lon: float | None = None
    lat: float | None = None


@dataclass
class FacilityInfo:
    fasilitas_id: int
    nama: str
    kategori: str
    simpul_terdekat: int | None
    lon: float | None = None
    lat: float | None = None


def haversine_m(lon1: float, lat1: float, lon2: float, lat2: float) -> float:
    r = 6371000.0
    phi1, phi2 = math.radians(lat1), math.radians(lat2)
    dphi = math.radians(lat2 - lat1)
    dlambda = math.radians(lon2 - lon1)
    a = math.sin(dphi / 2.0) ** 2 + math.cos(phi1) * math.cos(phi2) * math.sin(dlambda / 2.0) ** 2
    return 2.0 * r * math.atan2(math.sqrt(a), math.sqrt(1.0 - a))


@dataclass
class RoadGraphEngine:
    graph: nx.Graph = field(default_factory=nx.Graph)
    node_coords: dict[int, tuple[float, float]] = field(default_factory=dict)
    edges_by_id: dict[int, EdgeInfo] = field(default_factory=dict)
    villages: dict[str, VillageInfo] = field(default_factory=dict)
    facilities: dict[int, FacilityInfo] = field(default_factory=dict)
    evac_nodes: set[int] = field(default_factory=set)
    faskes_nodes: set[int] = field(default_factory=set)
    baseline_evac: dict[int, float] = field(default_factory=dict)
    baseline_faskes: dict[int, float] = field(default_factory=dict)
    bridge_ruas_ids: set[int] = field(default_factory=set)
    loaded_at: datetime | None = None

    @property
    def is_loaded(self) -> bool:
        return self.loaded_at is not None

    @property
    def total_populasi(self) -> int:
        return sum(v.populasi for v in self.villages.values())

    def stats(self) -> dict[str, Any]:
        return {
            "loaded": self.is_loaded,
            "loaded_at": self.loaded_at.isoformat() if self.loaded_at else None,
            "jumlah_simpul": self.graph.number_of_nodes(),
            "jumlah_ruas": self.graph.number_of_edges(),
            "jumlah_jembatan_kritis": len(self.bridge_ruas_ids),
            "jumlah_komponen_terhubung": nx.number_connected_components(self.graph) if self.graph.number_of_nodes() else 0,
            "jumlah_desa": len(self.villages),
            "total_populasi": self.total_populasi,
            "jumlah_fasilitas": len(self.facilities),
            "jumlah_simpul_evakuasi": len(self.evac_nodes),
        }

    def load_from_records(
        self,
        nodes: list[dict[str, Any]],
        edges: list[dict[str, Any]],
        villages: list[dict[str, Any]],
        facilities: list[dict[str, Any]],
    ) -> None:
        """Membangun graf NetworkX dan cache jarak baseline dari daftar dict (mudah diuji unit)."""
        G = nx.Graph()
        node_coords: dict[int, tuple[float, float]] = {}
        for n in nodes:
            nid = int(n["node_id"])
            lon = float(n["lon"])
            lat = float(n["lat"])
            node_coords[nid] = (lon, lat)
            G.add_node(nid, lon=lon, lat=lat, is_evakuasi=bool(n.get("is_evakuasi", False)))

        edges_by_id: dict[int, EdgeInfo] = {}
        uv_to_ruas: dict[tuple[int, int], int] = {}
        for e in edges:
            rid = int(e["ruas_id"])
            u = int(e["u_node"])
            v = int(e["v_node"])
            panjang = float(e["panjang_m"])
            waktu = float(e.get("waktu_tempuh_detik", max(panjang / 8.0, 1.0)))
            info = EdgeInfo(
                ruas_id=rid,
                u_node=u,
                v_node=v,
                nama=str(e.get("nama") or f"Ruas #{rid}"),
                kelas_jalan=str(e.get("kelas_jalan") or "unclassified"),
                panjang_m=panjang,
                waktu_tempuh_detik=waktu,
                jembatan=bool(e.get("jembatan", False)),
                is_jembatan_kritis=bool(e.get("is_jembatan_kritis", False)),
                skor_kerentanan=float(e.get("skor_kerentanan", 0.0)),
                kelas_kerentanan=str(e.get("kelas_kerentanan") or "rendah"),
            )
            edges_by_id[rid] = info
            G.add_edge(u, v, ruas_id=rid, weight=panjang, waktu_detik=waktu)
            uv_to_ruas[tuple(sorted((u, v)))] = rid

        village_map: dict[str, VillageInfo] = {}
        for d in villages:
            did = str(d["desa_id"])
            village_map[did] = VillageInfo(
                desa_id=did,
                nama=str(d["nama"]),
                kecamatan=str(d.get("kecamatan") or ""),
                populasi=int(d.get("populasi") or 0),
                simpul_terdekat=int(d["simpul_terdekat"]) if d.get("simpul_terdekat") is not None else None,
                lon=float(d["lon"]) if d.get("lon") is not None else None,
                lat=float(d["lat"]) if d.get("lat") is not None else None,
            )

        fac_map: dict[int, FacilityInfo] = {}
        evac_nodes: set[int] = set()
        faskes_nodes: set[int] = set()
        for f in facilities:
            fid = int(f["fasilitas_id"])
            kat = str(f["kategori"])
            snode = int(f["simpul_terdekat"]) if f.get("simpul_terdekat") is not None else None
            fac_map[fid] = FacilityInfo(
                fasilitas_id=fid,
                nama=str(f["nama"]),
                kategori=kat,
                simpul_terdekat=snode,
                lon=float(f["lon"]) if f.get("lon") is not None else None,
                lat=float(f["lat"]) if f.get("lat") is not None else None,
            )
            if snode is not None and snode in G:
                if kat in {"evakuasi", "faskes", "posko"}:
                    evac_nodes.add(snode)
                if kat == "faskes":
                    faskes_nodes.add(snode)

        # Fallback: gunakan flag is_evakuasi pada node jika tabel fasilitas kosong
        if not evac_nodes:
            evac_nodes = {nid for nid, data in G.nodes(data=True) if data.get("is_evakuasi")}

        bridge_edges = {tuple(sorted(pair)) for pair in nx.bridges(G)}
        bridge_ruas_ids = {uv_to_ruas[pair] for pair in bridge_edges if pair in uv_to_ruas}

        baseline_evac = nx.multi_source_dijkstra_path_length(G, evac_nodes, weight="weight") if evac_nodes else {}
        baseline_faskes = nx.multi_source_dijkstra_path_length(G, faskes_nodes, weight="weight") if faskes_nodes else {}

        self.graph = G
        self.node_coords = node_coords
        self.edges_by_id = edges_by_id
        self.villages = village_map
        self.facilities = fac_map
        self.evac_nodes = evac_nodes
        self.faskes_nodes = faskes_nodes
        self.baseline_evac = baseline_evac
        self.baseline_faskes = baseline_faskes
        self.bridge_ruas_ids = bridge_ruas_ids
        self.loaded_at = datetime.now(timezone.utc)

        logger.info(
            "Graf SIMPUL dimuat ke memori: %d simpul, %d ruas (%d jembatan kritis), %d desa, %d fasilitas.",
            G.number_of_nodes(),
            G.number_of_edges(),
            len(bridge_ruas_ids),
            len(village_map),
            len(fac_map),
        )

    async def load_from_db(self, pool: AsyncConnectionPool) -> dict[str, Any]:
        """Memuat seluruh graf jaringan jalan dari PostGIS ke memori NetworkX."""
        async with pool.connection() as conn:
            async with conn.cursor() as cur:
                await cur.execute(
                    """
                    SELECT node_id, is_evakuasi, ST_X(geom) AS lon, ST_Y(geom) AS lat
                    FROM simpul.simpul_jalan;
                    """
                )
                nodes = await cur.fetchall()

                await cur.execute(
                    """
                    SELECT
                        ruas_id, u_node, v_node, nama, kelas_jalan,
                        panjang_m, waktu_tempuh_detik, jembatan,
                        is_jembatan_kritis, skor_kerentanan, kelas_kerentanan
                    FROM simpul.ruas_jalan;
                    """
                )
                edges = await cur.fetchall()

                await cur.execute(
                    """
                    SELECT
                        desa_id, nama, kecamatan, populasi, simpul_terdekat,
                        ST_X(COALESCE(centroid, ST_PointOnSurface(geom))) AS lon,
                        ST_Y(COALESCE(centroid, ST_PointOnSurface(geom))) AS lat
                    FROM simpul.desa;
                    """
                )
                villages = await cur.fetchall()

                await cur.execute(
                    """
                    SELECT
                        fasilitas_id, nama, kategori, simpul_terdekat,
                        ST_X(geom) AS lon, ST_Y(geom) AS lat
                    FROM simpul.fasilitas;
                    """
                )
                facilities = await cur.fetchall()

        self.load_from_records(nodes=nodes, edges=edges, villages=villages, facilities=facilities)
        return self.stats()

    def simulate_disruption(self, ruas_ids: list[int], target_mode: str = "evakuasi") -> dict[str, Any]:
        """
        Mensimulasikan pemutusan satu atau beberapa ruas jalan pada salinan graf NetworkX.

        target_mode:
        - "evakuasi": tujuan adalah titik evakuasi, faskes, atau posko (default).
        - "faskes": tujuan khusus fasilitas kesehatan.
        """
        unique_ids = sorted({int(r) for r in ruas_ids})
        valid_edges: list[EdgeInfo] = []
        invalid_ids: list[int] = []

        for rid in unique_ids:
            info = self.edges_by_id.get(rid)
            if info is None:
                invalid_ids.append(rid)
            else:
                valid_edges.append(info)

        target_nodes = self.faskes_nodes if target_mode == "faskes" else self.evac_nodes
        baseline = self.baseline_faskes if target_mode == "faskes" else self.baseline_evac

        comp_before = nx.number_connected_components(self.graph) if self.graph.number_of_nodes() else 0
        G_sim = self.graph.copy()
        for info in valid_edges:
            if G_sim.has_edge(info.u_node, info.v_node):
                G_sim.remove_edge(info.u_node, info.v_node)

        comp_after = nx.number_connected_components(G_sim) if G_sim.number_of_nodes() else 0
        after_dist = nx.multi_source_dijkstra_path_length(G_sim, target_nodes, weight="weight") if target_nodes else {}

        detail_desa: list[dict[str, Any]] = []
        desa_terisolasi = 0
        desa_detour = 0
        jiwa_terisolasi = 0
        jiwa_detour = 0
        detours_m: list[float] = []

        for v in self.villages.values():
            if v.simpul_terdekat is None or v.simpul_terdekat not in self.graph:
                continue
            d_before = baseline.get(v.simpul_terdekat)
            d_after = after_dist.get(v.simpul_terdekat)
            if d_before is None:
                continue

            if d_after is None:
                desa_terisolasi += 1
                jiwa_terisolasi += v.populasi
                detail_desa.append(
                    {
                        "desa_id": v.desa_id,
                        "nama": v.nama,
                        "kecamatan": v.kecamatan,
                        "populasi": v.populasi,
                        "status": "terisolasi",
                        "jarak_awal_m": round(d_before, 1),
                        "jarak_akhir_m": None,
                        "delta_jarak_m": None,
                        "rute_alternatif_tersedia": False,
                    }
                )
            elif (d_after - d_before) > 10.0:
                delta = d_after - d_before
                desa_detour += 1
                jiwa_detour += v.populasi
                detours_m.append(delta)
                detail_desa.append(
                    {
                        "desa_id": v.desa_id,
                        "nama": v.nama,
                        "kecamatan": v.kecamatan,
                        "populasi": v.populasi,
                        "status": "detour",
                        "jarak_awal_m": round(d_before, 1),
                        "jarak_akhir_m": round(d_after, 1),
                        "delta_jarak_m": round(delta, 1),
                        "rute_alternatif_tersedia": True,
                    }
                )

        detail_desa.sort(key=lambda item: (0 if item["status"] == "terisolasi" else 1, -item["populasi"]))

        fasilitas_terputus_list = []
        for fac in self.facilities.values():
            if fac.simpul_terdekat is None:
                continue
            if fac.simpul_terdekat in baseline and fac.simpul_terdekat not in after_dist:
                fasilitas_terputus_list.append(
                    {
                        "fasilitas_id": fac.fasilitas_id,
                        "nama": fac.nama,
                        "kategori": fac.kategori,
                    }
                )

        delta_rata = round(sum(detours_m) / len(detours_m), 1) if detours_m else 0.0
        delta_maks = round(max(detours_m), 1) if detours_m else 0.0
        tambahan_komponen = max(0, comp_after - comp_before)

        skor_skenario = hitung_skor_skenario_simulasi(
            jiwa_terisolasi=jiwa_terisolasi,
            jiwa_terdampak_detour=jiwa_detour,
            total_populasi_aoi=self.total_populasi,
            fasilitas_terputus=len(fasilitas_terputus_list),
            delta_jarak_rata_m=delta_rata,
            tambahan_komponen_terpisah=tambahan_komponen,
        )

        return {
            "target_mode": target_mode,
            "ruas_terputus": [
                {
                    "ruas_id": e.ruas_id,
                    "nama": e.nama,
                    "kelas_jalan": e.kelas_jalan,
                    "panjang_m": e.panjang_m,
                    "is_jembatan_kritis": e.ruas_id in self.bridge_ruas_ids,
                }
                for e in valid_edges
            ],
            "ruas_tidak_ditemukan": invalid_ids,
            "ringkasan": {
                "jumlah_ruas_terputus": len(valid_edges),
                "desa_terisolasi": desa_terisolasi,
                "desa_terdampak_detour": desa_detour,
                "total_desa_terdampak": desa_terisolasi + desa_detour,
                "jiwa_terisolasi": jiwa_terisolasi,
                "jiwa_terdampak_detour": jiwa_detour,
                "fasilitas_terputus": len(fasilitas_terputus_list),
                "delta_jarak_rata_m": delta_rata,
                "delta_jarak_maks_m": delta_maks,
                "komponen_terpisah_awal": comp_before,
                "komponen_terpisah_akhir": comp_after,
                **skor_skenario,
            },
            "detail_desa": detail_desa,
            "detail_fasilitas_terputus": fasilitas_terputus_list,
        }

    def find_edges_within_radius(self, lon: float, lat: float, radius_km: float) -> list[int]:
        """Mencari daftar ruas yang titik ujungnya berada dalam radius tertentu (km) dari pusat bahaya."""
        radius_m = max(radius_km, 0.1) * 1000.0
        affected_ids: list[int] = []
        for rid, edge in self.edges_by_id.items():
            c_u = self.node_coords.get(edge.u_node)
            c_v = self.node_coords.get(edge.v_node)
            if not c_u or not c_v:
                continue
            mid_lon = (c_u[0] + c_v[0]) / 2.0
            mid_lat = (c_u[1] + c_v[1]) / 2.0
            if (
                haversine_m(lon, lat, c_u[0], c_u[1]) <= radius_m
                or haversine_m(lon, lat, c_v[0], c_v[1]) <= radius_m
                or haversine_m(lon, lat, mid_lon, mid_lat) <= radius_m
            ):
                affected_ids.append(rid)
        return sorted(affected_ids)

    def shortest_evacuation_route(
        self,
        start_node: int,
        blocked_ruas_ids: list[int] | None = None,
    ) -> dict[str, Any] | None:
        """Menghitung rute terpendek dari simpul asal ke simpul evakuasi terdekat."""
        if start_node not in self.graph or not self.evac_nodes:
            return None

        G_use = self.graph
        if blocked_ruas_ids:
            G_use = self.graph.copy()
            for rid in blocked_ruas_ids:
                info = self.edges_by_id.get(int(rid))
                if info and G_use.has_edge(info.u_node, info.v_node):
                    G_use.remove_edge(info.u_node, info.v_node)

        best_dist = float("inf")
        best_path: list[int] | None = None
        for target in self.evac_nodes:
            if target not in G_use:
                continue
            try:
                dist, path = nx.single_source_dijkstra(G_use, start_node, target, weight="weight")
                if dist < best_dist:
                    best_dist = dist
                    best_path = path
            except nx.NetworkXNoPath:
                continue

        if best_path is None:
            return None

        coords = [list(self.node_coords[n]) for n in best_path if n in self.node_coords]
        return {
            "simpul_asal": start_node,
            "simpul_tujuan": best_path[-1],
            "jarak_m": round(best_dist, 1),
            "jumlah_simpul": len(best_path),
            "geojson": {
                "type": "LineString",
                "coordinates": coords,
            },
        }


graph_engine = RoadGraphEngine()
