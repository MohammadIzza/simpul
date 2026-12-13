# **Spesifikasi teknis SIMPUL: lapisan analisis data dan API**

## **Ringkasan dan legenda**

SIMPUL membangun graf jalan OpenStreetMap satu kali di tahap ETL, menyimpannya di PostGIS, memuatnya ke networkx saat API menyala, lalu menjawab simulasi putus ruas dan daftar prioritas dari graf itu. Data MAGMA hanya diambil oleh backend, disimpan sebagai cache bertanda waktu, dan diteruskan ke peta tanpa diubah.  
Cakupan demo: satu area kajian (AOI) setingkat 1–4 kabupaten di sekitar satu gunung api, misalnya Merapi (Sleman, Magelang, Klaten, Boyolali) atau Semeru (Lumajang). Graf satu kabupaten biasanya puluhan ribu node, cukup kecil untuk networkx dalam memori.  
Setiap pernyataan teknis di dokumen ini diberi salah satu tanda berikut:

| Tanda | Arti | Tindakan |
| :---- | :---- | :---- |
| **\[YAKIN\]** | Aturan yang kamu tetapkan, atau teknologi dan algoritma yang mapan | Langsung dikoding |
| **\[ASUMSI\]** | Keputusan desain dariku (ambang, bobot, nama tabel) | Boleh diubah tanpa merusak arsitektur |
| **\[CEK\]** | Bergantung pada dokumentasi resmi MAGMA atau sumber data yang belum bisa diverifikasi | Cocokkan begitu dokumentasi dan kredensial dibuka |

Aku tidak menemukan dokumentasi API MAGMA yang publik saat menulis ini. Jadi semua path, nama field, format token, dan batas laju MAGMA di sini adalah **\[CEK\]**. Kode harus mengisolasinya di satu modul (magma\_client.py) supaya penyesuaiannya cukup di satu tempat.

## **Arsitektur alur data**

![Diagram arsitektur alur data SIMPUL][image1]  
arsitektur alur data SIMPUL · 4 sumber, 1 klien MAGMA, 1 basis data  
Data statis masuk lewat ETL sekali, data MAGMA lewat satu klien terjadwal; keduanya berakhir di PostGIS, dan browser hanya membaca dari FastAPI.

## **Model data PostGIS**

Semua tabel ada di skema simpul, geometri disimpan di EPSG:4326, dan panjang dihitung dengan ST\_Length(geom::geography). Ada 12 tabel: 8 tabel statis diisi ETL, 4 tabel dinamis diisi backend. Nama tabel dan kolom berstatus **\[ASUMSI\]**; tipe dan index berstatus **\[YAKIN\]**.

### **Ringkasan tabel**

| Tabel | Isi | Diisi oleh | Frekuensi |
| :---- | :---- | :---- | :---- |
| aoi | Batas area kajian | ETL, manual | Sekali |
| desa | Batas dan penduduk desa | ETL dari batas desa \+ data penduduk | Sekali |
| titik\_populasi | Titik permukiman berbobot penduduk | ETL dari WorldPop atau bangunan OSM | Sekali |
| fasilitas | RS, puskesmas, sekolah, titik kumpul | ETL dari OSM | Per pembaruan OSM |
| node\_jalan | Simpul graf | ETL dari OSM | Per pembaruan OSM |
| ruas\_jalan | Ruas graf (sisi) | ETL dari OSM | Per pembaruan OSM |
| zona\_bahaya | KRB, radius rekomendasi, gerakan tanah | ETL \+ backend | Saat status berubah |
| gunung\_api\_status | Status mentah MAGMA \+ riwayat | Backend (scheduler) | Tiap tarikan MAGMA |
| cache\_api | Respons API eksternal bertanda waktu | Backend | Tiap tarikan |
| token\_magma | Token sesi MAGMA | Backend | Maks. 1 login per jam |
| ruas\_dampak | Hasil pra-hitung dampak dan skor per ruas | Job analisis | Setelah ETL dan saat zona berubah |
| meta\_dataset | Nama sumber, URL, lisensi, versi, waktu unduh | ETL | Tiap unduhan |

### **desa**

| Kolom | Tipe | Keterangan | Sumber |
| :---- | :---- | :---- | :---- |
| kode\_desa | text PK | Kode wilayah Kemendagri 10 digit | Batas desa **\[CEK\]** |
| nama, kecamatan, kabupaten, provinsi | text | Nama wilayah | Batas desa |
| penduduk | integer | Jumlah penduduk desa | BPS/Dukcapil **\[CEK\]** |
| tahun\_penduduk | smallint | Tahun data penduduk | Sumber penduduk |
| sumber\_penduduk | text | Nama sumber, untuk atribusi | ETL |
| geom | geometry(MultiPolygon,4326) | Batas desa | Batas desa |
| titik\_pusat | geometry(Point,4326) | ST\_PointOnSurface(geom), dipakai bila tak ada titik permukiman | ETL |

### **titik\_populasi**

Titik ini membawa penduduk ke graf: setiap titik di-*snap* ke node jalan terdekat.

| Kolom | Tipe | Keterangan | Sumber |
| :---- | :---- | :---- | :---- |
| id | bigserial PK |  | ETL |
| kode\_desa | text FK → desa | Desa tempat titik berada | ST\_Within |
| bobot | real | Nilai sel WorldPop atau 1 per bangunan | WorldPop / OSM building=\* |
| populasi | real | Penduduk desa dibagi proporsional bobot (rumus di bagian analisis) | ETL |
| sumber | text | worldpop, osm\_building, atau titik\_pusat | ETL |
| node\_id | bigint FK → node\_jalan | Node terdekat | Snap KNN |
| jarak\_snap\_m | real | Jarak ke node | Snap KNN |
| geom | geometry(Point,4326) |  | ETL |

### **fasilitas**

| Kolom | Tipe | Keterangan | Sumber |
| :---- | :---- | :---- | :---- |
| id | bigserial PK |  | ETL |
| osm\_id | bigint | ID elemen OSM | OSM |
| jenis | text CHECK | rumah\_sakit, puskesmas, klinik, sekolah, titik\_kumpul, shelter, kantor\_pemerintah | Pemetaan tag OSM (bagian analisis) |
| nama | text | Tag name | OSM |
| bobot\_kritis | smallint | RS 3, puskesmas 2, lainnya 1 **\[ASUMSI\]** | Konfigurasi |
| node\_id, jarak\_snap\_m | bigint, real | Hasil snap | Snap KNN |
| geom | geometry(Point,4326) | Titik, atau ST\_PointOnSurface untuk poligon | OSM |

### **node\_jalan dan ruas\_jalan**

