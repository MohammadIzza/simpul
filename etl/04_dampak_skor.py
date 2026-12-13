"""
ETL Tahap 04: Analisis Keterputusan Graf Jalan, Aksesibilitas Desa, dan Skor Kerentanan.

Menghitung secara offline menggunakan NetworkX + PostGIS:
1. Deteksi jembatan topologi (articulation bridges) pada graf jaringan jalan.
2. Edge betweenness centrality (terskala) untuk mengidentifikasi koridor tulang punggung.
3. Simulasi keterputusan setiap ruas (single-edge disruption) terhadap akses desa ke titik evakuasi/faskes:
   - jumlah desa terdampak & jiwa terisolasi
   - jumlah fasilitas terdampak
   - rata-rata pertambahan jarak tempuh (delta_jarak_rata_m)
4. Faktor bahaya gunung api (jarak ruas/desa ke gunung api terdekat & level aktivitas MAGMA).
5. Skor komposit kerentanan ruas (0–100) + kelas (`rendah`, `sedang`, `tinggi`, `kritis`)
   dan indeks keterisolasian + skor risiko desa.
"""

from __future__ import annotations

import logging
import os

import networkx as nx
import psycopg

logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s [ETL-04] %(levelname)s %(message)s",
)
logger = logging.getLogger("etl.04_dampak_skor")

LEVEL_MULTIPLIER = {1: 0.4, 2: 0.65, 3: 0.85, 4: 1.0}


def classify_score(score: float) -> str:
    if score >= 75.0:
        return "kritis"
    if score >= 50.0:
        return "tinggi"
    if score >= 25.0:
        return "sedang"
    return "rendah"


def hazard_proximity_score(jarak_m: float | None, radius_km: float, level_aktivitas: int) -> float:
    if jarak_m is None:
        return 0.0
    radius_m = max(radius_km, 2.0) * 1000.0
    # Peluruhan linear hingga 3x radius bahaya
    normalized = max(0.0, 1.0 - (jarak_m / (radius_m * 3.0)))
    return normalized * LEVEL_MULTIPLIER.get(level_aktivitas, 0.5) * 100.0


