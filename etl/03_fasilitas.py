"""
ETL 03 — Fasilitas penting dari OSM → simpul.fasilitas (lalu di-snap ke node jalan).

Pemetaan tag [ASUMSI, disesuaikan dengan cara penandaan di Indonesia]:
  rumah_sakit       amenity=hospital (kecuali bernama "puskesmas")
  puskesmas         nama mengandung "puskesmas"/"pkm " pada amenity=clinic|hospital|doctors atau healthcare=*
  klinik            amenity=clinic|doctors lainnya, healthcare=clinic|centre|doctor
  sekolah           amenity=school
  titik_kumpul      emergency=assembly_point
  shelter           emergency=shelter, amenity=shelter (shelter_type evakuasi/tidak ditentukan)
  kantor_pemerintah office=government, amenity=townhall
"""

from __future__ import annotations

import re

import geopandas as gpd
from pyrosm import OSM

from common import AOI_PBF, catat_dataset, connect, copy_rows, log, snap_ke_node

logger = log("ETL-03")

BOBOT_KRITIS = {"rumah_sakit": 3, "puskesmas": 2}
FILTER = {
    "amenity": ["hospital", "clinic", "doctors", "school", "townhall", "shelter"],
    "healthcare": True,
    "emergency": ["assembly_point", "shelter"],
    "office": ["government"],
}
PKM = re.compile(r"\b(puskesmas|pkm)\b", re.I)


def jenis(r) -> str | None:
    g = lambda k: str(r.get(k) or "").lower()  # noqa: E731
    nama = str(r.get("name") or "")
    am, hc = g("amenity"), g("healthcare")
    if (am in ("clinic", "hospital", "doctors") or hc) and PKM.search(nama):
        return "puskesmas"
    if am == "hospital" or hc == "hospital":
        return "rumah_sakit"
    if am in ("clinic", "doctors") or hc in ("clinic", "centre", "doctor"):
        return "klinik"
    if am == "school":
        return "sekolah"
    if g("emergency") == "assembly_point":
        return "titik_kumpul"
    if g("emergency") == "shelter" or (am == "shelter" and g("shelter_type") in ("", "emergency", "evacuation")):
        return "shelter"
    if g("office") == "government" or am == "townhall":
        return "kantor_pemerintah"
    return None


def main() -> None:
    osm = OSM(str(AOI_PBF))
    poi = osm.get_pois(custom_filter=FILTER)
    if poi is None or poi.empty:
        raise RuntimeError("tidak ada POI fasilitas di ekstrak AOI")
    poi = poi.to_crs(4326)
    poi["jenis"] = poi.apply(jenis, axis=1)
    poi = poi[poi["jenis"].notna()].copy()
    poi["geometry"] = poi.geometry.representative_point()
    tipe = poi.get("osm_type")
    poi["osm_tipe"] = tipe if tipe is not None else None
    logger.info("Fasilitas: %s", poi["jenis"].value_counts().to_dict())

    with connect() as conn, conn.cursor() as cur:
        cur.execute("TRUNCATE simpul.fasilitas RESTART IDENTITY;")
        copy_rows(
            cur, "simpul.fasilitas", ["osm_id", "osm_tipe", "jenis", "nama", "bobot_kritis", "geom"],
            (
                (int(r.id), r.osm_tipe if isinstance(r.osm_tipe, str) else None, r.jenis,
                 r.name if isinstance(r.name, str) else None, BOBOT_KRITIS.get(r.jenis, 1),
                 f"SRID=4326;{r.geometry.wkt}")
                for r in poi.itertuples()
            ),
        )
        snap_ke_node(cur, "simpul.fasilitas")
        cur.execute("UPDATE simpul.fasilitas SET node_id = NULL WHERE jarak_snap_m > 2000;")
        catat_dataset(cur, "OpenStreetMap POI", "https://www.openstreetmap.org", "ODbL 1.0", "sama dengan graf",
                      "amenity/healthcare/emergency/office; lihat etl/03_fasilitas.py")
        conn.commit()
    logger.info("Selesai: %d fasilitas.", len(poi))


if __name__ == "__main__":
    main()