| Tabel.Kolom | Tipe | Keterangan | Sumber |
| :---- | :---- | :---- | :---- |
| node\_jalan.node\_id | bigint PK | ID node OSM di ujung ruas | OSM |
| node\_jalan.komponen | integer | ID komponen 2-edge-connected | Job analisis |
| node\_jalan.geom | geometry(Point,4326) |  | OSM |
| ruas\_jalan.ruas\_id | bigint PK | ID internal ruas tersederhanakan | ETL |
| ruas\_jalan.u, ruas\_jalan.v | bigint FK | Node ujung | ETL |
| ruas\_jalan.osm\_way\_ids | bigint\[\] | Way OSM penyusun ruas | OSM |
| ruas\_jalan.nama | text | Tag name atau ref | OSM |
| ruas\_jalan.highway | text | Kelas jalan | OSM |
| ruas\_jalan.is\_jembatan | boolean | Ada bridge=yes di salah satu way | OSM |
| ruas\_jalan.panjang\_m | real | Panjang geodesik | ST\_Length(geom::geography) |
| ruas\_jalan.kecepatan\_kmh | real | Dari tag maxspeed, kalau kosong dari tabel default per kelas **\[ASUMSI\]** | OSM \+ konfigurasi |
| ruas\_jalan.waktu\_tempuh\_s | real | panjang\_m / (kecepatan\_kmh / 3.6) | ETL |
| ruas\_jalan.is\_graph\_bridge | boolean | Jika diputus, graf terbelah | Job analisis |
| ruas\_jalan.geom | geometry(LineString,4326) |  | OSM |

### **zona\_bahaya**

| Kolom | Tipe | Keterangan | Sumber |
| :---- | :---- | :---- | :---- |
| id | bigserial PK |  |  |
| jenis | text CHECK | krb\_gunungapi, radius\_rekomendasi, gerakan\_tanah |  |
| kode\_gunung | text NULL | Untuk zona gunung api | MAGMA **\[CEK\]** |
| tingkat | smallint | KRB I–III, atau kerentanan 1–3 | Sumber zona |
| label | text | Teks asli dari sumber | Sumber zona |
| sumber, berlaku\_sejak, diambil\_pada | text, timestamptz, timestamptz | Atribusi dan waktu |  |
| geom | geometry(MultiPolygon,4326) |  | Peta KRB **\[CEK\]**, atau ST\_Buffer(kawah::geography, radius\_m) dari rekomendasi MAGMA |

### **gunung\_api\_status**

Tabel ini menyimpan apa yang MAGMA kirim, apa adanya. Satu baris per kombinasi gunung dan waktu pembaruan MAGMA.

| Kolom | Tipe | Keterangan | Sumber |
| :---- | :---- | :---- | :---- |
| id | bigserial PK |  |  |
| kode\_gunung | text | Kode gunung dari MAGMA | MAGMA **\[CEK\]** |
| nama | text | Nama persis dari MAGMA | MAGMA |
| status\_mentah | text | String status persis, tidak diterjemahkan | MAGMA **\[CEK\]** |
| level\_angka | smallint NULL | Hasil parse 1–4, hanya untuk skor internal, tidak pernah ditampilkan | Backend |
| rekomendasi | text NULL | Teks rekomendasi persis | MAGMA **\[CEK\]** |
| waktu\_pembaruan\_magma | timestamptz | Waktu pembaruan menurut MAGMA | MAGMA **\[CEK\]** |
| diambil\_pada | timestamptz | Waktu backend menarik data | Backend |
| payload | jsonb | Objek mentah, untuk audit | MAGMA |
| geom | geometry(Point,4326) NULL | Koordinat puncak/kawah | MAGMA **\[CEK\]** |

Unique constraint: (kode\_gunung, waktu\_pembaruan\_magma). View v\_status\_terkini mengambil baris dengan waktu\_pembaruan\_magma terbaru per gunung.

### **cache\_api dan token\_magma**

| Tabel.Kolom | Tipe | Keterangan |
| :---- | :---- | :---- |
| cache\_api.cache\_key | text PK | sha256(endpoint \+ params terurut) |
| cache\_api.endpoint | text | Kunci di allowlist, bukan URL bebas |
| cache\_api.params | jsonb | Parameter permintaan |
| cache\_api.status\_http | smallint | Kode HTTP terakhir |
| cache\_api.body | jsonb | Respons mentah |
| cache\_api.diambil\_pada | timestamptz | Kapan ditarik |
| cache\_api.segar\_sampai | timestamptz | Batas cache dianggap segar |
| cache\_api.basi\_maks | timestamptz | Batas cache boleh ditampilkan dengan tanda basi |
| token\_magma.id | smallint PK, CHECK (id \= 1\) | Satu baris saja |
| token\_magma.token | text | Token sesi, tidak pernah dikirim ke klien |
| token\_magma.login\_pada | timestamptz | Dipakai untuk aturan 1 login per jam |
| token\_magma.kedaluwarsa\_pada | timestamptz NULL | Dari respons login bila ada **\[CEK\]** |

### **ruas\_dampak**

| Kolom | Tipe | Keterangan |
| :---- | :---- | :---- |
| ruas\_id | bigint PK FK |  |
| populasi\_terisolasi | real | Penduduk di sisi terputus |
| populasi\_tanpa\_faskes | jsonb | Per jenis fasilitas, mis. {"puskesmas": 4210} |
| fasilitas\_terputus | jsonb | Daftar ID dan bobot fasilitas di sisi terputus |
| desa\_terdampak | jsonb | \[{kode\_desa, populasi, porsi}\] |
| tambahan\_waktu\_s | real NULL | Untuk ruas bukan graph bridge |
| paparan\_bahaya | real | 0–1 |
| skor | real | Skor prioritas |
| peringkat | integer |  |
| versi\_graf | text | Mis. osm-2026-12-10 |
| dihitung\_pada | timestamptz |  |

### **Index**

`CREATE INDEX ON simpul.desa USING GIST (geom);`  
`CREATE INDEX ON simpul.titik_populasi USING GIST (geom);`  
`CREATE INDEX ON simpul.titik_populasi (node_id);`  
`CREATE INDEX ON simpul.fasilitas USING GIST (geom);`  
`CREATE INDEX ON simpul.fasilitas (jenis);`  
`CREATE INDEX ON simpul.node_jalan USING GIST (geom);`  
`CREATE INDEX ON simpul.ruas_jalan USING GIST (geom);`  
`CREATE INDEX ON simpul.ruas_jalan (u);`  
`CREATE INDEX ON simpul.ruas_jalan (v);`  
`CREATE INDEX ON simpul.zona_bahaya USING GIST (geom);`  
`CREATE INDEX ON simpul.gunung_api_status (kode_gunung, waktu_pembaruan_magma DESC);`  
`CREATE INDEX ON simpul.ruas_dampak (peringkat);`  
Index GIST dipakai oleh tile vektor (&& dengan kotak tile), pencarian ruas terdekat (operator KNN \<-\>), dan uji irisan ruas dengan zona bahaya (ST\_Intersects).

## **Endpoint backend SIMPUL**

Frontend hanya memanggil endpoint di bawah ini; tidak ada satu pun yang meneruskan permintaan langsung ke MAGMA. Semua respons JSON memakai amplop {"data": ..., "meta": {...}}, koordinat dalam GeoJSON EPSG:4326. Path dan bentuk respons berstatus **\[ASUMSI\]** dan bisa kamu ubah bebas.

