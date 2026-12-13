"""Mesin perhitungan skor kerentanan ruas jalan, risiko desa, dan dampak simulasi SIMPUL."""

from __future__ import annotations

from dataclasses import dataclass

LEVEL_AKTIVITAS_BOBOT: dict[int, float] = {
    1: 0.40,  # Level I (Normal)
    2: 0.65,  # Level II (Waspada)
    3: 0.85,  # Level III (Siaga)
    4: 1.00,  # Level IV (Awas)
}


def clamp(value: float, low: float = 0.0, high: float = 100.0) -> float:
    return max(low, min(high, value))


def classify_kerentanan(skor: float) -> str:
    """Klasifikasi standar 4 tingkat kerentanan SIMPUL (0–100)."""
    if skor >= 75.0:
        return "kritis"
    if skor >= 50.0:
        return "tinggi"
    if skor >= 25.0:
        return "sedang"
    return "rendah"


def hitung_skor_bahaya_gunung(
    jarak_gunung_m: float | None,
    radius_bahaya_km: float = 3.0,
    level_aktivitas: int = 1,
) -> float:
    """Menghitung skor paparan bahaya gunung api (0–100) berdasarkan jarak & status MAGMA."""
    if jarak_gunung_m is None or jarak_gunung_m < 0:
        return 0.0
    radius_m = max(radius_bahaya_km, 2.0) * 1000.0
    peluruhan = max(0.0, 1.0 - (jarak_gunung_m / (radius_m * 3.0)))
    bobot_level = LEVEL_AKTIVITAS_BOBOT.get(int(level_aktivitas), 0.5)
    return round(clamp(peluruhan * bobot_level * 100.0), 2)


@dataclass(frozen=True)
class SkorKerentananRuas:
    skor_total: float
    kelas: str
    komponen_populasi: float
    komponen_bahaya_gunung: float
    komponen_topologi: float
    komponen_detour: float

    def as_dict(self) -> dict[str, float | str]:
        return {
            "skor_kerentanan": self.skor_total,
            "kelas_kerentanan": self.kelas,
            "komponen": {
                "populasi_terisolasi": self.komponen_populasi,
                "bahaya_gunung_api": self.komponen_bahaya_gunung,
                "kritikalitas_topologi": self.komponen_topologi,
                "penambahan_jarak_detour": self.komponen_detour,
            },
        }


def hitung_skor_kerentanan_ruas(
    *,
    jiwa_terisolasi: int,
    total_populasi_aoi: int,
    delta_jarak_rata_m: float,
    is_jembatan_kritis: bool,
    is_jembatan_fisik: bool,
    betweenness_norm: float,
    jarak_gunung_m: float | None,
    radius_bahaya_km: float = 3.0,
    level_aktivitas: int = 1,
) -> SkorKerentananRuas:
    """Menghitung skor kerentanan komposit ruas jalan (skala 0–100)."""
    denom_pop = max(int(total_populasi_aoi), 1)
    komp_pop = round(clamp((max(jiwa_terisolasi, 0) / denom_pop) * 300.0), 2)
    komp_detour = round(clamp((max(delta_jarak_rata_m, 0.0) / 8000.0) * 100.0), 2)

    if is_jembatan_kritis:
        komp_topo = 100.0
    elif is_jembatan_fisik:
        komp_topo = round(clamp(max(65.0, betweenness_norm)), 2)
    else:
        komp_topo = round(clamp(betweenness_norm), 2)

    komp_bahaya = hitung_skor_bahaya_gunung(
        jarak_gunung_m=jarak_gunung_m,
        radius_bahaya_km=radius_bahaya_km,
        level_aktivitas=level_aktivitas,
    )

    total = round(
        clamp(
            0.35 * komp_pop
            + 0.25 * komp_bahaya
            + 0.25 * komp_topo
            + 0.15 * komp_detour
        ),
        2,
    )
    return SkorKerentananRuas(
        skor_total=total,
        kelas=classify_kerentanan(total),
        komponen_populasi=komp_pop,
        komponen_bahaya_gunung=komp_bahaya,
        komponen_topologi=komp_topo,
        komponen_detour=komp_detour,
    )


def hitung_skor_skenario_simulasi(
    *,
    jiwa_terisolasi: int,
    jiwa_terdampak_detour: int,
    total_populasi_aoi: int,
    fasilitas_terputus: int,
    delta_jarak_rata_m: float,
    tambahan_komponen_terpisah: int,
) -> dict[str, float | str]:
    """Menghitung skor dampak agregat (0–100) dari skenario pemutusan multi-ruas."""
    denom_pop = max(int(total_populasi_aoi), 1)
    rasio_isolasi = clamp((max(jiwa_terisolasi, 0) / denom_pop) * 260.0)
    rasio_detour_pop = clamp((max(jiwa_terdampak_detour, 0) / denom_pop) * 120.0)
    penalti_detour = clamp((max(delta_jarak_rata_m, 0.0) / 10000.0) * 100.0)
    penalti_faskes = clamp(max(fasilitas_terputus, 0) * 25.0)
    penalti_fragmentasi = clamp(max(tambahan_komponen_terpisah, 0) * 20.0)

    skor = round(
        clamp(
            0.40 * rasio_isolasi
            + 0.15 * rasio_detour_pop
            + 0.20 * penalti_detour
            + 0.15 * penalti_faskes
            + 0.10 * penalti_fragmentasi
        ),
        2,
    )
    return {
        "skor_dampak_skenario": skor,
        "kelas_dampak": classify_kerentanan(skor),
    }
