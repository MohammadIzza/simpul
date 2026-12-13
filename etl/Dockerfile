# Kontainer ETL Offline SIMPUL — WAJIB berbasis Debian (python:3.12-slim), DILARANG Alpine
FROM python:3.12-slim

ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    PIP_NO_CACHE_DIR=1

# Instalasi osmium-tool dan pustaka native geospasial (GDAL/GEOS/PROJ) untuk pyrosm, rasterio, geopandas
RUN apt-get update && apt-get install -y --no-install-recommends \
    osmium-tool \
    build-essential \
    gdal-bin \
    libgdal-dev \
    libgeos-dev \
    libproj-dev \
    libspatialindex-dev \
    && rm -rf /var/lib/apt/lists/*

WORKDIR /etl

COPY requirements.txt /etl/requirements.txt
RUN pip install --upgrade pip && pip install -r /etl/requirements.txt

COPY common.py aoi.json 01_osm_graf.py 02_desa_populasi.py 03_fasilitas.py 04_dampak_skor.py /etl/

# Default: jalankan seluruh urutan ETL 01 -> 04 secara berurutan
CMD ["sh", "-c", "python 01_osm_graf.py && python 02_desa_populasi.py && python 03_fasilitas.py && python 04_dampak_skor.py"]
