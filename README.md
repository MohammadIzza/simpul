<div align="center">

<img src="docs/cover.jpg" alt="SIMPUL — Platform Analisis Dampak Keterputusan Jalan di Kawasan Rawan Gunung Api" width="100%"/>

<br/>

# 🌋 SIMPUL

**Platform Analisis Dampak Keterputusan Jalan di Kawasan Rawan Gunung Api**

<i>Kalau satu jembatan putus, desa mana yang terputus, berapa penduduknya, dan fasilitas apa yang tidak bisa dijangkau?</i>

<br/>

![Python](https://img.shields.io/badge/Python-3.12-3776AB?style=flat-square&logo=python&logoColor=white)
![FastAPI](https://img.shields.io/badge/FastAPI-009688?style=flat-square&logo=fastapi&logoColor=white)
![PostgreSQL](https://img.shields.io/badge/PostgreSQL-16-4169E1?style=flat-square&logo=postgresql&logoColor=white)
![PostGIS](https://img.shields.io/badge/PostGIS-3.4-336791?style=flat-square)
![NetworkX](https://img.shields.io/badge/NetworkX-graf-F7931E?style=flat-square)
![MapLibre](https://img.shields.io/badge/MapLibre_GL_JS-396CB2?style=flat-square&logo=maplibre&logoColor=white)
![OpenStreetMap](https://img.shields.io/badge/OpenStreetMap-7EBC6F?style=flat-square&logo=openstreetmap&logoColor=white)
![Docker](https://img.shields.io/badge/Docker-2496ED?style=flat-square&logo=docker&logoColor=white)

<br/>

[**Fitur**](#-fitur-utama) · [**Cara kerja**](#-cara-kerja) · [**Mulai cepat**](#-mulai-cepat) · [**API**](#-api-backend) · [**Kepatuhan**](#-kepatuhan-aturan-hackathon) · [**Tim**](#-meet-the-team)

</div>

---

> [!WARNING]
> **SIMPUL bukan kanal peringatan resmi.** Status gunung api ditampilkan apa adanya dari [MAGMA Indonesia](https://magma.esdm.go.id) (PVMBG, Badan Geologi) beserta waktu pembaruannya. Untuk peringatan dan rekomendasi resmi, rujuk MAGMA Indonesia, PVMBG, BPBD, dan BNPB.

---

## 📖 Daftar isi

- [Masalah yang kami jawab](#-masalah-yang-kami-jawab)
- [Fitur utama](#-fitur-utama)
- [Cara kerja](#-cara-kerja)
- [Metode analisis](#-metode-analisis)
- [Kontribusi terhadap SDGs](#-kontribusi-terhadap-sdgs)
- [Tech stack](#-tech-stack)
- [Mulai cepat](#-mulai-cepat)
- [API backend](#-api-backend)
- [Kepatuhan aturan hackathon](#-kepatuhan-aturan-hackathon)
- [Struktur repo](#-struktur-repo)
- [Sumber data dan atribusi](#-sumber-data-dan-atribusi)
- [Roadmap](#-roadmap)
- [Meet the Team](#-meet-the-team)

---

## 🎯 Masalah yang kami jawab

Saat erupsi, banjir lahar, atau longsor, kerusakan satu ruas jalan atau jembatan bisa memutus akses seluruh desa ke puskesmas, rumah sakit, dan titik kumpul. Informasi status gunung api sudah tersedia lewat MAGMA. Yang belum ada adalah jawaban cepat untuk pertanyaan berikut:

| Pertanyaan | Jawaban SIMPUL |
| :--- | :--- |
| Ruas mana yang paling berbahaya jika putus? | Daftar prioritas ruas berdasarkan skor |
| Jika ruas ini putus, desa mana yang terisolasi? | Simulasi satu klik di peta |
| Berapa penduduk yang terdampak? | Estimasi dari data penduduk desa dan sebaran permukiman |
| Fasilitas apa yang kehilangan akses? | Daftar RS, puskesmas, sekolah, dan titik kumpul yang terputus |

---

## ✨ Fitur utama

<table>
<tr>
<td width="50%" valign="top">

### 🛰️ Integrasi MAGMA lewat backend
- Login **sekali per jam**, token disimpan di server
- Cache bertanda waktu di PostGIS
- Status gunung api ditampilkan **persis** seperti MAGMA, lengkap dengan waktu pembaruannya
- Secret key **tidak pernah** sampai ke browser

</td>
<td width="50%" valign="top">

### 🗺️ Peta interaktif
- Lapisan **zona bahaya** (radius rekomendasi, KRB, gerakan tanah)
- **Jaringan jalan** dari OpenStreetMap, diwarnai menurut skor prioritas
- **Permukiman** dan batas desa
- **Fasilitas**: RS, puskesmas, sekolah, titik kumpul, shelter

</td>
</tr>
<tr>
<td width="50%" valign="top">

### ✂️ Simulasi ruas putus
- Klik satu ruas jalan atau jembatan
- Hasil: **desa terisolasi** (penuh atau sebagian)
- **Estimasi penduduk** terdampak
- **Fasilitas** yang terputus dan yang kehilangan pengguna
- Tambahan waktu tempuh bila masih ada jalan memutar

</td>
<td width="50%" valign="top">

### 📊 Daftar prioritas ruas
- Skor sederhana dan **transparan**: penduduk, fasilitas, bahaya, jalan memutar, jembatan
- Bobot bisa diatur
- Setiap komponen skor ditampilkan, jadi jelas kenapa satu ruas lebih tinggi
- Ekspor **CSV** untuk lampiran laporan

</td>
</tr>
</table>

---

## ⚙️ Cara kerja

```mermaid
flowchart LR
    subgraph SUMBER["📥 Sumber"]
        M["MAGMA API<br/>status gunung api"]
        O["OpenStreetMap<br/>jalan & fasilitas"]
        D["Batas desa<br/>+ jumlah penduduk"]
        W["WorldPop 100 m<br/>sebaran penduduk"]
    end

    subgraph AMBIL["🔄 Pengambilan"]
        C["magma_client<br/>🔐 pemegang secret<br/>1 login / jam<br/>jeda ≥ 3 detik"]
        E["ETL (sekali)<br/>graf + simplify<br/>snap titik<br/>pohon bridge<br/>skor ruas"]
    end

    DB[("🐘 PostGIS")]
    API["⚡ FastAPI<br/>graf di memori<br/>simulasi & prioritas<br/>tile MVT"]
    UI["🌐 Browser<br/>MapLibre + PMTiles"]

    M --> C --> DB
    O --> E
    D --> E
    W --> E
    E --> DB
    DB --> API -->|JSON + tile| UI

    style C fill:#E8F1FB,stroke:#2F6FB3,stroke-width:2px
```

> [!NOTE]
> Browser **tidak pernah** memanggil MAGMA secara langsung. Frontend hanya membaca cache dari backend SIMPUL, jadi laju panggilan ke MAGMA selalu dikendalikan oleh server.

<details>
<summary><b>🔍 Alur simulasi satu ruas putus (klik untuk buka)</b></summary>

<br/>

```mermaid
sequenceDiagram
    actor U as Pengguna
    participant P as Peta (MapLibre)
    participant A as FastAPI
    participant G as Graf networkx
    participant DB as PostGIS

    U->>P: Klik ruas jalan / jembatan
    P->>A: GET /api/ruas/terdekat?lat&lon
    A->>DB: Cari ruas terdekat (KNN)
    DB-->>A: ruas_id
    P->>A: POST /api/simulasi {ruas_id}
    A->>G: Hapus sisi (restricted_view)
    alt Ruas adalah graph bridge
        G-->>A: Graf terbelah dua sisi
        A->>A: Hitung desa, penduduk, fasilitas di sisi terputus
    else Masih ada jalan memutar
        G-->>A: Dijkstra ulang
        A->>A: Hitung tambahan waktu tempuh
    end
    A-->>P: JSON hasil + geometri
    P-->>U: Sorot desa terisolasi & fasilitas terputus
```

</details>

<details>
<summary><b>🔐 Alur token dan cache MAGMA (klik untuk buka)</b></summary>

<br/>

```mermaid
sequenceDiagram
    participant S as Scheduler
    participant C as magma_client
    participant T as token_magma
    participant M as MAGMA API
    participant K as cache_api

    loop Setiap 5 menit
        S->>C: Tarik status gunung api
        C->>T: Token masih berlaku?
        alt Token kosong atau berumur ≥ 55 menit
            C->>M: Login (maks. 1x per jam)
            M-->>C: Token baru
            C->>T: Simpan token
        end
        Note over C,M: Jeda minimal 3 detik antar panggilan
        C->>M: Ambil status (endpoint resmi saja)
        alt Berhasil
            M-->>C: Data status
            C->>K: Simpan + tanda waktu
        else Gagal
            C->>K: Pakai cache lama, tandai "basi"
        end
    end
```

</details>

---

## 🧮 Metode analisis

<details>
<summary><b>1️⃣ Membangun graf jalan dari OpenStreetMap</b></summary>

<br/>

1. Ekstrak PBF dari Geofabrik dipotong ke area kajian (diperlebar 10 km supaya desa di tepi tidak tampak terisolasi palsu).
2. Jaringan jalan dibaca dengan **pyrosm**, lalu disederhanakan dengan **OSMnx** sehingga satu sisi graf = satu ruas antar persimpangan.
3. Graf dibuat tak berarah dan diciutkan ke `nx.Graph`. Ruas paralel disimpan sebagai daftar, sehingga tidak dianggap memutus graf.
4. Bobot sisi = waktu tempuh dari panjang ruas dan kecepatan default per kelas jalan.

</details>

<details>
<summary><b>2️⃣ Menempelkan penduduk dan fasilitas ke graf</b></summary>

<br/>

Penduduk desa dibagi ke titik permukiman secara proporsional:

$$\mathrm{pop}_i = \mathrm{Pop}_{\text{desa}} \cdot \frac{w_i}{\sum_{j \in \text{desa}} w_j}$$

dengan $w_i$ = nilai sel WorldPop atau jumlah bangunan OSM. Setiap titik populasi dan fasilitas kemudian di-*snap* ke node jalan terdekat memakai index spasial KNN PostGIS.

</details>

<details>
<summary><b>3️⃣ Keterjangkauan desa ke fasilitas</b></summary>

<br/>

Untuk setiap jenis fasilitas, satu **Dijkstra multi-sumber berlabel** menghitung waktu tempuh dari setiap node ke fasilitas terdekat, sekaligus mencatat fasilitas mana yang paling dekat.

</details>

<details>
<summary><b>4️⃣ Simulasi satu ruas putus</b></summary>

<br/>

- **Ruas adalah graph bridge** → graf terbelah. Penduduk di sisi yang tidak memiliki fasilitas jenis tertentu kehilangan akses ke jenis itu.
- **Masih ada jalan memutar** → Dijkstra ulang dan hitung tambahan waktu tempuh, dibobot penduduk.
- Desa berstatus **terisolasi penuh** bila ≥ 90% penduduknya di sisi terputus, dan **sebagian** bila kurang dari itu.

</details>

<details>
<summary><b>5️⃣ Pra-hitung semua ruas lewat pohon bridge</b></summary>

<br/>

Semua graph bridge dicari dengan `nx.bridges`. Komponen 2-edge-connected diciutkan menjadi pohon, lalu jumlah penduduk dan fasilitas per subpohon dihitung sekali jalan. Hasilnya, dampak putus untuk **semua** ruas kritis didapat dalam **O(V + E)**, bukan dengan simulasi satu per satu.

</details>

<details>
<summary><b>6️⃣ Skor prioritas</b></summary>

<br/>

$$S = w_p \, N(\ln(1 + P)) + w_f \, N(F) + w_h \, H + w_d \, N(D) + w_j \, J$$

| Simbol | Arti | Bobot default |
| :---: | :--- | :---: |
| $P$ | Penduduk terisolasi bila ruas putus | 0,35 |
| $F$ | Bobot fasilitas yang terputus (RS 3, puskesmas 2, lainnya 1) | 0,20 |
| $H$ | Paparan zona bahaya (0–1) | 0,20 |
| $D$ | Tambahan orang-jam bila masih ada jalan memutar | 0,15 |
| $J$ | 1 bila ruas berupa jembatan | 0,10 |

$N(\cdot)$ adalah normalisasi min–max atas semua ruas di area kajian.

> [!IMPORTANT]
> Skor ini adalah alat bantu pemilahan buatan tim SIMPUL, **bukan** metode resmi PVMBG atau BNPB.

</details>

---

## 🌍 Kontribusi terhadap SDGs

<div align="center">

![SDG 3](https://img.shields.io/badge/SDG_3-Kehidupan_Sehat_dan_Sejahtera-4C9F38?style=for-the-badge)
![SDG 9](https://img.shields.io/badge/SDG_9-Industri,_Inovasi,_Infrastruktur-FD6925?style=for-the-badge)
![SDG 11](https://img.shields.io/badge/SDG_11-Kota_dan_Permukiman_Berkelanjutan-FD9D24?style=for-the-badge)
![SDG 13](https://img.shields.io/badge/SDG_13-Penanganan_Perubahan_Iklim-3F7E44?style=for-the-badge)

</div>

| SDG | Kontribusi SIMPUL |
| :---: | :--- |
| ![3](https://img.shields.io/badge/3-4C9F38?style=flat-square) | Menunjukkan desa mana yang kehilangan akses ke puskesmas dan rumah sakit saat jalan putus, sehingga layanan kesehatan darurat bisa direncanakan lebih awal |
| ![9](https://img.shields.io/badge/9-FD6925?style=flat-square) | Memeringkat ruas jalan dan jembatan kritis sebagai dasar penguatan infrastruktur yang tangguh |
| ![11](https://img.shields.io/badge/11-FD9D24?style=flat-square) | Mendukung pengurangan jumlah warga terdampak bencana dengan memetakan permukiman yang rawan terisolasi |
| ![13](https://img.shields.io/badge/13-3F7E44?style=flat-square) | Memperkuat kapasitas adaptasi dan ketangguhan masyarakat terhadap bahaya alam |

---

## 🧰 Tech stack

<div align="center">
<br/>

<img src="https://skillicons.dev/icons?i=py,fastapi,postgres,docker,nginx,js&perline=6" alt="Python, FastAPI, PostgreSQL, Docker, nginx, JavaScript" height="64"/>

<br/><br/>

![PostGIS](https://img.shields.io/badge/PostGIS-336791?style=for-the-badge&logo=postgresql&logoColor=white)
![NetworkX](https://img.shields.io/badge/NetworkX-F7931E?style=for-the-badge&logo=python&logoColor=white)
![MapLibre](https://img.shields.io/badge/MapLibre_GL_JS-396CB2?style=for-the-badge&logo=maplibre&logoColor=white)
![OpenStreetMap](https://img.shields.io/badge/OpenStreetMap-7EBC6F?style=for-the-badge&logo=openstreetmap&logoColor=white)
![PMTiles](https://img.shields.io/badge/PMTiles-1E293B?style=for-the-badge)

<br/>

**Python · FastAPI · PostgreSQL + PostGIS · NetworkX · MapLibre GL JS · OpenStreetMap · Docker · nginx**

</div>

<details>
<summary><b>📜 Lisensi tiap komponen runtime</b></summary>

<br/>

| Lapisan | Teknologi | Lisensi |
| :--- | :--- | :--- |
| Basis data | PostgreSQL + PostGIS | PostgreSQL License, GPL-2.0 |
| Backend | Python, FastAPI, Uvicorn | PSF, MIT, BSD-3 |
| Analisis graf | NetworkX | BSD-3 |
| Penjadwal | APScheduler | MIT |
| Klien HTTP | httpx | BSD-3 |
| Peta | MapLibre GL JS + PMTiles | BSD-3 |
| Web server | nginx | BSD-2 |
| Kontainer | Docker Engine | Apache-2.0 |
| ETL | pyrosm, OSMnx, GeoPandas, rasterio, osmium-tool | Open-source, tidak ikut runtime |

</details>

---

## 🚀 Mulai cepat

> [!TIP]
> Prasyarat: **Docker Engine** dan **Docker Compose**. Sisanya berjalan di dalam kontainer.

**1. Clone repo**

```bash
git clone https://github.com/<username>/<nama-repo>.git
cd <nama-repo>
```

**2. Siapkan konfigurasi**

```bash
cp .env.example .env
# isi MAGMA_KEY, MAGMA_SECRET, DB_PASSWORD, ADMIN_TOKEN di .env
```

**3. Nyalakan basis data**

```bash
docker compose up -d db
```

**4. Jalankan ETL (sekali)**

```bash
docker compose run --rm etl python 01_osm_graf.py
docker compose run --rm etl python 02_desa_populasi.py
docker compose run --rm etl python 03_fasilitas.py
docker compose run --rm etl python 04_dampak_skor.py
```

**5. Nyalakan aplikasi**

```bash
docker compose up -d api web
```

Buka **http://localhost:8080** 🎉

<details>
<summary><b>⚙️ Variabel lingkungan</b></summary>

<br/>

| Variabel | Fungsi | Wajib |
| :--- | :--- | :---: |
| `MAGMA_BASE_URL` | Base URL API MAGMA sesuai dokumentasi resmi | ✅ |
| `MAGMA_KEY` | Kredensial dari panitia | ✅ |
| `MAGMA_SECRET` | Kredensial dari panitia, hanya di server | ✅ |
| `MAGMA_MIN_INTERVAL_S` | Jeda antar panggilan, tidak bisa di bawah 3 | ➖ |
| `DB_PASSWORD` | Password PostgreSQL | ✅ |
| `DATABASE_URL` | String koneksi untuk API dan ETL | ✅ |
| `ADMIN_TOKEN` | Untuk endpoint hitung ulang | ✅ |

> [!CAUTION]
> Jangan pernah commit file `.env`. Repo ini hanya menyertakan `.env.example`.

</details>

---

## 🔌 API backend

Semua respons memakai amplop `{"data": ..., "meta": {...}}` dengan koordinat GeoJSON EPSG:4326.

| Method | Endpoint | Fungsi |
| :---: | :--- | :--- |
| ![GET](https://img.shields.io/badge/GET-2EA043?style=flat-square) | `/api/health` | Status DB, graf, dan umur cache |
| ![GET](https://img.shields.io/badge/GET-2EA043?style=flat-square) | `/api/meta` | Versi data, atribusi, penafian |
| ![GET](https://img.shields.io/badge/GET-2EA043?style=flat-square) | `/api/gunung-api` | Status terkini dari cache MAGMA |
| ![GET](https://img.shields.io/badge/GET-2EA043?style=flat-square) | `/api/gunung-api/{kode}` | Detail dan riwayat satu gunung |
| ![GET](https://img.shields.io/badge/GET-2EA043?style=flat-square) | `/api/layers` | Daftar lapisan peta |
| ![GET](https://img.shields.io/badge/GET-2EA043?style=flat-square) | `/tiles/{layer}/{z}/{x}/{y}.pbf` | Tile vektor dari PostGIS |
| ![GET](https://img.shields.io/badge/GET-2EA043?style=flat-square) | `/api/fasilitas` | Fasilitas per jenis |
| ![GET](https://img.shields.io/badge/GET-2EA043?style=flat-square) | `/api/zona-bahaya` | Zona bahaya |
| ![GET](https://img.shields.io/badge/GET-2EA043?style=flat-square) | `/api/desa/{kode_desa}` | Profil dan akses dasar desa |
| ![GET](https://img.shields.io/badge/GET-2EA043?style=flat-square) | `/api/ruas/terdekat` | Ruas terdekat dari titik klik |
| ![GET](https://img.shields.io/badge/GET-2EA043?style=flat-square) | `/api/ruas/{ruas_id}` | Atribut dan dampak satu ruas |
| ![POST](https://img.shields.io/badge/POST-1F6FEB?style=flat-square) | `/api/simulasi` | Simulasi satu ruas putus |
| ![GET](https://img.shields.io/badge/GET-2EA043?style=flat-square) | `/api/prioritas` | Daftar ruas berperingkat |
| ![GET](https://img.shields.io/badge/GET-2EA043?style=flat-square) | `/api/prioritas.csv` | Ekspor CSV |
| ![POST](https://img.shields.io/badge/POST-1F6FEB?style=flat-square) | `/api/admin/hitung-ulang` | Hitung ulang dampak dan skor |

<details>
<summary><b>📦 Contoh: <code>POST /api/simulasi</code></b></summary>

<br/>

**Request**

```json
{
  "ruas_id": 812345,
  "jenis_faskes": ["rumah_sakit", "puskesmas", "titik_kumpul"],
  "sertakan_geometri": true
}
```

**Response (dipersingkat)**

```json
{
  "data": {
    "ruas": { "ruas_id": 812345, "nama": "Jembatan Contoh", "is_jembatan": true, "is_graph_bridge": true },
    "ringkasan": {
      "desa_terisolasi_penuh": 3,
      "desa_terisolasi_sebagian": 2,
      "penduduk_terisolasi": 12450,
      "fasilitas_terputus": 4
    },
    "desa": [
      { "kode_desa": "3404xxxxxx", "nama": "Desa A", "porsi": 0.97, "status": "penuh", "kehilangan_akses_ke": ["rumah_sakit"] }
    ],
    "fasilitas_terputus": [ { "id": 77, "nama": "Puskesmas X", "jenis": "puskesmas" } ]
  },
  "meta": { "versi_graf": "osm-2026-12-10", "durasi_ms": 412 }
}
```

<sub>Angka di atas hanya contoh bentuk respons.</sub>

</details>

<details>
<summary><b>📦 Contoh: <code>GET /api/gunung-api</code></b></summary>

<br/>

```json
{
  "data": [
    {
      "kode": "<kode dari MAGMA>",
      "nama": "<nama dari MAGMA>",
      "status": "<string persis dari MAGMA>",
      "waktu_pembaruan_magma": "<waktu dari MAGMA>",
      "diambil_pada": "<waktu backend menarik data>",
      "basi": false
    }
  ],
  "meta": {
    "sumber": "MAGMA Indonesia – PVMBG, Badan Geologi",
    "penafian": "SIMPUL bukan kanal peringatan resmi. ..."
  }
}
```

</details>

<details>
<summary><b>📦 Contoh: <code>GET /api/prioritas?limit=20</code></b></summary>

<br/>

```json
{
  "data": [
    {
      "peringkat": 1,
      "ruas_id": 812345,
      "skor": 0.83,
      "komponen": { "pop": 0.91, "faskes": 0.75, "bahaya": 1.0, "detour": 0.0, "jembatan": 1.0 },
      "penduduk_terisolasi": 12450
    }
  ],
  "meta": { "bobot": { "pop": 0.35, "faskes": 0.20, "bahaya": 0.20, "detour": 0.15, "jembatan": 0.10 } }
}
```

</details>

---

## ✅ Kepatuhan aturan hackathon

| | Aturan | Cara SIMPUL menegakkannya |
| :---: | :--- | :--- |
| 🔐 | Secret key hanya di server | Kredensial dibaca dari env oleh backend; frontend tidak tahu URL MAGMA; CSP `connect-src 'self'` |
| ⏱️ | Tidak polling di bawah 3 detik | Kunci global + `MIN_INTERVAL_S = max(3.0, config)`; scheduler tiap 5 menit |
| 📜 | Hanya endpoint dari dokumentasi resmi | Allowlist `MAGMA_ENDPOINTS`; panggilan di luar daftar langsung ditolak |
| 🌋 | Status identik dengan MAGMA + waktu pembaruan + penafian | String status disimpan dan dikirim tanpa diubah; setiap respons membawa waktu pembaruan MAGMA dan penafian |
| 🆓 | Semua komponen runtime open-source | Hanya komponen di tabel tech stack; daftar lisensi dibangkitkan otomatis |

Setiap aturan punya uji otomatis:

```bash
docker compose run --rm api pytest -q
```

---

## 🗂️ Struktur repo

```text
simpul/
├── docker-compose.yml
├── .env.example
├── db/
│   └── init/001_schema.sql      # skema + index spasial
├── etl/
│   ├── 01_osm_graf.py           # graf jalan OSM
│   ├── 02_desa_populasi.py      # desa, WorldPop, snap
│   ├── 03_fasilitas.py          # fasilitas, snap
│   └── 04_dampak_skor.py        # pohon bridge + skor
├── api/app/
│   ├── main.py                  # FastAPI
│   ├── magma_client.py          # satu-satunya modul yang menyentuh MAGMA
│   ├── scheduler.py             # tarikan terjadwal
│   ├── graf.py                  # Dijkstra, simulasi, bridge
│   ├── skor.py                  # paparan bahaya & skor
│   ├── routers/
│   └── tests/
└── web/
    ├── index.html
    ├── main.js                  # MapLibre
    └── basemap/aoi.pmtiles
```

---

## 📚 Sumber data dan atribusi

| Data | Sumber | Catatan |
| :--- | :--- | :--- |
| Status gunung api | [MAGMA Indonesia](https://magma.esdm.go.id) – PVMBG, Badan Geologi | Ditampilkan apa adanya |
| Jalan, jembatan, fasilitas | © [OpenStreetMap contributors](https://www.openstreetmap.org/copyright) via [Geofabrik](https://download.geofabrik.de) | ODbL |
| Sebaran penduduk | [WorldPop](https://www.worldpop.org) | CC BY 4.0 |
| Batas dan penduduk desa | _isi sumber yang dipakai_ | |
| Peta dasar | [Protomaps](https://protomaps.com), turunan OpenStreetMap | ODbL |

---

## 🛣️ Roadmap

- [x] Spesifikasi teknis lapisan analisis dan API
- [ ] Graf jalan dan pra-hitung dampak untuk area kajian pertama
- [ ] Simulasi satu ruas putus di peta
- [ ] Daftar prioritas ruas dengan bobot yang bisa diatur
- [ ] Integrasi MAGMA sesuai dokumentasi resmi
- [ ] Simulasi beberapa ruas putus sekaligus
- [ ] Jalur pejalan kaki dan penyeberangan ferry
- [ ] Laporan PDF per kecamatan

---

## 👥 Meet the Team

<p align="center"><i>Orang-orang di balik SIMPUL</i></p>

<table align="center">
  <tr>
    <td align="center" valign="bottom" width="20%">
      <img src="docs/team/aris.png" alt="Muhammad Aris Maulana" width="150"/>
    </td>
    <td align="center" valign="bottom" width="20%">
      <img src="docs/team/ladya.png" alt="Ladya Kalascha" width="150"/>
    </td>
    <td align="center" valign="bottom" width="20%">
      <img src="docs/team/kiki.png" alt="Mohammad Izza Hakiki" width="150"/>
    </td>
    <td align="center" valign="bottom" width="20%">
      <img src="docs/team/khalisa.png" alt="Khalisa Nadya Hakim" width="150"/>
    </td>
    <td align="center" valign="bottom" width="20%">
      <img src="docs/team/nazla.png" alt="Nazla Azzahra" width="150"/>
    </td>
  </tr>
  <tr>
    <td align="center" valign="top">
      <h3>Muhammad Aris Maulana</h3>
      🧭 <i>Project Manager &amp; Business Strategy</i>
      <br/><br/>
      <!-- Isi link GitHub/LinkedIn, atau hapus badge yang tidak dipakai -->
      <a href="https://github.com/USERNAME_GITHUB"><img src="https://img.shields.io/badge/GitHub-181717?style=flat-square&logo=github&logoColor=white" alt="GitHub"/></a>
      <a href="LINK_LINKEDIN"><img src="https://img.shields.io/badge/LinkedIn-0A66C2?style=flat-square&logo=linkedin&logoColor=white" alt="LinkedIn"/></a>
    </td>
    <td align="center" valign="top">
      <h3>Ladya Kalascha</h3>
      🛰️ <i>API &amp; Geospatial Data Engineer</i>
      <br/><br/>
      <!-- Isi link GitHub/LinkedIn, atau hapus badge yang tidak dipakai -->
      <a href="https://github.com/USERNAME_GITHUB"><img src="https://img.shields.io/badge/GitHub-181717?style=flat-square&logo=github&logoColor=white" alt="GitHub"/></a>
      <a href="LINK_LINKEDIN"><img src="https://img.shields.io/badge/LinkedIn-0A66C2?style=flat-square&logo=linkedin&logoColor=white" alt="LinkedIn"/></a>
    </td>
    <td align="center" valign="top">
      <h3>Mohammad Izza Hakiki</h3>
      💻 <i>Fullstack Developer</i>
      <br/><br/>
      <!-- Isi link GitHub/LinkedIn, atau hapus badge yang tidak dipakai -->
      <a href="https://github.com/USERNAME_GITHUB"><img src="https://img.shields.io/badge/GitHub-181717?style=flat-square&logo=github&logoColor=white" alt="GitHub"/></a>
      <a href="LINK_LINKEDIN"><img src="https://img.shields.io/badge/LinkedIn-0A66C2?style=flat-square&logo=linkedin&logoColor=white" alt="LinkedIn"/></a>
    </td>
    <td align="center" valign="top">
      <h3>Khalisa Nadya Hakim</h3>
      💻 <i>Fullstack Developer</i>
      <br/><br/>
      <!-- Isi link GitHub/LinkedIn, atau hapus badge yang tidak dipakai -->
      <a href="https://github.com/USERNAME_GITHUB"><img src="https://img.shields.io/badge/GitHub-181717?style=flat-square&logo=github&logoColor=white" alt="GitHub"/></a>
      <a href="LINK_LINKEDIN"><img src="https://img.shields.io/badge/LinkedIn-0A66C2?style=flat-square&logo=linkedin&logoColor=white" alt="LinkedIn"/></a>
    </td>
    <td align="center" valign="top">
      <h3>Nazla Azzahra</h3>
      🎨 <i>UI/UX Designer</i>
      <br/><br/>
      <!-- Isi link GitHub/LinkedIn, atau hapus badge yang tidak dipakai -->
      <a href="https://github.com/USERNAME_GITHUB"><img src="https://img.shields.io/badge/GitHub-181717?style=flat-square&logo=github&logoColor=white" alt="GitHub"/></a>
      <a href="LINK_LINKEDIN"><img src="https://img.shields.io/badge/LinkedIn-0A66C2?style=flat-square&logo=linkedin&logoColor=white" alt="LinkedIn"/></a>
    </td>
  </tr>
</table>

<br/>

<div align="center">

Dibuat untuk **MAGMA API Hackathon 2026** · Badan Geologi, Kementerian ESDM

<br/>

<img src="https://img.shields.io/badge/Proposed_by-Voyage_Team-2E3150?style=for-the-badge" alt="Voyage Team"/>
<img src="https://img.shields.io/badge/Universitas_Diponegoro-F2A541?style=for-the-badge" alt="Universitas Diponegoro"/>

<h2>⛵ Voyage Team</h2>

</div>