def main() -> None:
    pg_dsn = os.environ["PG_DSN"]

    with psycopg.connect(pg_dsn) as conn:
        with conn.cursor() as cur:
            # 1. Perbarui jarak ruas & desa ke gunung api terdekat via PostGIS geography
            cur.execute(
                """
                UPDATE simpul.ruas_jalan r
                SET
                    kode_gunung_terdekat = g.kode_gunung,
                    jarak_gunung_m = ROUND(ST_Distance(r.geom::geography, g.geom::geography)::numeric, 1)
                FROM LATERAL (
                    SELECT ga.kode_gunung, ga.geom
                    FROM simpul.gunung_api ga
                    ORDER BY ga.geom <-> r.geom
                    LIMIT 1
                ) AS g;
                """
            )
            cur.execute(
                """
                SELECT kode_gunung, level_aktivitas, radius_bahaya_km
                FROM simpul.gunung_api;
                """
            )
            volcano_meta = {row[0]: (int(row[1]), float(row[2])) for row in cur.fetchall()}

            cur.execute(
                """
                SELECT ruas_id, u_node, v_node, panjang_m, jembatan, jarak_gunung_m, kode_gunung_terdekat
                FROM simpul.ruas_jalan;
                """
            )
            edges = cur.fetchall()

            cur.execute(
                """
                SELECT desa_id, populasi, simpul_terdekat, jarak_gunung_m, kode_gunung_terdekat
                FROM simpul.desa
                WHERE simpul_terdekat IS NOT NULL;
                """
            )
            villages = cur.fetchall()

            cur.execute(
                """
                SELECT fasilitas_id, kategori, simpul_terdekat
                FROM simpul.fasilitas
                WHERE simpul_terdekat IS NOT NULL;
                """
            )
            facilities = cur.fetchall()

        if not edges:
            logger.warning("Tidak ada ruas jalan di PostGIS untuk dianalisis.")
            return

        logger.info("Membangun graf NetworkX (%d ruas, %d desa, %d fasilitas)...", len(edges), len(villages), len(facilities))
        G = nx.Graph()
        edge_lookup: dict[int, tuple[int, int, float, bool, float | None, str | None]] = {}
        for ruas_id, u_node, v_node, panjang_m, jembatan, jarak_g, kode_g in edges:
            G.add_edge(int(u_node), int(v_node), ruas_id=int(ruas_id), weight=float(panjang_m))
            edge_lookup[int(ruas_id)] = (int(u_node), int(v_node), float(panjang_m), bool(jembatan), jarak_g, kode_g)

        # Identifikasi bridge edges (jembatan kritis topologi)
        bridges = {tuple(sorted(e)) for e in nx.bridges(G)}

        # Edge betweenness centrality (sampling jika graf besar agar cepat)
        k_sample = min(len(G.nodes), 200) if len(G.nodes) > 250 else None
        eb = nx.edge_betweenness_centrality(G, k=k_sample, weight="weight", normalized=True)
        eb_max = max(eb.values()) if eb else 1.0
        eb_max = eb_max if eb_max > 0 else 1.0

        # Simpul tujuan evakuasi & faskes
        evac_nodes = {int(f[2]) for f in facilities if f[1] in {"evakuasi", "faskes", "posko"} and int(f[2]) in G}
        faskes_nodes = {int(f[2]) for f in facilities if f[1] == "faskes" and int(f[2]) in G}

        # Jarak baseline dari multi-source Dijkstra
        baseline_evac = nx.multi_source_dijkstra_path_length(G, evac_nodes, weight="weight") if evac_nodes else {}
        baseline_faskes = nx.multi_source_dijkstra_path_length(G, faskes_nodes, weight="weight") if faskes_nodes else {}

        total_pop = max(sum(int(v[1]) for v in villages), 1)
        ruas_updates = []

        for ruas_id, (u, v, panjang_m, is_phys_bridge, jarak_g, kode_g) in edge_lookup.items():
            edge_key = tuple(sorted((u, v)))
            is_topological_bridge = edge_key in bridges
            bc = float(eb.get((u, v), eb.get((v, u), 0.0)))
            bc_norm = (bc / eb_max) * 100.0

            # Simulasi pemutusan ruas tunggal
            G.remove_edge(u, v)
            after_evac = nx.multi_source_dijkstra_path_length(G, evac_nodes, weight="weight") if evac_nodes else {}
            G.add_edge(u, v, ruas_id=ruas_id, weight=panjang_m)

            desa_terdampak = 0
            jiwa_terisolasi = 0
            detours: list[float] = []

            for desa_id, pop, node_id, _, _ in villages:
                nid = int(node_id)
                d_before = baseline_evac.get(nid)
                d_after = after_evac.get(nid)
                if d_before is not None and d_after is None:
                    desa_terdampak += 1
                    jiwa_terisolasi += int(pop)
                elif d_before is not None and d_after is not None and (d_after - d_before) > 100.0:
                    desa_terdampak += 1
                    detours.append(d_after - d_before)

            fasilitas_terdampak = sum(
                1
                for _, _, fnode in facilities
                if int(fnode) in baseline_evac and int(fnode) not in after_evac
            )
            delta_rata = sum(detours) / len(detours) if detours else 0.0

            # Komponen skor kerentanan (0 - 100)
            pop_score = min(100.0, (jiwa_terisolasi / total_pop) * 300.0)
            detour_score = min(100.0, (delta_rata / 8000.0) * 100.0)
            topo_score = 100.0 if is_topological_bridge else (65.0 if is_phys_bridge else bc_norm)
            volc_level, volc_rad = volcano_meta.get(kode_g, (1, 3.0))
            hazard_score = hazard_proximity_score(jarak_g, volc_rad, volc_level)

            skor = round(
                min(
                    100.0,
                    0.35 * pop_score
                    + 0.25 * hazard_score
                    + 0.25 * topo_score
                    + 0.15 * detour_score,
                ),
                2,
            )
            kelas = classify_score(skor)

            ruas_updates.append(
                (
                    is_topological_bridge,
                    round(bc, 6),
                    desa_terdampak,
                    jiwa_terisolasi,
                    fasilitas_terdampak,
                    round(delta_rata, 1),
                    skor,
                    kelas,
                    ruas_id,
                )
            )

        # Hitung indeks keterisolasian & skor risiko desa
        desa_updates = []
        for desa_id, pop, node_id, jarak_g, kode_g in villages:
            nid = int(node_id)
            d_evac = baseline_evac.get(nid)
            d_faskes = baseline_faskes.get(nid)
            deg = G.degree(nid) if nid in G else 0
            # Desa dengan derajat simpul <= 1 atau jarak evakuasi jauh lebih rentan terisolasi
            redundansi_penalti = 45.0 if deg <= 1 else (20.0 if deg == 2 else 5.0)
            jarak_penalti = min(55.0, ((d_evac or 15000.0) / 10000.0) * 55.0)
            indeks_isolasi = round(min(100.0, redundansi_penalti + jarak_penalti), 2)

            volc_level, volc_rad = volcano_meta.get(kode_g, (1, 3.0))
            h_score = hazard_proximity_score(jarak_g, volc_rad, volc_level)
            pop_weight = min(100.0, (int(pop) / 10000.0) * 100.0)
            skor_risiko = round(min(100.0, 0.45 * indeks_isolasi + 0.40 * h_score + 0.15 * pop_weight), 2)

            desa_updates.append((d_faskes, d_evac, indeks_isolasi, skor_risiko, desa_id))

        with conn.cursor() as cur:
            cur.executemany(
                """
                UPDATE simpul.ruas_jalan
                SET
                    is_jembatan_kritis = %s,
                    betweenness_centrality = %s,
                    desa_terdampak = %s,
                    jiwa_terisolasi = %s,
                    fasilitas_terdampak = %s,
                    delta_jarak_rata_m = %s,
                    skor_kerentanan = %s,
                    kelas_kerentanan = %s
                WHERE ruas_id = %s;
                """,
                ruas_updates,
            )
            cur.executemany(
                """
                UPDATE simpul.desa
                SET
                    jarak_faskes_m = %s,
                    jarak_evakuasi_m = %s,
                    indeks_keterisolasian = %s,
                    skor_risiko = %s
                WHERE desa_id = %s;
                """,
                desa_updates,
            )
        conn.commit()
    logger.info("ETL Tahap 04 selesai: %d ruas & %d desa diperbarui.", len(ruas_updates), len(desa_updates))


if __name__ == "__main__":
    main()
