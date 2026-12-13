"""
Paparan bahaya dan skor prioritas ruas (Langkah 6).

S = w_p·N(ln(1+P)) + w_f·N(F) + w_h·H + w_d·N(D) + w_j·J

P = penduduk terisolasi bila ruas putus, F = jumlah bobot_kritis fasilitas terputus
(jenis terpilih), H = paparan bahaya 0–1, D = tambahan orang-jam (ruas bukan bridge),
J = 1 bila jembatan fisik. N = normalisasi min–max atas semua ruas (0 bila semua sama).

Skor ini alat bantu memilah buatan SIMPUL, bukan metode resmi PVMBG atau BNPB.
"""

from __future__ import annotations

import math
import re
from dataclasses import dataclass
from typing import Any, Iterable, Sequence

BOBOT_DEFAULT = {"pop": 0.35, "faskes": 0.20, "bahaya": 0.20, "detour": 0.15, "jembatan": 0.10}

# Paparan bahaya per jenis zona: b(z); m(z) = level/4 untuk zona gunung api [ASUMSI]
B_ZONA = {
    ("radius_rekomendasi", None): 1.0,
    ("krb_gunungapi", 3): 1.0,
    ("krb_gunungapi", 2): 0.6,
    ("krb_gunungapi", 1): 0.3,
    ("gerakan_tanah", 3): 0.8,
    ("gerakan_tanah", 2): 0.5,
    ("gerakan_tanah", 1): 0.2,
}

RADIUS_DEFAULT_KM = {1: 0.0, 2: 1.0, 3: 3.0, 4: 6.0}


def b_zona(jenis: str, tingkat: int | None) -> float:
    if jenis == "radius_rekomendasi":
        return 1.0
    return B_ZONA.get((jenis, tingkat), 0.0)


def m_zona(jenis: str, level: int | None) -> float:
    if jenis == "gerakan_tanah":
        return 1.0
    if level is None:
        return 1.0  # parse gagal → konservatif
    return max(0.0, min(1.0, level / 4.0))


def radius_rekomendasi_km(rekomendasi: str | None, level: int | None) -> float:
    """
    Radius umum dari teks rekomendasi MAGMA.

    Prioritas: angka yang didahului kata "radius" (radius umum dari puncak/kawah). Jarak
    sektoral ("sejauh 7 km ke arah ...") tidak dipakai untuk lingkaran agar tidak melebih-lebihkan
    zona ke segala arah; bila tidak ada kata radius, pakai jarak terbesar yang disebut. Bila
    teks kosong, pakai radius default per level. [ASUMSI]
    """
    if rekomendasi:
        teks = rekomendasi.lower().replace(",", ".")
        radius = [float(x) for x in re.findall(r"radius[^0-9\n]{0,25}(\d+(?:\.\d+)?)\s*(?:km|kilometer)", teks)]
        radius = [r for r in radius if 0.2 <= r <= 30]
        if radius:
            return max(radius)
        semua = [float(x) for x in re.findall(r"(\d+(?:\.\d+)?)\s*(?:km|kilometer)", teks)]
        semua = [r for r in semua if 0.2 <= r <= 30]
        if semua:
            return max(semua)
    return RADIUS_DEFAULT_KM.get(level or 1, 0.0)


def normalisasi_bobot(bobot: dict[str, float] | None) -> dict[str, float]:
    b = dict(BOBOT_DEFAULT)
    if bobot:
        for k, v in bobot.items():
            if k in b and v is not None:
                if v < 0:
                    raise ValueError(f"bobot {k} negatif")
                b[k] = float(v)
    total = sum(b.values())
    if total <= 0:
        raise ValueError("jumlah bobot harus > 0")
    return {k: v / total for k, v in b.items()}


def _minmax(values: Sequence[float]) -> tuple[float, float]:
    if not values:
        return 0.0, 0.0
    return min(values), max(values)


def _n(x: float, lo: float, hi: float) -> float:
    return 0.0 if hi <= lo else (x - lo) / (hi - lo)


@dataclass
class KomponenRuas:
    ruas_id: int
    P: float
    F_per_jenis: dict[str, float]
    H: float
    D: float
    J: float


def hitung_skor(
    baris: Iterable[KomponenRuas],
    bobot: dict[str, float] | None = None,
    jenis_faskes: Iterable[str] | None = None,
) -> list[dict[str, Any]]:
    """Hitung skor semua ruas lalu urutkan (seri diurutkan menurut P)."""
    w = normalisasi_bobot(bobot)
    jenis = set(jenis_faskes) if jenis_faskes else None
    data = list(baris)
    lnP = [math.log1p(max(r.P, 0.0)) for r in data]
    F = [sum(v for j, v in r.F_per_jenis.items() if jenis is None or j in jenis) for r in data]
    D = [max(r.D, 0.0) for r in data]
    (pl, ph), (fl, fh), (dl, dh) = _minmax(lnP), _minmax(F), _minmax(D)

    out = []
    for r, lp, f, d in zip(data, lnP, F, D):
        komp = {
            "pop": _n(lp, pl, ph),
            "faskes": _n(f, fl, fh),
            "bahaya": max(0.0, min(1.0, r.H)),
            "detour": _n(d, dl, dh),
            "jembatan": 1.0 if r.J else 0.0,
        }
        skor = sum(w[k] * komp[k] for k in w)
        out.append({"ruas_id": r.ruas_id, "skor": skor, "komponen": komp, "P": r.P, "F": f, "D": d})
    out.sort(key=lambda x: (-x["skor"], -x["P"]))
    for i, x in enumerate(out, 1):
        x["peringkat"] = i
    return out