| Method | Path | Parameter | Isi respons | Sumber data |
| :---- | :---- | :---- | :---- | :---- |
| GET | /api/health | – | Status DB, graf termuat, umur cache MAGMA | Proses API |
| GET | /api/meta | – | Versi graf, versi dataset, atribusi, teks penafian | meta\_dataset, konfigurasi |
| GET | /api/gunung-api | aoi\_only (bool, default false) | Daftar status terkini | v\_status\_terkini |
| GET | /api/gunung-api/{kode} | – | Satu gunung \+ riwayat 10 pembaruan terakhir | gunung\_api\_status |
| GET | /api/layers | – | Daftar lapisan peta, URL tile/GeoJSON, gaya default | Konfigurasi |
| GET | /tiles/{layer}/{z}/{x}/{y}.pbf | layer ∈ ruas, desa, zona, fasilitas | Tile vektor MVT | ST\_AsMVT atas tabel terkait |
| GET | /api/fasilitas | jenis, bbox | GeoJSON FeatureCollection | fasilitas |
| GET | /api/zona-bahaya | jenis, kode\_gunung | GeoJSON FeatureCollection | zona\_bahaya |
| GET | /api/desa/{kode\_desa} | – | Profil desa \+ akses dasar ke tiap jenis fasilitas | desa, hasil analisis dasar |
| GET | /api/ruas/terdekat | lat, lon, radius\_m (default 200\) | Satu ruas terdekat dari titik klik | ruas\_jalan (KNN) |
| GET | /api/ruas/{ruas\_id} | – | Atribut ruas \+ dampak pra-hitung | ruas\_jalan, ruas\_dampak |
| POST | /api/simulasi | Body JSON, lihat di bawah | Hasil simulasi putus | Graf networkx di memori |
| GET | /api/prioritas | limit (default 20, maks 200), jenis\_faskes, w\_pop, w\_faskes, w\_bahaya, w\_detour, w\_jembatan | Daftar ruas berperingkat | ruas\_dampak, dihitung ulang bila bobot diganti |
| GET | /api/prioritas.csv | Sama dengan di atas | CSV untuk lampiran | Sama |
| POST | /api/admin/hitung-ulang | Header X-Admin-Token | ID job | Job analisis |

Frontend sebaiknya memanggil /api/gunung-api paling cepat tiap 60 detik **\[ASUMSI\]**. Endpoint ini hanya membaca cache dari PostGIS, jadi seberapa sering pun dipanggil, laju panggilan ke MAGMA tetap dikendalikan scheduler di backend.

### **GET /api/gunung-api**

`{`  
  `"data": [`  
    `{`  
      `"kode": "MER",`  
      `"nama": "Merapi",`  
      `"status": "<string persis dari MAGMA>",`  
      `"rekomendasi": "<teks persis dari MAGMA>",`  
      `"waktu_pembaruan_magma": "2026-12-12T06:00:00+07:00",`  
      `"diambil_pada": "2026-12-12T06:03:12+07:00",`  
      `"koordinat": [110.446, -7.541],`  
      `"basi": false`  
    `}`  
  `],`  
  `"meta": {`  
    `"sumber": "MAGMA Indonesia – PVMBG, Badan Geologi",`  
    `"tautan_sumber": "https://magma.esdm.go.id",`  
    `"penafian": "SIMPUL bukan kanal peringatan resmi. Untuk status dan rekomendasi resmi, rujuk MAGMA Indonesia dan PVMBG.",`  
    `"umur_cache_s": 191`  
  `}`  
`}`  
Kode MER, koordinat, dan format waktu hanyalah contoh bentuk. Nama field mentah MAGMA **\[CEK\]**; field keluaran kita tetap seperti di atas. basi: true muncul bila tarikan terakhir gagal dan data yang tampil lebih tua dari batas segar.

### **POST /api/simulasi**

Request:  
`{`  
  `"ruas_id": 812345,`  
  `"jenis_faskes": ["rumah_sakit", "puskesmas", "titik_kumpul"],`  
  `"sertakan_geometri": true`  
`}`  
Satu ruas per permintaan, sesuai fitur 3\. Kalau nanti ingin beberapa ruas, ubah ruas\_id menjadi ruas\_ids (maks 5\) tanpa mengubah algoritma.  
Response:  
`{`  
  `"data": {`  
    `"ruas": {`  
      `"ruas_id": 812345,`  
      `"nama": "Jembatan Contoh",`  
      `"highway": "secondary",`  
      `"is_jembatan": true,`  
      `"is_graph_bridge": true,`  
      `"panjang_m": 84.2`  
    `},`  
    `"ringkasan": {`  
      `"desa_terisolasi_penuh": 3,`  
      `"desa_terisolasi_sebagian": 2,`  
      `"penduduk_terisolasi": 12450,`  
      `"fasilitas_terputus": 4,`  
      `"fasilitas_kehilangan_pengguna": 2`  
    `},`  
    `"desa": [`  
      `{`  
        `"kode_desa": "3404xxxxxx",`  
        `"nama": "Desa A",`  
        `"penduduk_total": 5200,`  
        `"penduduk_terisolasi": 5040,`  
        `"porsi": 0.97,`  
        `"status": "penuh",`  
        `"kehilangan_akses_ke": ["rumah_sakit"],`  
        `"masih_terjangkau": ["puskesmas"]`  
      `}`  
    `],`  
    `"fasilitas_terputus": [`  
      `{"id": 77, "nama": "Puskesmas X", "jenis": "puskesmas"}`  
    `],`  
    `"fasilitas_kehilangan_pengguna": [`  
      `{"id": 12, "nama": "RSUD Y", "jenis": "rumah_sakit", "penduduk_hilang": 12450}`  
    `],`  
    `"akses_per_jenis": {`  
      `"rumah_sakit": {"penduduk_tanpa_akses": 12450, "tambahan_waktu_rata2_s": null},`  
      `"puskesmas": {"penduduk_tanpa_akses": 0, "tambahan_waktu_rata2_s": 0}`  
    `},`  
    `"geometri": {`  
      `"ruas_putus": {"type": "Feature", "geometry": {"type": "LineString", "coordinates": []}},`  
      `"ruas_sisi_terputus": {"type": "FeatureCollection", "features": []},`  
      `"desa_terdampak": {"type": "FeatureCollection", "features": []}`  
    `}`  
  `},`  
  `"meta": {`  
    `"versi_graf": "osm-2026-12-10",`  
    `"metode": "komponen terhubung setelah ruas dihapus; jarak Dijkstra berbobot waktu tempuh",`  
    `"durasi_ms": 412`  
  `}`  
`}`  
Untuk ruas yang bukan graph bridge, desa dan fasilitas\_terputus kosong, dan tambahan\_waktu\_rata2\_s berisi kenaikan waktu tempuh rata-rata berbobot penduduk.

### **GET /api/prioritas**

`{`  
  `"data": [`  
    `{`  
      `"peringkat": 1,`  
      `"ruas_id": 812345,`  
      `"nama": "Jembatan Contoh",`  
      `"skor": 0.83,`  
      `"komponen": {"pop": 0.91, "faskes": 0.75, "bahaya": 1.0, "detour": 0.0, "jembatan": 1.0},`  
      `"penduduk_terisolasi": 12450,`  
      `"fasilitas_terputus": 4,`  
      `"zona": ["KRB III"],`  
      `"centroid": [110.41, -7.58]`  
    `}`  
  `],`  
  `"meta": {`  
    `"bobot": {"pop": 0.35, "faskes": 0.20, "bahaya": 0.20, "detour": 0.15, "jembatan": 0.10},`  
    `"versi_graf": "osm-2026-12-10",`  
    `"status_gunung_dipakai": {"MER": {"status": "<persis MAGMA>", "waktu_pembaruan_magma": "..."}}`  
  `}`  
