"""Amplop respons {"data": ..., "meta": {...}} dan galat seragam SIMPUL."""

from __future__ import annotations

from typing import Any

from fastapi import HTTPException

PENAFIAN = (
    "SIMPUL bukan kanal peringatan resmi. Status gunung api ditampilkan apa adanya dari MAGMA Indonesia "
    "(PVMBG, Badan Geologi) beserta waktu pembaruannya. Untuk peringatan dan rekomendasi resmi, rujuk "
    "MAGMA Indonesia, PVMBG, BPBD, dan BNPB."
)
PENAFIAN_SKOR = (
    "Skor prioritas adalah alat bantu memilah buatan SIMPUL, bukan metode resmi PVMBG atau BNPB."
)


def ok(data: Any, **meta: Any) -> dict[str, Any]:
    return {"data": data, "meta": meta}


class GalatSimpul(HTTPException):
    def __init__(self, status_code: int, error: str, detail: str | None = None) -> None:
        super().__init__(status_code=status_code, detail=detail)
        self.error = error


def tidak_valid(detail: str) -> GalatSimpul:
    return GalatSimpul(400, "parameter_tidak_valid", detail)


def tidak_ditemukan(detail: str | None = None) -> GalatSimpul:
    return GalatSimpul(404, "tidak_ditemukan", detail)


def belum_siap(detail: str) -> GalatSimpul:
    return GalatSimpul(503, "belum_siap", detail)
