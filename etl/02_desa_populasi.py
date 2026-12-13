"""
ETL 02 — Desa dan sebaran penduduk → simpul.desa, simpul.titik_populasi.

- Batas desa: COD-AB Indonesia level 4 (OCHA ROAP / BPS) untuk kabupaten di AOI.
- Penduduk: WorldPop R2025A 2026 (constrained, 100 m). Data penduduk per desa (BPS/Dukcapil)
  tidak tersedia terbuka dalam format siap pakai, sehingga penduduk desa = jumlah sel WorldPop
  di dalam desa (fallback yang disebut di spesifikasi).
- Sel diagregasi 2×2 (~200 m) menjadi titik permukiman; populasi titik = nilai sel agregat,
  sehingga Σ titik per desa = penduduk desa (pop_i = Pop_desa · w_i / Σw_j dengan w = nilai sel).
- Setiap titik di-snap ke node jalan terdekat (KNN); > 2 km ditandai tanpa_akses_jalan.
"""

from __future__ import annotations

import geopandas as gpd
import numpy as np
import rasterio
from rasterio.windows import from_bounds

from common import WORLDPOP_FILE, aoi_config, baca_admin, catat_dataset, connect, copy_rows, log, snap_ke_node

logger = log("ETL-02")
AGREGASI = 2  # sel 100 m → blok 2×2 (~200 m) [ASUMSI]


def titik_worldpop(batas: tuple[float, float, float, float]) -> gpd.GeoDataFrame:
    with rasterio.open(WORLDPOP_FILE) as src:
        win = from_bounds(*batas, transform=src.transform).round_offsets().round_lengths()
        arr = src.read(1, window=win, masked=True).filled(0).astype("float64")
        arr[arr < 0] = 0
        tr = src.window_transform(win)
    h, w = (arr.shape[0] // AGREGASI) * AGREGASI, (arr.shape[1] // AGREGASI) * AGREGASI
    agg = arr[:h, :w].reshape(h // AGREGASI, AGREGASI, w // AGREGASI, AGREGASI).sum(axis=(1, 3))
    rr, cc = np.nonzero(agg > 0)
    # pusat blok agregat
    xs = tr.c + (cc * AGREGASI + AGREGASI / 2) * tr.a
    ys = tr.f + (rr * AGREGASI + AGREGASI / 2) * tr.e
    logger.info("WorldPop: %d blok berpenduduk, total %.0f jiwa di jendela AOI.", len(rr), agg.sum())
    return gpd.GeoDataFrame({"bobot": agg[rr, cc]}, geometry=gpd.points_from_xy(xs, ys), crs=4326)


def main() -> None:
    cfg = aoi_config()
    kab_ke_aoi = {k: a["kode"] for a in cfg for k in a["kabupaten"]}
    desa = baca_admin(4, list(kab_ke_aoi))
    desa["kode_desa"] = desa["pcode"].str.replace(r"^ID", "", regex=True)
    desa["kode_aoi"] = desa["kabupaten"].map(kab_ke_aoi)
    desa = desa.explode(index_parts=False).dissolve(
        by="kode_desa", aggfunc={"nama": "first", "kecamatan": "first", "kabupaten": "first",
                                 "provinsi": "first", "kode_aoi": "first"}
    ).reset_index()
    logger.info("Desa di AOI: %d", len(desa))

    titik = titik_worldpop(tuple(desa.total_bounds))
    titik = gpd.sjoin(titik, desa[["kode_desa", "geometry"]], predicate="within", how="inner")
    pend = titik.groupby("kode_desa")["bobot"].sum()
    desa["penduduk"] = desa["kode_desa"].map(pend).fillna(0).round().astype(int)
    logger.info("Total penduduk AOI (WorldPop): %d jiwa", int(desa["penduduk"].sum()))

    with connect() as conn, conn.cursor() as cur:
        cur.execute("TRUNCATE simpul.desa CASCADE;")
        copy_rows(
            cur, "simpul.desa",
            ["kode_desa", "nama", "kecamatan", "kabupaten", "provinsi", "kode_aoi", "penduduk",
             "tahun_penduduk", "sumber_penduduk", "geom", "titik_pusat"],
            (
                (r.kode_desa, r.nama, r.kecamatan, r.kabupaten, r.provinsi, r.kode_aoi, int(r.penduduk), 2026,
                 "WorldPop R2025A 2026 (constrained, 100 m), dijumlahkan per desa",
                 f"SRID=4326;{r.geometry.wkt}", f"SRID=4326;{r.geometry.representative_point().wkt}")
                for r in desa.itertuples()
            ),
        )
        cur.execute(
            "UPDATE simpul.desa SET geom = ST_Multi(ST_MakeValid(geom)) WHERE NOT ST_IsValid(geom);"
        )
        n = copy_rows(
            cur, "simpul.titik_populasi", ["kode_desa", "bobot", "populasi", "sumber", "geom"],
            ((r.kode_desa, float(r.bobot), float(r.bobot), "worldpop", f"SRID=4326;{r.geometry.wkt}")
             for r in titik.itertuples()),
        )
        cur.execute("ANALYZE simpul.titik_populasi;")
        logger.info("Snap %d titik populasi ke node jalan...", n)
        snap_ke_node(cur, "simpul.titik_populasi", flag_tanpa_akses=True)
        cur.execute(
            "SELECT COUNT(*) FILTER (WHERE tanpa_akses_jalan), COALESCE(SUM(populasi) FILTER (WHERE tanpa_akses_jalan),0) "
            "FROM simpul.titik_populasi;"
        )
        jml, pop = cur.fetchone()
        logger.info("Titik tanpa akses jalan (> 2 km): %d titik, %.0f jiwa.", jml, pop)

        catat_dataset(cur, "Batas desa COD-AB Indonesia",
                      "https://data.humdata.org/dataset/cod-ab-idn", "CC BY-IGO",
                      "COD-AB v01 (BPS 2020, ditinjau 2025-10-30)", f"{len(desa)} desa/kelurahan di AOI")
        catat_dataset(cur, "WorldPop", "https://hub.worldpop.org/geodata/listing?id=135",
                      "CC BY 4.0", "R2025A 2026 constrained 100 m",
                      f"Diagregasi {AGREGASI}×{AGREGASI} sel; {n} titik permukiman")
        conn.commit()
    logger.info("Selesai.")


if __name__ == "__main__":
    main()