`}`  
komponen ditampilkan supaya juri bisa melihat kenapa satu ruas lebih tinggi dari yang lain.

### **Galat**

| Kode | Kapan | Body |
| :---- | :---- | :---- |
| 400 | Parameter salah, bobot negatif | {"error": "parameter\_tidak\_valid", "detail": "..."} |
| 404 | ruas\_id atau kode\_desa tidak ada | {"error": "tidak\_ditemukan"} |
| 503 | Graf belum termuat, atau cache MAGMA kosong dan tarikan gagal | {"error": "belum\_siap", "detail": "..."} |

## **Langkah analisis dan algoritma**

Analisis berjalan dalam enam langkah. Langkah 1–2 dan 5–6 dijalankan sekali di job analisis dan hasilnya disimpan ke ruas\_dampak. Langkah 3–4 juga dipakai langsung oleh POST /api/simulasi. Semua algoritma graf di sini **\[YAKIN\]**; ambang dan bobot **\[ASUMSI\]**.

### **Langkah 1: Membangun graf jalan dari OpenStreetMap**

> 1. Unduh ekstrak PBF Indonesia dari Geofabrik, lalu potong ke AOI yang diperlebar 10 km dengan osmium extract \-b \<bbox\> \-o aoi.osm.pbf. Perlebaran ini mencegah desa di tepi AOI tampak terisolasi hanya karena jalannya terpotong batas.  
> 2. Baca jaringan dengan pyrosm: osm.get\_network(network\_type="all", nodes=True), lalu saring highway ke kelas di tabel bawah. Jalan setapak (footway, path, steps) dan penyeberangan (route=ferry) tidak masuk versi pertama, tetapi disiapkan sebagai flag konfigurasi.  
> 3. Ubah ke graf dengan osm.to\_graph(nodes, edges, graph\_type="networkx"). Hasilnya MultiDiGraph yang kompatibel dengan OSMnx.  
> 4. Sederhanakan dengan osmnx.simplify\_graph(G): rantai node berderajat 2 digabung, sehingga satu sisi \= satu ruas antar persimpangan. Inilah unit yang diklik pengguna dan yang diberi skor.  
> 5. Jadikan tak berarah dengan osmnx.convert.to\_undirected(G). Arah satu jalur diabaikan karena dalam keadaan darurat kendaraan penolong boleh melawan arah, dan jalan satu arah jarang di jalur desa **\[ASUMSI\]**.  
> 6. Ciutkan ke nx.Graph sederhana. Sisi paralel antara u dan v disimpan sebagai daftar ruas\_ids, dengan bobot \= waktu tempuh terkecil. Daftar ini penting: sisi dengan dua ruas paralel tidak pernah memutus graf.  
> 7. Isi atribut per ruas: panjang\_m, kecepatan\_kmh, waktu\_tempuh\_s, is\_jembatan (ada way dengan bridge=yes), lalu tulis ke node\_jalan dan ruas\_jalan dengan GeoDataFrame.to\_postgis.

Versi pyrosm dan OSMnx berpengaruh pada nama fungsi. Pin versinya di requirements.txt dan uji langkah 2–5 lebih dulu **\[CEK\]**.

| Kelas highway (termasuk \*\_link) | Kecepatan default (km/jam) |
| :---- | :---- |
| motorway | 80 |
| trunk | 60 |
| primary | 50 |
| secondary | 40 |
| tertiary | 30 |
| unclassified | 25 |
| residential, living\_street | 20 |
| service | 15 |
| track | 10 |

Tag maxspeed yang valid mengalahkan nilai default. Angka ini **\[ASUMSI\]** untuk jalan pedesaan dan dipakai hanya untuk membandingkan, bukan untuk menjanjikan waktu tempuh nyata.  
Saat API menyala, graf dimuat dari PostGIS: satu SELECT ruas\_id, u, v, waktu\_tempuh\_s FROM ruas\_jalan, lalu dibangun ulang ke nx.Graph dengan aturan sisi paralel yang sama. Simpan juga peta ruas\_id → (u, v).

### **Langkah 2: Menempelkan penduduk dan fasilitas ke graf**

Penduduk desa dibagi ke titik permukiman secara proporsional bobot:  
pop\_i \= Pop\_desa · w\_i / Σ\_j∈desa w\_j  
w\_i adalah nilai sel WorldPop 100 m di dalam desa, atau 1 per bangunan OSM bila WorldPop tidak dipakai. Bila sebuah desa tidak punya titik sama sekali, titik\_pusat desa menerima seluruh penduduknya.  
Setiap titik populasi dan fasilitas di-snap ke node terdekat dengan query KNN:  
`UPDATE simpul.titik_populasi t`  
`SET node_id = n.node_id,`  
    `jarak_snap_m = ST_Distance(t.geom::geography, n.geom::geography)`  
`FROM LATERAL (`  
  `SELECT node_id, geom FROM simpul.node_jalan`  
  `ORDER BY geom <-> t.geom LIMIT 1`  
`) n;`  
Titik dengan jarak\_snap\_m \> 2.000 m ditandai tanpa\_akses\_jalan **\[ASUMSI\]**. Penduduknya dilaporkan terpisah dan tidak dihitung sebagai “baru terdampak” oleh simulasi.  
Pemetaan tag OSM ke jenis fasilitas **\[ASUMSI\]**, cocokkan dengan cara fasilitas ditag di AOI-mu **\[CEK\]**:

| Jenis | Aturan tag OSM |
| :---- | :---- |
| rumah\_sakit | amenity=hospital |
| puskesmas | amenity=clinic atau healthcare=centre dengan name mengandung “puskesmas” (tanpa beda huruf besar-kecil) |
| klinik | amenity=clinic lainnya, amenity=doctors |
| sekolah | amenity=school |
| titik\_kumpul | emergency=assembly\_point |
| shelter | amenity=shelter, emergency=shelter |
| kantor\_pemerintah | office=government, amenity=townhall |

### **Langkah 3: Keterjangkauan desa ke fasilitas (kondisi dasar)**

Untuk setiap jenis fasilitas T, jalankan satu Dijkstra multi-sumber dari semua node fasilitas jenis T, berbobot waktu\_tempuh\_s. Satu kali jalan memberi waktu ke fasilitas terdekat untuk setiap node, sekaligus ID fasilitas itu. networkx tidak mengembalikan label sumber tanpa menyimpan seluruh path, jadi pakai Dijkstra berlabel dengan heapq:  
`import heapq`

