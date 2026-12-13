"""
ETL 01 — Area kajian dan graf jalan OpenStreetMap → simpul.aoi, simpul.node_jalan, simpul.ruas_jalan.

1. AOI = gabungan poligon kabupaten (COD-AB) per koridor gunung api (etl/aoi.json).
2. Potong PBF ke AOI yang diperlebar 10 km dengan `osmium extract`.
3. Baca jaringan dengan pyrosm, saring kelas jalan kendaraan, ubah ke graf OSMnx.
4. `osmnx.simplify_graph` (satu sisi = satu ruas antar persimpangan), lalu jadikan tak berarah.
5. Tulis node & ruas (panjang geodesik dihitung PostGIS: ST_Length(geom::geography)).
"""

from __future__ import annotations

import re
import subprocess

import geopandas as gpd
import osmnx as ox
from pyrosm import OSM
from shapely.geometry import LineString, mapping
from shapely.ops import unary_union

from common import (AOI_PBF, AOI_POLY, BUFFER_AOI_M, CRS_METRIK, OSM_PBF_FILE, aoi_config, baca_admin,
                    catat_dataset, connect, copy_rows, log)

logger = log("ETL-01")

# Kelas highway (termasuk *_link) dan kecepatan default km/jam [ASUMSI]
KECEPATAN = {
    "motorway": 80, "trunk": 60, "primary": 50, "secondary": 40, "tertiary": 30,
    "unclassified": 25, "residential": 20, "living_street": 20, "service": 15, "track": 10,
}
URUTAN = list(KECEPATAN)  # makin awal makin tinggi kelasnya


def kelas_dasar(h: str) -> str:
    return h.removesuffix("_link")


def pilih_kelas(nilai) -> str:
    daftar = nilai if isinstance(nilai, list) else [nilai]
    daftar = [kelas_dasar(str(h)) for h in daftar if h]
    daftar = [h for h in daftar if h in KECEPATAN] or ["unclassified"]
    return min(daftar, key=URUTAN.index)


def parse_maxspeed(nilai) -> float | None:
    daftar = nilai if isinstance(nilai, list) else [nilai]
    angka = []
    for v in daftar:
        m = re.match(r"\s*(\d+(?:\.\d+)?)\s*(mph)?", str(v or ""))
        if m:
            x = float(m.group(1)) * (1.609 if m.group(2) else 1)
            if 5 <= x <= 130:
                angka.append(x)
    return min(angka) if angka else None


def pertama(nilai) -> str | None:
    daftar = nilai if isinstance(nilai, list) else [nilai]
    for v in daftar:
        if v is not None and str(v).strip() and str(v) != "nan":
            return str(v).strip()
    return None


def is_jembatan(nilai) -> bool:
    daftar = nilai if isinstance(nilai, list) else [nilai]
    return any(str(v).lower() not in ("", "no", "none", "nan", "false") for v in daftar if v is not None)


def bangun_aoi(cur) -> gpd.GeoSeries:
    cfg = aoi_config()
    semua_kab = sorted({k for a in cfg for k in a["kabupaten"]})
    kab = baca_admin(2, semua_kab)
    hilang = set(semua_kab) - set(kab["kabupaten"])
    if hilang:
        raise RuntimeError(f"kabupaten tidak ditemukan di COD-AB: {hilang}; nama tersedia mis. "
                           f"{sorted(baca_admin(2)['kabupaten'].unique())[:20]}")
    cur.execute("TRUNCATE simpul.aoi CASCADE;")
    geoms = []
    for a in cfg:
        g = unary_union(kab[kab["kabupaten"].isin(a["kabupaten"])].geometry)
        geoms.append(g)
        cur.execute(
            """INSERT INTO simpul.aoi (kode, nama, kode_gunung, kabupaten, geom)
               VALUES (%s, %s, %s, %s, ST_Multi(ST_SetSRID(ST_GeomFromText(%s), 4326)));""",
            (a["kode"], a["nama"], a["kode_gunung"], a["kabupaten"], g.wkt),
        )
        logger.info("AOI %s: %s", a["kode"], ", ".join(a["kabupaten"]))
    return gpd.GeoSeries(geoms, crs=4326)


JALAN_PBF = AOI_PBF.with_name("aoi_jalan.osm.pbf")