`def dijkstra_berlabel(G, sumber: dict[int, int], weight="w"):`  
    `"""sumber: {node_id: fasilitas_id}. Kembalikan (jarak, label) per node."""`  
    `jarak, label, heap = {}, {}, []`  
    `for node, fid in sumber.items():`  
        `heapq.heappush(heap, (0.0, node, fid))`  
    `while heap:`  
        `d, n, fid = heapq.heappop(heap)`  
        `if n in jarak:`  
            `continue`  
        `jarak[n], label[n] = d, fid`  
        `for m, attr in G[n].items():`  
            `if m not in jarak:`  
                `heapq.heappush(heap, (d + attr[weight], m, fid))`  
    `return jarak, label`  
Waktu tiap titik populasi \= jarak\[node\_id\] ditambah ruas akses jarak\_snap\_m yang dikonversi pada 15 km/jam **\[ASUMSI\]**. Per desa disimpan:

> * waktu rata-rata berbobot penduduk ke tiap jenis fasilitas;  
> * porsi penduduk dalam ambang waktu (puskesmas 30 menit, rumah sakit 60 menit **\[ASUMSI\]**);  
> * penduduk tanpa jalur sama sekali (node tidak ada di jarak).

Label fasilitas terdekat dipakai untuk menghitung “fasilitas yang kehilangan pengguna” di Langkah 4\.

### **Langkah 4: Simulasi satu ruas putus**

Graf tidak disalin. Simulasi bekerja pada tampilan tanpa sisi itu, nx.restricted\_view(G, \[\], \[(u, v)\]), sehingga aman dipakai bersamaan dan murah.

> 1. Ambil (u, v) dari ruas\_id. Jika sisi itu punya lebih dari satu ruas\_ids, topologi tidak berubah: hanya bobot sisi naik ke ruas paralel berikutnya. Lanjut ke butir 4\.  
> 2. Jika ruas termasuk himpunan graph bridge (dihitung sekali di Langkah 5), graf terbelah dua. Cari sisi yang lebih kecil dengan BFS bergantian dari u dan v, berhenti saat salah satu habis. Sisi itu disebut **sisi terputus**. Total sisi besar \= total komponen semula dikurangi total sisi terputus, sehingga sisi besar tidak perlu ditelusuri.  
> 3. Untuk setiap sisi S dan jenis T: jika S tidak memuat fasilitas T padahal komponen semula memuatnya, penduduk S kehilangan akses ke T. Aturan ini simetris, jadi tidak perlu menebak sisi mana yang “utama”.  
> 4. Jika ruas bukan graph bridge, jalankan ulang dijkstra\_berlabel pada tampilan untuk tiap jenis T, lalu bandingkan waktu tiap titik populasi dengan kondisi dasar.  
> 5. Rangkum ke bentuk respons POST /api/simulasi. Simpan hasil di LRU cache memori dengan kunci (ruas\_id, versi\_graf).

Keluaran yang diturunkan:

| Keluaran | Cara hitung |
| :---- | :---- |
| Desa terisolasi | Desa dengan titik populasi di sisi terputus. porsi \= penduduk desa di sisi terputus / penduduk desa. Status penuh bila porsi ≥ 0,9, sebagian bila 0 \< porsi \< 0,9 **\[ASUMSI\]** |
| kehilangan\_akses\_ke per desa | Jenis T yang tidak ada di sisi tempat titik desa itu berada |
| Fasilitas terputus | Fasilitas yang node-nya ada di sisi terputus |
| Fasilitas kehilangan pengguna | Fasilitas di sisi besar yang, pada kondisi dasar, menjadi fasilitas terdekat (label Langkah 3\) bagi titik di sisi terputus. penduduk\_hilang \= jumlah penduduk titik itu |
| Tambahan waktu (bukan bridge) | Rata-rata t' − t berbobot penduduk atas titik yang waktunya berubah, plus total orang-jam |

Perkiraan durasi untuk graf puluhan ribu node: ruas bridge di bawah 1 detik, ruas bukan bridge 1–3 detik untuk tiga jenis fasilitas **\[ASUMSI\]**, ukur di AOI-mu. Kalau terlalu lambat, batasi Dijkstra ulang ke node yang dulu melewati sisi (u, v) di pohon jalur terpendek.

### **Langkah 5: Pra-hitung dampak semua ruas lewat pohon bridge**

Simulasi per ruas untuk puluhan ribu ruas terlalu lambat. Untuk ruas graph bridge, dampaknya bisa dihitung untuk semuanya sekaligus dalam O(V \+ E):

> 1. B \= {e for e in nx.bridges(G) if len(G.edges\[e\]\["ruas\_ids"\]) \== 1}. Saring ini wajib karena sisi paralel sudah diciutkan di Langkah 1\.  
> 2. Hapus semua sisi di B (lewat restricted\_view). Komponen terhubung yang tersisa adalah komponen 2-edge-connected. Simpan ID-nya ke node\_jalan.komponen.  
> 3. Bangun hutan T: satu simpul per komponen, berbobot jumlah penduduk dan jumlah fasilitas per jenis; satu sisi per bridge.  
> 4. Untuk tiap pohon, jadikan akar komponen dengan node terbanyak. Telusuri DFS iteratif dan hitung jumlah subpohon (penduduk, fasilitas per jenis).  
> 5. Untuk setiap bridge (induk, anak): sisi terputus \= subpohon anak, sisi lain \= total pohon dikurangi subpohon. Terapkan aturan Langkah 4 butir 3 dan tulis ke ruas\_dampak.

Untuk ruas bukan bridge, populasi\_terisolasi \= 0\. Tambahan waktunya hanya dihitung untuk kandidat teratas: ambil 200 ruas dengan nx.edge\_betweenness\_centrality(G, k=300, weight="w", seed=42) tertinggi, lalu jalankan simulasi Langkah 4 pada masing-masing **\[ASUMSI\]**. Ruas lain diberi tambahan\_waktu\_s \= 0\. Bagian ini opsional jika waktu satu hari tidak cukup.

### **Langkah 6: Paparan bahaya dan skor prioritas**

Paparan bahaya ruas H adalah nilai tertinggi dari semua zona yang beririsan dengan ruas itu (ST\_Intersects):  
H \= max\_{z ∩ ruas ≠ ∅} b(z) · m(z)

| Zona | b(z) | m(z) |
| :---- | :---- | :---- |
| Radius rekomendasi MAGMA | 1,0 | Level gunung / 4 |
| KRB III | 1,0 | Level gunung / 4 |
| KRB II | 0,6 | Level gunung / 4 |
| KRB I | 0,3 | Level gunung / 4 |
| Gerakan tanah tinggi / menengah / rendah | 0,8 / 0,5 / 0,2 | 1 |

Level gunung diambil dari level\_angka, hasil parse status\_mentah yang hanya dipakai di sini. Bila parse gagal, pakai m \= 1 (konservatif) dan catat ke log. Seluruh tabel ini **\[ASUMSI\]**.  
Skor prioritas memakai normalisasi min–max atas semua ruas di AOI, dengan N(x) \= 0 bila semua nilai sama:  
S \= w\_p·N(ln(1+P)) \+ w\_f·N(F) \+ w\_h·H \+ w\_d·N(D) \+ w\_j·J

| Simbol | Arti | Bobot default |
| :---- | :---- | :---- |
| P | Penduduk terisolasi bila ruas putus | w\_p \= 0,35 |
| F | Jumlah bobot\_kritis fasilitas terputus | w\_f \= 0,20 |
| H | Paparan bahaya, 0–1 | w\_h \= 0,20 |
| D | Tambahan orang-jam (ruas bukan bridge) | w\_d \= 0,15 |
| J | 1 bila is\_jembatan, selain itu 0 | w\_j \= 0,10 |

Logaritma mencegah satu ruas di kota besar mendominasi seluruh daftar. Bobot berjumlah 1, dapat diganti lewat query /api/prioritas, dan hasil seri diurutkan menurut P. Skor ini alat bantu memilah yang dibuat SIMPUL, bukan metode resmi PVMBG atau BNPB; tulis itu di UI dan presentasi.

## **API dan sumber data eksternal**

Hanya MAGMA yang dipanggil saat aplikasi berjalan; semua sumber lain diunduh sekali di tahap ETL. Akibatnya, aturan laju dan aturan endpoint resmi cukup ditegakkan di satu klien.

### **MAGMA (runtime, lewat backend saja)**

Semua isi tabel ini **\[CEK\]**, karena dokumentasi resmi baru dibuka bersama kredensial. Kolom “Yang dicari di dokumentasi” adalah daftar periksamu saat membacanya.

| Kebutuhan | Yang dicari di dokumentasi | Frekuensi panggil | Aturan cache |
| :---- | :---- | :---- | :---- |
| Login | Path login, cara kirim key/secret (body atau header), bentuk token, masa berlaku, apakah ada refresh token | Maks. 1 kali per jam (aturanmu) **\[YAKIN\]**; hanya saat token tidak ada, berumur ≥ 55 menit, atau ditolak 401 dan login terakhir ≥ 1 jam lalu | Token di token\_magma, tidak pernah dikirim ke klien |
| Daftar status gunung api | Path daftar semua gunung; field kode, nama, status/level, waktu pembaruan, koordinat, rekomendasi | Tiap 5 menit **\[ASUMSI\]** | Segar 5 menit; boleh tampil sebagai basi sampai 24 jam bila tarikan gagal |
| Detail satu gunung (bila daftar tidak memuat rekomendasi atau koordinat) | Path detail per kode gunung | Hanya untuk gunung di AOI, tiap 15 menit **\[ASUMSI\]** | Segar 15 menit, basi maks. 24 jam |
| Zona/radius bahaya (bila tersedia di API) | Apakah ada endpoint KRB atau radius rekomendasi dalam format geometri | Saat status gunung berubah | Ditulis ke zona\_bahaya dengan diambil\_pada |
| Batas laju | Rate limit resmi, kode galat saat terlampaui, header Retry-After | – | Patuhi angka resmi bila lebih ketat dari 3 detik |
| Aturan tampilan | Ketentuan atribusi, warna/label status, larangan penggunaan | – | Ikuti persis |

Aturan tarik yang dipakai klien MAGMA:

> 1. Tidak ada dua panggilan keluar ke MAGMA berjarak kurang dari 3 detik, termasuk login dan retry **\[YAKIN\]**.  
> 2. Retry hanya untuk galat jaringan dan 5xx: maksimal 2 kali, jeda 3 s lalu 9 s. 429 dihormati sesuai Retry-After bila ada, dan tidak di-retry dalam siklus yang sama.  
> 3. Respons yang berhasil disimpan mentah ke cache\_api.body, lalu diurai ke gunung\_api\_status. Baris baru hanya ditambah bila waktu\_pembaruan\_magma berubah.  
> 4. Kalau tarikan gagal, cache lama tetap dilayani dengan basi: true dan waktu pembaruan MAGMA aslinya. Setelah 24 jam tanpa tarikan sukses, status tidak ditampilkan; UI menampilkan “data MAGMA tidak tersedia” dan tautan ke situs MAGMA.  
> 5. Hanya backend yang menyimpan secret, dan hanya path yang ada di allowlist yang bisa dipanggil (lihat bagian batasan).

Kerangka klien, dengan path yang sengaja dikosongkan sampai dokumentasi dibuka:  
`# magma_client.py`  
`import asyncio, time, httpx`

`MAGMA_BASE = settings.magma_base_url          # dari env, [CEK]`  
`MAGMA_ENDPOINTS = {                           # allowlist, isi dari dokumentasi resmi [CEK]`  
    `"login": ("POST", "<isi dari dokumentasi>"),`  
    `"gunung_api_list": ("GET", "<isi dari dokumentasi>"),`  
    `"gunung_api_detail": ("GET", "<isi dari dokumentasi>/{kode}"),`  
`}`  
`MIN_INTERVAL_S = max(3.0, settings.magma_min_interval_s)`

`_lock = asyncio.Lock()`  
`_last_call = 0.0`

`async def _call(nama: str, **params):`  
    `global _last_call`  
    `if nama not in MAGMA_ENDPOINTS:`  
        `raise ValueError(f"endpoint {nama} tidak ada di allowlist")`  
    `method, path = MAGMA_ENDPOINTS[nama]`  
    `async with _lock:`  
        `tunggu = MIN_INTERVAL_S - (time.monotonic() - _last_call)`  
        `if tunggu > 0:`  
            `await asyncio.sleep(tunggu)`  
        `_last_call = time.monotonic()`  
        `async with httpx.AsyncClient(base_url=MAGMA_BASE, timeout=15) as c:`  
            `return await c.request(method, path.format(**params), headers=await _auth_headers(nama))`  
Kalau API dijalankan dengan lebih dari satu worker, kunci proses tidak cukup. Bungkus login dan tarikan terjadwal dengan pg\_try\_advisory\_lock di PostGIS supaya hanya satu worker yang memanggil MAGMA. Untuk hackathon, satu worker uvicorn lebih sederhana **\[ASUMSI\]**.

### **Sumber data ETL (unduh sekali)**

| Sumber | Dipakai untuk | Cara ambil | Frekuensi | Lisensi dan status |
| :---- | :---- | :---- | :---- | :---- |
| OpenStreetMap via Geofabrik | Jalan, jembatan, fasilitas, bangunan | Unduh PBF Indonesia (atau sub-wilayah) dari download.geofabrik.de, potong dengan osmium | Sekali; ulang bila perlu data terbaru | ODbL, wajib atribusi “© OpenStreetMap contributors” **\[YAKIN\]**; nama file sub-wilayah **\[CEK\]** |
| Batas desa | Poligon dan kode desa | Unduhan batas administrasi resmi (BIG) atau Common Operational Dataset di HDX | Sekali | Ketersediaan tingkat desa dan lisensinya **\[CEK\]** |
| Jumlah penduduk per desa | desa.penduduk | Publikasi BPS (Kecamatan Dalam Angka) atau data agregat Dukcapil | Sekali | Tahun dan format **\[CEK\]**; bila tak ada, jumlahkan WorldPop per desa |
| WorldPop 100 m | Bobot sebaran penduduk dalam desa | Unduh raster Indonesia, potong ke AOI dengan rasterio | Sekali | CC BY 4.0 **\[CEK\]**, pilih tahun terbaru yang tersedia |
| Basemap Protomaps (turunan OSM) | Peta dasar MapLibre | pmtiles extract ke bbox AOI, disajikan statis | Sekali | ODbL untuk data, BSD untuk perangkat lunak **\[CEK\]** |
| Zona KRB gunung api | zona\_bahaya jenis krb\_gunungapi | Dari MAGMA/PVMBG bila tersedia sebagai data geospasial | Sekali per gunung | **\[CEK\]**; jika hanya ada gambar/PDF, pakai radius rekomendasi saja |
| Zona kerentanan gerakan tanah | zona\_bahaya jenis gerakan\_tanah | Dari MAGMA/PVMBG bila tersedia sebagai data | Bulanan | **\[CEK\]**; fitur opsional |