def potong_pbf(aoi: gpd.GeoSeries) -> None:
    # Poligon disederhanakan (toleransi 500 m) agar osmium hemat memori; buffer 10 km sudah menutup selisihnya
    buffer = aoi.to_crs(CRS_METRIK).buffer(BUFFER_AOI_M).simplify(500).to_crs(4326)
    poly = unary_union(list(buffer))
    import json

    AOI_POLY.write_text(json.dumps({"type": "Feature", "properties": {}, "geometry": mapping(poly)}))
    # Ekstrak per AOI memakai bbox buffer (strategi `simple`, hemat memori pada Docker ~4 GB), lalu gabung.
    # Ekstrak berbasis poligon gabungan kehabisan memori pada PBF Jawa 900 MB.
    bagian = []
    for i, g in enumerate(buffer):
        x0, y0, x1, y1 = g.bounds
        out = AOI_PBF.with_name(f"aoi_{i}.osm.pbf")
        logger.info("osmium extract bbox %.3f,%.3f,%.3f,%.3f → %s", x0, y0, x1, y1, out)
        subprocess.run(
            ["osmium", "extract", "-b", f"{x0},{y0},{x1},{y1}", str(OSM_PBF_FILE), "-o", str(out),
             "--overwrite", "-s", "simple"],
            check=True,
        )
        bagian.append(str(out))
    subprocess.run(["osmium", "merge", *bagian, "-o", str(AOI_PBF), "--overwrite"], check=True)
    # Hanya way jalan kendaraan untuk graf: memperkecil berkas agar pyrosm muat di memori
    # Jalan `service` (parkir, halaman, gang privat) dibuang: menggandakan ukuran graf tanpa menambah
    # akses antardesa yang berarti.
    kelas = ",".join([*(k for k in KECEPATAN if k != "service"),
                      *(f"{k}_link" for k in ("motorway", "trunk", "primary", "secondary", "tertiary"))])
    jalan_bbox = JALAN_PBF.with_name("aoi_jalan_bbox.osm.pbf")
    subprocess.run(
        ["osmium", "tags-filter", str(AOI_PBF), f"w/highway={kelas}", "-o", str(jalan_bbox), "--overwrite"],
        check=True,
    )
    # Berkas jalan sudah kecil, jadi potong poligon (kabupaten + buffer) sekarang aman secara memori
    subprocess.run(
        ["osmium", "extract", "-p", str(AOI_POLY), str(jalan_bbox), "-o", str(JALAN_PBF), "--overwrite",
         "-s", "complete_ways"],
        check=True,
    )


def versi_osm() -> str:
    """Tanggal data dari header PBF (osmosis_replication_timestamp), fallback nama berkas."""
    try:
        out = subprocess.run(
            ["osmium", "fileinfo", "-g", "header.option.osmosis_replication_timestamp", str(OSM_PBF_FILE)],
            check=True, capture_output=True, text=True,
        ).stdout.strip()
        if out:
            return out[:10]
    except subprocess.CalledProcessError:
        pass
    m = re.search(r"(\d{2})(\d{2})(\d{2})", OSM_PBF_FILE.name)
    return f"20{m.group(1)}-{m.group(2)}-{m.group(3)}" if m else "tidak-diketahui"


def main() -> None:
    with connect() as conn, conn.cursor() as cur:
        aoi = bangun_aoi(cur)
        conn.commit()
        potong_pbf(aoi)

        osm = OSM(str(JALAN_PBF))
        nodes, edges = osm.get_network(network_type="all", nodes=True)
        edges = edges[edges["highway"].map(lambda h: kelas_dasar(str(h)) in KECEPATAN)]
        logger.info("Jaringan OSM: %d node, %d way-segment kelas kendaraan.", len(nodes), len(edges))

        G = osm.to_graph(nodes, edges, graph_type="networkx", retain_all=True, osmnx_compatible=True)
        if not G.graph.get("simplified"):  # pyrosm 0.29 sudah menyederhanakan graf
            G = ox.simplify_graph(G)
        G = ox.convert.to_undirected(G)
        logger.info("Graf tersederhanakan: %d node, %d ruas.", G.number_of_nodes(), G.number_of_edges())

        cur.execute("TRUNCATE simpul.node_jalan CASCADE;")  # ruas, titik, fasilitas, dampak ikut dikosongkan
        n_node = copy_rows(
            cur, "simpul.node_jalan", ["node_id", "geom"],
            ((int(n), f"SRID=4326;POINT({d['x']} {d['y']})") for n, d in G.nodes(data=True)),
        )

        def baris_ruas():
            for i, (u, v, d) in enumerate(G.edges(data=True), start=1):
                geom = d.get("geometry") or LineString(
                    [(G.nodes[u]["x"], G.nodes[u]["y"]), (G.nodes[v]["x"], G.nodes[v]["y"])]
                )
                osmid = d.get("osmid")
                ids = sorted({int(x) for x in (osmid if isinstance(osmid, list) else [osmid]) if x is not None})
                kelas = pilih_kelas(d.get("highway"))
                kec = parse_maxspeed(d.get("maxspeed")) or KECEPATAN[kelas]
                yield (
                    i, int(u), int(v), "{" + ",".join(map(str, ids)) + "}",
                    pertama(d.get("name")) or pertama(d.get("ref")), kelas, is_jembatan(d.get("bridge")),
                    float(d.get("length") or 0), kec, 0.0, f"SRID=4326;{geom.wkt}",
                )

        n_ruas = copy_rows(
            cur, "simpul.ruas_jalan",
            ["ruas_id", "u", "v", "osm_way_ids", "nama", "highway", "is_jembatan", "panjang_m",
             "kecepatan_kmh", "waktu_tempuh_s", "geom"],
            baris_ruas(),
        )
        cur.execute(
            """UPDATE simpul.ruas_jalan
               SET panjang_m = ST_Length(geom::geography),
                   waktu_tempuh_s = ST_Length(geom::geography) / (kecepatan_kmh / 3.6);"""
        )
        versi = versi_osm()
        catat_dataset(cur, "OpenStreetMap", "https://download.geofabrik.de/asia/indonesia/java.html",
                      "ODbL 1.0 — © OpenStreetMap contributors", versi,
                      f"Ekstrak Geofabrik Jawa, dipotong ke AOI + {BUFFER_AOI_M // 1000} km; {n_ruas} ruas")
        conn.commit()
        cur.execute("ANALYZE simpul.node_jalan; ANALYZE simpul.ruas_jalan;")
        logger.info("Selesai: %d node, %d ruas, versi OSM %s.", n_node, n_ruas, versi)


if __name__ == "__main__":
    main()