Tidak ada tile server pihak ketiga yang dipanggil saat runtime. Ini menghindari kebijakan pemakaian tile OSM dan membuat demo tetap jalan di jaringan venue yang lambat.  
Semua sumber, versi, dan waktu unduh dicatat di tabel meta\_dataset (nama, url\_sumber, lisensi, versi, diunduh\_pada), lalu ditampilkan oleh /api/meta dan panel atribusi di peta.

## **Batasan wajib dan penegakannya**

Kelima batasan ini aturanmu, jadi statusnya **\[YAKIN\]**. Setiap batasan ditegakkan oleh kode, bukan hanya kebiasaan, dan punya satu uji otomatis yang bisa ditunjukkan ke juri.

| Batasan | Penegakan di kode | Uji otomatis |
| :---- | :---- | :---- |
| Secret key hanya di server | MAGMA\_KEY dan MAGMA\_SECRET dibaca dari env/Docker secret oleh settings.py (pydantic-settings). .env masuk .gitignore; repo hanya memuat .env.example. Frontend tidak punya URL MAGMA. Header CSP connect-src 'self' | grep \-r nilai secret di bundel frontend harus kosong; uji bahwa tidak ada respons API yang memuat field token |
| Tidak polling di bawah 3 detik | MIN\_INTERVAL\_S \= max(3.0, config) dan kunci global di magma\_client.\_call; scheduler 300 s; validator konfigurasi menolak interval \< 3 | Uji unit: 5 panggilan beruntun dengan klien tiruan, selisih waktu tiap panggilan ≥ 3,0 s |
| Tidak memanggil endpoint di luar dokumentasi resmi | Allowlist MAGMA\_ENDPOINTS diisi hanya dari dokumentasi resmi, dengan komentar nomor halaman/bagian dokumen. \_call menolak nama di luar allowlist. Tidak ada scraping halaman web MAGMA | Uji unit: \_call("sembarang") harus ValueError; uji bahwa semua path di allowlist ada di daftar yang kamu salin dari dokumentasi |
| Status gunung api identik dengan MAGMA, dengan waktu pembaruan dan penafian | status\_mentah, nama, dan rekomendasi disimpan dan dikirim tanpa diubah. level\_angka hanya dipakai di skor dan tidak pernah dikirim ke UI. Respons /api/gunung-api selalu membawa waktu\_pembaruan\_magma dan penafian. UI menampilkan status, waktu pembaruan MAGMA, dan penafian dalam satu komponen yang sama | Uji snapshot: untuk payload contoh, data\[i\].status \== payload\_mentah\[...\] persis (string sama, termasuk huruf besar dan spasi); uji bahwa penafian tidak pernah kosong |
| Semua komponen runtime open-source | Hanya komponen di tabel lisensi di bawah. Tidak ada Google Maps, Mapbox GL berlisensi, atau layanan SaaS di jalur runtime | Daftar lisensi dibangkitkan dengan pip-licenses dan npm ls/license-checker, dilampirkan ke repo |

Teks penafian yang disarankan **\[ASUMSI\]**, sesuaikan dengan ketentuan panitia **\[CEK\]**:  
SIMPUL bukan kanal peringatan resmi. Status gunung api ditampilkan apa adanya dari MAGMA Indonesia (PVMBG, Badan Geologi) beserta waktu pembaruannya. Untuk peringatan dan rekomendasi resmi, rujuk MAGMA Indonesia, PVMBG, BPBD, dan BNPB.  
Untuk warna status di peta, gunakan konvensi warna MAGMA bila dokumentasi menyebutkannya **\[CEK\]**. Bila tidak, tampilkan status sebagai teks tanpa warna turunan buatan sendiri, supaya tidak ada tafsiran yang berbeda dari MAGMA.

### **Lisensi komponen runtime**

| Komponen | Peran | Lisensi |
| :---- | :---- | :---- |
| PostgreSQL | Basis data | PostgreSQL License |
| PostGIS | Ekstensi spasial | GPL-2.0 |
| Python, FastAPI, Uvicorn | API | PSF, MIT, BSD-3 |
| networkx | Graf | BSD-3 |
| psycopg 3 | Driver DB | LGPL-3.0 |
| httpx | Klien HTTP | BSD-3 |
| APScheduler | Penjadwal tarikan MAGMA | MIT |
| MapLibre GL JS | Peta | BSD-3 |
| pmtiles (JS) | Membaca basemap statis | BSD-3 |
| nginx | Menyajikan frontend dan basemap | BSD-2 |
| Docker Engine (Moby) | Kontainer | Apache-2.0 |

Lisensi di tabel ini sesuai pengetahuanku per pertengahan 2026; konfirmasi dengan pip-licenses sebelum submit **\[CEK\]**. Pakai Docker Engine, bukan Docker Desktop, bila panitia memeriksa lisensi lingkungan jalan. Pustaka ETL (pyrosm, OSMnx, GeoPandas, rasterio, osmium-tool) juga open-source, tetapi tidak ikut berjalan di runtime.

## **Stack, struktur repo, dan Docker**

SIMPUL berjalan sebagai tiga kontainer (db, api, web) ditambah satu kontainer etl yang hanya dijalankan manual. Tidak ada Redis atau tile server terpisah: cache disimpan di PostGIS dan tile vektor dibuat FastAPI dengan ST\_AsMVT.

### **Struktur repo**

`simpul/`  
`├─ docker-compose.yml`  
`├─ .env.example            # MAGMA_BASE_URL, MAGMA_KEY, MAGMA_SECRET, ADMIN_TOKEN, DATABASE_URL`  
`├─ db/`  
`│  └─ init/001_schema.sql   # skema simpul + index`  
`├─ etl/`  
`│  ├─ Dockerfile`  
`│  ├─ 01_osm_graf.py        # Langkah 1`  
`│  ├─ 02_desa_populasi.py   # Langkah 2: desa, WorldPop, snap`  
`│  ├─ 03_fasilitas.py       # Langkah 2: fasilitas, snap`  
`│  └─ 04_dampak_skor.py     # Langkah 5 dan 6`  
`├─ api/`  
`│  ├─ Dockerfile`  
`│  └─ app/`  
`│     ├─ main.py            # FastAPI, lifespan: muat graf + mulai scheduler`  
`│     ├─ settings.py        # pydantic-settings`  
`│     ├─ magma_client.py    # satu-satunya modul yang menyentuh MAGMA`  
`│     ├─ scheduler.py       # APScheduler: tarikan MAGMA, advisory lock`  
`│     ├─ graf.py            # muat graf, dijkstra_berlabel, simulasi, pohon bridge`  
`│     ├─ skor.py            # paparan bahaya, normalisasi, skor`  
`│     ├─ routers/           # gunung_api, layers, tiles, desa, ruas, simulasi, prioritas, admin`  
`│     └─ tests/`  
`└─ web/`  
   `├─ index.html, main.js   # MapLibre + pmtiles`  
   `├─ basemap/aoi.pmtiles`  
   `└─ nginx.conf            # proxy /api dan /tiles ke service api`

### **docker-compose.yml**

`services:`  
  `db:`  
    `image: postgis/postgis:16-3.4`  
    `environment:`  
      `POSTGRES_DB: simpul`  
      `POSTGRES_USER: simpul`  
      `POSTGRES_PASSWORD: ${DB_PASSWORD}`  
    `volumes:`  
      `- pgdata:/var/lib/postgresql/data`  
      `- ./db/init:/docker-entrypoint-initdb.d:ro`  
    `healthcheck:`  
      `test: ["CMD-SHELL", "pg_isready -U simpul"]`  
      `interval: 5s`

  `api:`  
    `build: ./api`  
    `env_file: .env`  
    `depends_on:`  
      `db: { condition: service_healthy }`  
    `command: uvicorn app.main:app --host 0.0.0.0 --port 8000 --workers 1`

  `web:`  
    `image: nginx:1.27-alpine`  
    `volumes:`  
      `- ./web:/usr/share/nginx/html:ro`  
      `- ./web/nginx.conf:/etc/nginx/conf.d/default.conf:ro`  
    `ports: ["8080:80"]`  
    `depends_on: [api]`

  `etl:`  
    `build: ./etl`  
    `env_file: .env`  
    `volumes: ["./data:/data"]`  
    `depends_on:`  
      `db: { condition: service_healthy }`  
    `profiles: ["etl"]`

`volumes:`  
  `pgdata:`  
Tag image di atas contoh; pilih versi stabil terbaru saat membangun **\[CEK\]**. Service api tidak membuka port ke luar; hanya web yang terbuka, dan nginx meneruskan /api dan /tiles ke api:8000. Secret MAGMA hanya ada di env service api.  
Urutan menjalankan:

> 1. docker compose up \-d db  
> 2. docker compose run \--rm etl python 01\_osm\_graf.py lalu skrip 02–04  
> 3. docker compose up \-d api web

### **Dependensi Python**

| Tempat | Paket |
| :---- | :---- |
| api | fastapi, uvicorn\[standard\], pydantic-settings, psycopg\[binary,pool\], httpx, networkx, apscheduler, orjson |
| etl | pyrosm, osmnx, geopandas, shapely, rasterio, sqlalchemy, geoalchemy2, networkx, psycopg\[binary\], plus osmium-tool dari apt |

### **Tile vektor dari PostGIS**

`WITH b AS (SELECT ST_TileEnvelope(:z, :x, :y) AS env)`  
`SELECT ST_AsMVT(t, 'ruas', 4096, 'geom') FROM (`  
  `SELECT r.ruas_id, r.highway, r.is_jembatan, d.skor,`  
         `ST_AsMVTGeom(ST_Transform(r.geom, 3857), b.env) AS geom`  
  `FROM simpul.ruas_jalan r`  
  `LEFT JOIN simpul.ruas_dampak d USING (ruas_id), b`  
  `WHERE r.geom && ST_Transform(b.env, 4326)`  
    `AND (:z >= 12 OR r.highway IN ('primary','secondary','tertiary','trunk'))`  
`) t;`  
Di MapLibre, lapisan ruas diberi warna dari atribut skor, sehingga peta prioritas dan peta jalan memakai tile yang sama. Pakai Cache-Control: max-age=3600 untuk tile, karena isinya hanya berubah setelah ETL.

## **Rencana kerja sehari dan daftar cek**

Urutannya disusun supaya fitur 2–4 bisa jalan dengan data OSM sebelum kredensial MAGMA dipakai. Dengan begitu, keterlambatan dokumentasi MAGMA tidak menahan seluruh pekerjaan.

| Jam | Pekerjaan | Hasil yang bisa dicek |
| :---- | :---- | :---- |
| 0–1 | Skema DB, docker-compose, settings.py, .env.example | docker compose up db jalan, skema terbentuk |
| 1–3 | ETL Langkah 1: graf OSM AOI ke node\_jalan dan ruas\_jalan | Jumlah node/ruas tercatat, ruas tampil di QGIS |
| 3–4 | ETL Langkah 2: desa, penduduk, WorldPop, fasilitas, snap | Total titik\_populasi.populasi \= total desa.penduduk (selisih \< 1%) |
| 4–5 | graf.py: muat graf, dijkstra\_berlabel, pohon bridge, 04\_dampak\_skor.py tanpa bahaya | ruas\_dampak terisi, 10 teratas masuk akal secara visual |
| 5–6 | Endpoint /tiles, /api/ruas/terdekat, /api/simulasi, /api/prioritas | Simulasi satu jembatan via curl \< 3 detik |
| 6–8 | Frontend MapLibre: basemap, lapisan, klik ruas → simulasi, panel prioritas | Demo alur klik → sorotan desa terisolasi |
| 8–9 | magma\_client.py \+ scheduler, isi allowlist dari dokumentasi | /api/gunung-api mengembalikan status persis MAGMA |
| 9–10 | Zona bahaya (radius rekomendasi, KRB bila ada), hitung ulang skor dengan H | Peringkat berubah sesuai zona |
| 10–11 | Uji otomatis lima batasan, daftar lisensi, panel penafian dan atribusi | Semua uji hijau |
| 11–12 | Cadangan waktu, README, rekaman demo |  |

### **Daftar cek saat dokumentasi MAGMA dibuka**

> * Base URL dan versi API  
> * Path login, cara mengirim key dan secret, bentuk dan masa berlaku token  
> * Apakah ada refresh token, dan apakah aturan “1 login per jam” sejalan dengan masa berlaku token  
> * Path daftar status gunung api dan path detail per gunung  
> * Nama field: kode gunung, nama, status/level, waktu pembaruan (beserta zona waktunya), koordinat, rekomendasi  
> * Apakah ada data radius rekomendasi atau KRB sebagai geometri  
> * Rate limit resmi, kode galat 401/429, header Retry-After  
> * Ketentuan atribusi, teks penafian wajib, dan aturan warna/label status  
> * Apakah ada endpoint lain yang relevan (gerakan tanah, gempa) dan izin memakainya  
> * Isi MAGMA\_ENDPOINTS hanya dengan path yang tertulis di dokumentasi, beri komentar rujukan bagian dokumen

### **Daftar cek data**

> * Nama file sub-wilayah Geofabrik untuk AOI  
> * Sumber batas desa tingkat desa dan lisensinya  
> * Sumber dan tahun jumlah penduduk per desa  
> * Tahun dan lisensi raster WorldPop  
> * Cara fasilitas kesehatan ditag di OSM untuk AOI (khususnya puskesmas)  
> * Ketersediaan peta KRB untuk gunung di AOI dalam format data

[image1]: <data:image/png;base64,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>