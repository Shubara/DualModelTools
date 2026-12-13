# Dual Armor Model Tools

Tools untuk membuat satu set armor MHGU dengan dua tampilan model:

- **Armor A / Normal**: model yang ditampilkan saat kondisi tidak aktif.
- **Armor B / Active**: model yang ditampilkan saat kondisi aktif.
- **Forge NRO**: plugin yang menentukan model mana yang disembunyikan atau ditampilkan.

Workflow memiliki dua tahap terpisah: merge ARC dari ZIP A/B ke ZIP armor antara,
lalu memilih dua model dari ZIP hasil merge untuk membuat NRO dan ZIP final:

```text
helm.arc
body.arc
arm.arc
wst.arc
leg.arc
```

Output Stage 1 adalah ZIP armor merge. Output Stage 2 adalah ZIP final siap dipasang
yang berisi lima ARC dan plugin `.nro`.

---

## Isi Folder

| File | Fungsi |
|---|---|
| `dual_model_gui.py` | GUI utama untuk memilih ZIP, memindahkan slot, mengatur plugin, dan mengekspor hasil |
| `StartDualModelGUI.bat` | Menjalankan GUI melalui `pythonw.exe` |
| `dual_nro_builder.py` | Membuat plugin ARM32 `.nro` dari konfigurasi JSON |
| `dual_nro_template.py` | Template C++-style C plugin berbasis Unicorn Valor |
| `arc_slot_tool.py` | CLI untuk memeriksa atau menyalin satu ARC |
| `template/` | ARC referensi Kabuto; `body.arc` dipakai sebagai rig kanonis |
| `personalization.json` | Pengaturan lokal, termasuk path ARM GCC |
| `example_config.json` | Contoh konfigurasi plugin |

Folder build hasil test:

```text
build/
  example.nro
  body-test.arc
  test-a.zip
```

Folder tersebut dapat dihapus atau diganti jika tidak diperlukan.

---

## Lingkungan yang Dibutuhkan

### Minimal untuk GUI dan ARC CLI

- Windows 10 atau Windows 11
- Python 3.10 atau lebih baru
- Modul bawaan Python
- Tkinter

GUI tidak membutuhkan PySide6 atau Qt.

Pastikan Python dapat dijalankan dari PowerShell:

```powershell
python --version
python -c "import tkinter; print(tkinter.TkVersion)"
```

Contoh hasil yang diharapkan:

```text
Python 3.13.x
8.6
```

Jika `python` tidak dikenal tetapi Python terpasang:

```powershell
py --version
```

Gunakan `py` sebagai pengganti `python` pada semua contoh.

### Untuk Build `.nro`

Install devkitPro melalui panduan resmi [Getting Started](https://devkitpro.org/wiki/Getting_Started),
lalu pastikan toolchain **devkitARM** terpasang. Tool yang dibutuhkan:

```text
%DEVKITPRO%\devkitARM\bin\arm-none-eabi-gcc.exe
```

Saat GUI pertama kali dijalankan, tool mencari ARM GCC dari pengaturan yang tersimpan,
variabel lingkungan `DEVKITARM`/`DEVKITPRO`, `PATH`, serta lokasi instalasi standar.
Jika ditemukan, path disimpan di `personalization.json`. Jika tidak, GUI tetap dapat
dipakai untuk merge ARC, tetapi build NRO memerlukan devkitARM. Gunakan tombol
**Browse** untuk memilih `arm-none-eabi-gcc.exe` setelah instalasi.

File `personalization.json` berada di folder tool dan dapat diedit manual. Contoh:

```json
{
  "arm_gcc": "C:\\devkitPro\\devkitARM\\bin\\arm-none-eabi-gcc.exe",
  "devkitpro_check_shown": false
}
```

Pastikan compiler dapat dijalankan:

```powershell
$gcc = (Get-Content .\personalization.json -Raw | ConvertFrom-Json).arm_gcc
& $gcc --version
```

Compiler alternatif dapat dipilih melalui **Browse** di GUI atau CLI melalui `--cc`.

### Untuk Pengujian di Game

- MHGU Recomp yang kompatibel dengan Forge
- Forge 2.0.0 atau versi yang cocok dengan layout plugin
- Emulated atau actual save yang terisolasi
- Mod loader yang mendukung:
  - `.arc`
  - `.nro`
  - Struktur `romfs/nativeNX`

Alamat dan layout yang ada pada template Unicorn hanya terverifikasi pada:

```text
Windows MHGU Recomp 0.21.0
Forge 2.0.0
```

Versi lain perlu memverifikasi ulang layout model, player, HUD, bounds, dan draw hook.

---

## Menjalankan GUI

Masuk ke folder tools:

```powershell
cd D:\Project\mod\Apperances\DualModelTools
```

Pilihan pertama:

```powershell
.\StartDualModelGUI.bat
```

Pilihan kedua:

```powershell
python dual_model_gui.py
```

GUI membutuhkan dua ZIP armor. Satu ZIP mewakili bentuk normal dan satu ZIP mewakili bentuk aktif.

---

## Format ZIP Armor

Setiap ZIP harus berisi kelima ARC pada struktur atau nama slot yang dikenali:

```text
romfs/nativeNX/arc/player/com/m/002/
  helm.arc
  body.arc
  arm.arc
  wst.arc
  leg.arc
```

Armor ZIP dapat berasal dari Appearance Studio, MTtools, atau ARC/ZIP hasil karya lain, selama kelima ARC valid dan memiliki data `rModel`.

GUI mencari kelima file dengan nama dasarnya:

```text
helm.arc
body.arc
arm.arc
wst.arc
leg.arc
```

Struktur folder luar dapat memiliki nama folder MOD tambahan. Jika path mengikuti pola
`romfs/nativeNX/arc/player/com/<gender>/<kode>/`, GUI juga membaca gender dan kode
armor dari sana. Satu ZIP harus berisi satu set lengkap saja; ARC slot yang hilang,
duplikat, atau lebih dari satu set lengkap akan ditolak.

Jika kode/gender Armor A berbeda dari Armor B, GUI menampilkan peringatan. Ekspor
menggunakan gender dan kode Armor B sebagai tujuan. Jika informasi tidak bisa
disimpulkan dari ZIP, isi gender dan kode tujuan secara manual.

---

## Workflow GUI

Alurnya sengaja dibagi menjadi dua tahap agar NRO menggunakan data dari hasil merge,
bukan langsung dari dua ZIP sumber:

```text
Armor A ZIP + Armor B ZIP
    -> Stage 1: merge slot ARC
    -> merged armor ZIP
    -> Stage 2: pilih model normal dan model Valor dari merged ZIP
    -> build NRO + final installable ZIP
```

### Stage 1 — Merge Armor

1. Pada tab **1. Merge Armor ZIPs**, pilih ZIP A dan ZIP B.
2. Periksa tabel lima slot, ukuran ARC, path model, dan spesifikasi model.
3. Tarik kotak Armor A di kiri ke kotak tujuan Armor B di kanan untuk mengganti
   seluruh ARC tujuan. Tarik dua kotak Armor B di kanan untuk menukar isi ARC
   keduanya. Double-click kotak Armor A untuk membatalkan pemetaan A dan memakai
   ARC Armor B pada slot tersebut. Untuk ARC berisi model, centang **Kabuto rig**
   pada kotaknya jika ingin memakai rig body Kabuto. ARC rig referensi dapat dipilih
   melalui field **Kabuto body rig ARC**; default-nya `template\body.arc`.
4. Pilih nama/lokasi **Merged armor ZIP**, lalu klik **Export merged armor ZIP**.

Pemetaan `A body -> B body` berarti seluruh `body.arc` A menggantikan `body.arc`
pada ZIP merge. Ini menyalin ARC lengkap, bukan menggabungkan entry atau
mencocokkan tulang. Slot Armor A yang tidak terhubung ke slot Armor B akan tetap
memakai ARC B.

Drag `B helm -> B body` menukar seluruh isi `helm.arc` dan `body.arc` Armor B;
kedua slot tetap terisi dan tidak ada ARC yang diduplikasi. Jika tujuan sudah
ditetapkan oleh pemetaan Armor A, drop B-ke-B ditolak sampai pemetaan A itu
dibatalkan. Swap B-ke-B berikutnya menukar isi terkini kedua slot. Garis pada GUI
menunjukkan asal dan tujuan ARC.

Pemetaan otomatis hanya memasangkan slot yang sama (misalnya A body ke B body)
dan hanya jika slot B tersebut kosong. Pemetaan lintas slot juga dapat dibuat
dengan drag.

Saat ARC dipindahkan ke slot lain, merger mengganti internal model path dan
referensi texture di resource MRL (termasuk MRL terkompresi) agar cocok dengan
slot tujuan. Path yang berbeda panjang hanya dapat ditulis jika field MRL
memiliki padding yang cukup. Operasi ini mengganti seluruh ARC, termasuk mesh
dan rig.

Opsi **Align moved Armor A skeleton to Armor B** (aktif secara default) menyelaraskan
skeleton setiap ARC Armor A yang dipindahkan ke set Armor B. Game menganimasikan
skeleton standar, sedangkan model yang di-rig dengan bind pose berbeda (misalnya tulang
dada lebih rendah) akan terdorong sebesar selisihnya, sehingga torso tampak bergeser
ke atas dari pinggul. Alurnya:

- **Reference skeleton** memilih sumber posisi tulang. **Kabuto rig** (default) memakai
  `template/body.arc` sebagai skeleton asli game, dan berlaku untuk jumlah tulang berapa
  pun selama id 0-19 ada (tidak harus tepat 19 tulang seperti opsi Kabuto rig lama).
  **Armor B** memakai model-model Armor B sebagai acuan.
- Dengan Armor B sebagai acuan, posisi absolut 19 tulang standar (id 0-12 dan 14-19) dibaca dari model-model Armor B
  (urutan prioritas `body`, `arm`, `wst`, `leg`, `helm`; jika ada beda, posisi yang
  paling banyak disepakati dipakai).
- Pada model Armor A, tulang yang sama dipindahkan ke posisi referensi: matriks lokal,
  record info tulang, dan translasi inverse-bind (relatif terhadap pusat bounding box
  model) diperbarui. Skala inverse-bind milik model tetap dipertahankan.
- Tulang di luar skeleton standar (id 20 ke atas, misalnya jubah atau syal) tidak
  disentuh posisi absolutnya; hanya tulang yang induknya bergeser dipasang ulang ke
  induk barunya, sehingga simulasi cloth CCL tidak rusak.
- Vertex, skin weight, bone-map record, LUT, dan ukuran file tidak berubah. Model yang
  sudah cocok tidak diubah sama sekali. Model dengan rotasi pada matriks lokal atau
  tanpa satu pun tulang standar ditolak dengan pesan error.

Fungsi ini juga tersedia sebagai `align_arc_rig` di `arc_slot_tool.py`.

Satu set armor hanya memakai satu skeleton: model di semua slot (normal, valor,
`arm`, `wst`, `leg`) mengikuti kerangka yang sama. Karena itu **Retarget set skeleton**
bekerja pada seluruh set hasil gabungan:

- **Reference skeleton: Armor A** (default) memakai rig model Armor A sebagai skeleton
  induk. Rig yang dibuat bersama mesh diutamakan, sedangkan `arm/wst/leg` Armor A hanya
  melengkapi tulang yang tidak ada di model bermesh.
- **Whole set (Armor B parts too)** (default aktif) ikut meretarget slot yang berasal dari
  Armor B, termasuk `arm`, `wst`, `leg`, ke skeleton induk. Posisi diam model tidak berubah
  karena hanya data tulang dan matriks inverse-bind yang disesuaikan.
- Model dengan skeleton induk yang sama persis tidak diubah. Model yang dirancang untuk
  skeleton lain tetap menempel dengan benar, tetapi menekuk mengikuti skeleton induk.
- Pilih induk dari model yang paling penting dipertahankan tampilannya. Opsi **Kabuto rig**
  dan **Armor B** tetap tersedia sebagai induk lain; matikan Whole set agar hanya slot dari
  Armor A yang diselaraskan.

Pilihan **Kabuto rebase** pada Reference skeleton adalah versi Kabuto rig lama yang bekerja
untuk jumlah tulang berapa pun:

- Info tulang, matriks lokal, dan matriks inverse-bind untuk semua id tulang yang sama
  dengan template Kabuto disalin byte demi byte, seperti Kabuto rig lama.
- Matriks inverse-bind Kabuto membawa skala dan titik pusat kuantisasi milik template,
  sehingga mesh model lain akan mengecil dan bergeser jika disalin mentah-mentah. Karena itu
  posisi semua vertex dikodekan ulang ke skala dan pusat Kabuto. Posisi dunia vertex tidak
  berubah (selisih di bawah 0,01 unit), dan pusat serta radius bounding di header dan
  record bone-map ikut disesuaikan.
- Tulang di luar template (id 20 ke atas, misalnya jubah) tetap di posisi absolutnya,
  dipasang ulang ke induknya, dan matriks inverse-nya memakai skala Kabuto.
- Model ditolak dengan pesan error jika induk tulang berbeda dari template atau mesh tidak
  muat di rentang posisi template. Opsi Strength, Chest offset, dan Upper body Z tidak
  dipakai pada mode ini.

Opsi **Kabuto rig** mengganti data tulang, matriks, lookup table, dan bone-map
records model terpilih dengan data `body.arc` Kabuto. Vertex/mesh tidak
ditransformasikan. Agar aman, ekspor hanya menerima model dengan jumlah dan urutan
tulang, lookup table, serta jumlah bone-map record yang cocok dengan referensi;
model yang tidak cocok menghasilkan error, bukan diubah sebagian. Normalisasi ini
belum membuktikan hasil visual di game dan perlu diuji pada armor tujuan.

Saat ekspor, merger memastikan `helm.arc` hasil memiliki resource XFS dengan
`mDispFlag0=0xFC00` dan `mDispFlag1=0x81FF` untuk seluruh 32 gaya rambut, agar
model rambut hunter disembunyikan saat helm dipakai. Jika ARC pengganti slot helm
tidak memiliki XFS, merger mengambilnya dari helm Armor B; jika helm B juga tidak
memiliki XFS, merger memakai XFS dari helm Armor A. Flag kemudian dinormalkan.

Contoh jika bentuk normal A berada di `helm`, B `body` kosong, dan bentuk Valor B
berada di `helm`:

```text
A helm -> B body
A body -> (keep Armor B)
A arm  -> (keep Armor B)
A wst  -> (keep Armor B)
A leg  -> (keep Armor B)
```

Setelah ekspor Stage 1, ZIP merge otomatis dimasukkan ke tab Stage 2 dan dimuat.
ZIP antara menyimpan manifest kecil untuk mengingat slot Normal dan Valor-active
yang terdeteksi; pilihan tetap dapat diubah manual pada Stage 2.

### Stage 2 — Build NRO dari ZIP Merge

1. Buka tab **2. Build NRO from Merged Armor**. Pilih ZIP merge hasil Stage 1 jika
   belum terisi, lalu klik **Load merged ZIP**.
2. Pilih **Normal model** dari slot di ZIP merge. Plugin menampilkan model ini saat
   Valor tidak aktif.
3. Pilih **Valor-active model** dari slot di ZIP merge. Plugin menampilkan model
   ini saat Valor aktif.
4. Pilih **Hidden model method**. `alpha` memakai metode transparansi yang lama.
   `zero_geometry` (eksperimental) mencoba menolkan jumlah vertex dan index
   sementara, dengan alpha sebagai fallback agar model tetap tersembunyi.
5. Periksa internal path, bones, vertices, indices, dan vertex bytes yang otomatis
   dibaca dari ARC hasil merge.
6. Isi konfigurasi plugin, pilih output final ZIP, kemudian klik
   **Build NRO + final ZIP**.

Untuk contoh di atas, pilih:

```text
Normal model: body
Valor-active model: helm
```

Kedua pilihan dibaca dari **ZIP merge**. Dengan demikian bentuk aktif tidak lagi
dipilih langsung dari ZIP B; pilih slot yang memang berisi model aktif setelah
merge. Jika model normal dan aktif berasal dari slot yang sama, ARC tersebut harus
memiliki resource yang berbeda dan hasilnya perlu diperiksa secara manual.

Field spesifikasi dapat diedit manual bila diperlukan, tetapi nilainya harus cocok
dengan resource final.

### Plugin dan Output Final

Compiler default:

```text
D:\devkitPro\devkitARM\bin\arm-none-eabi-gcc.exe
```

Compiler dapat diganti melalui field **ARM GCC**.

Isi nama plugin, prefix log, versi, dan switch mode. Pilih ZIP final dan nama file
plugin di dalam ZIP (default `kustom.nro`).

```text
Final installable ZIP
Plugin filename in ZIP
```

Klik **Build NRO + final ZIP**. Output siap dipasang:

```text
final.zip
  romfs/nativeNX/arc/player/com/<gender>/<kode>/helm.arc
  romfs/nativeNX/arc/player/com/<gender>/<kode>/body.arc
  romfs/nativeNX/arc/player/com/<gender>/<kode>/arm.arc
  romfs/nativeNX/arc/player/com/<gender>/<kode>/wst.arc
  romfs/nativeNX/arc/player/com/<gender>/<kode>/leg.arc
  romfs/nativeNX/plugins/kustom.nro
```

Konfigurasi JSON dan hasil NRO sementara dibuat di direktori sementara; hanya ZIP
siap pakai yang ditinggalkan sebagai hasil ekspor.

---

## Mode Switch Plugin

### `valor`

Mengikuti kondisi gaya/lampu Valor dari template Unicorn.

Alurnya:

```text
normal -> aktif -> normal
```

Digunakan jika plugin kustom ingin memakai flag gameplay yang sama dengan Unicorn Valor.

### `always_active`

Plugin memakai model Valor-active yang dipilih dari merged ZIP setelah dua instance
model berhasil dipasangkan.

### `always_normal`

Plugin selalu mempertahankan model normal.

Mode ini cocok untuk pengujian paket atau memastikan satu bentuk tampil sebagai baseline.

---

## Penjelasan Mekanisme `.nro`

Plugin tidak mengganti file ARC secara langsung saat kondisi berubah.

Plugin melakukan hook pada draw routine game, lalu:

1. Mengenali resource model normal.
2. Mengenali resource model aktif.
3. Mengecek owner instance milik hunter lokal.
4. Menandai kedua instance sebagai pasangan.
5. Menyembunyikan model yang tidak sesuai dengan metode yang dipilih:
   - `alpha`: mengatur alpha instance ke nol hanya selama pemanggilan draw.
   - `zero_geometry`: mencoba menolkan jumlah vertex dan index resource hanya
     selama draw, lalu mengembalikan nilai sebelumnya; alpha juga dinolkan sebagai
     fallback. Buffer vertex tetap dialokasikan. Ini bukan retarget dan tidak
     memperbaiki posisi model yang sedang aktif.
6. Memanggil draw asli agar plugin lain tetap menerima actor.
7. Mengembalikan alpha ke nilai sebelumnya.

Untuk root model yang disembunyikan, plugin juga mencoba memperbarui world bounds agar:

- armor tidak hilang saat camera bergerak;
- weapon/attachment tidak memakai bounding box lama;
- bentuk yang lebih tinggi tidak terpotong saat arena atau jarak berubah.

Mekanisme ini harus disesuaikan jika target game memiliki versi layout yang berbeda.

---

## CLI: Inspeksi ARC

CLI tidak memerlukan GUI.

Memuat satu ARC:

```powershell
python arc_slot_tool.py list helm.arc
```

Contoh hasil:

```text
rModel player\mod\m\pl001\m_helm001
bones=3 vertices=445 indices=669 vertex_bytes=12072
```

Menyalin ARC slot:

```powershell
python arc_slot_tool.py copy-slot helm.arc body-output.arc `
  --rewrite-from "player\mod\m\pl001\m_helm001" `
  --rewrite-to "player\mod\m\pl001\m_body001"
```

Parameter:

| Parameter | Penjelasan |
|---|---|
| `source` | ARC sumber |
| `output` | ARC hasil |
| `--rewrite-from` | Internal path lama |
| `--rewrite-to` | Internal path baru |

Path ARC dapat berbeda panjang bila field path di MRL memiliki padding yang cukup;
jika tidak, CLI menolak rewrite agar layout MRL tidak rusak.

CLI menyalin seluruh ARC, mengubah nama entry yang cocok, dan memperbarui referensi
path texture di MRL. Ia tidak melakukan merge dengan CTC, CCL, TEX, atau file fisik
lain di luar ARC secara otomatis.

---

## CLI: Build NRO

Build memakai konfigurasi JSON:

```powershell
python dual_nro_builder.py example_config.json `
  --out build\custom.nro
```

Compiler custom:

```powershell
python dual_nro_builder.py example_config.json `
  --out build\custom.nro `
  --cc "D:\devkitPro\devkitARM\bin\arm-none-eabi-gcc.exe"
```

Contoh konfigurasi:

```json
{
  "plugin_name": "My Dual Armor",
  "log_prefix": "dual",
  "major": 1,
  "minor": 0,
  "patch": 0,
  "mode": "valor",
  "normal": {
    "path": "player\\mod\\m\\pl002\\m_helm002",
    "bones": 19,
    "vertices": 91332,
    "indices": 322254,
    "vertex_bytes": 2557296
  },
  "active": {
    "path": "player\\mod\\m\\pl002\\m_body002",
    "bones": 19,
    "vertices": 91332,
    "indices": 322254,
    "vertex_bytes": 2557296
  }
}
```

`indices` adalah jumlah index entry mentah, bukan jumlah segitiga.

`vertex_bytes` adalah ukuran vertex buffer pada resource MOD, bukan ukuran file ARC.

---

## Struktur ZIP Hasil

Struktur output ZIP:

```text
hasil.zip
  romfs/nativeNX/arc/player/com/<gender>/<set>/
    helm.arc
    body.arc
    arm.arc
    wst.arc
    leg.arc
  romfs/nativeNX/plugins/
    kustom.nro
```

Contoh:

```text
romfs/nativeNX/arc/player/com/m/002/helm.arc
romfs/nativeNX/arc/player/com/m/002/body.arc
romfs/nativeNX/plugins/kustom.nro
```

Pastikan nama dan path output cocok dengan jenis kelamin, armor set, dan game build.

---

## Pemeriksaan Sebelum Dipakai

Gunakan [inspector](/D:/Project/mod/Apperances/UnicornValor_v1.2_source/inspect_forms.py) pada ZIP final:

```powershell
cd D:\Project\mod\Apperances\UnicornValor_v1.2_source
python inspect_forms.py "D:\hasil\hasil.zip"
```

Untuk ARC terpisah:

```powershell
python inspect_forms.py helm.arc body.arc
```

Bandingkan hasilnya dengan nilai yang dimasukkan ke GUI:

```text
path
bones
vertices
indices
vertex_bytes
```

Jika berbeda, plugin perlu dibangun ulang dengan nilai baru.

---

## Pengujian Minimum

1. Masuk village.
2. Masuk quest.
3. Periksa bentuk normal.
4. Aktifkan kondisi mode.
5. Periksa bentuk aktif.
6. Matikan kondisi mode.
7. Pastikan kembali ke bentuk normal.
8. Berjalan dan putar camera.
9. Cek weapon, tangan, kaki, dan body bounds.
10. Ganti armor atau hunter.
11. Jalankan bersama plugin lain.

Periksa log plugin:

```text
[prefix] armor ready
[prefix] model hook ready
[prefix] active
[prefix] normal
```

Jika hook tidak berhasil, game akan memakai draw asli tanpa switching.

---

## Troubleshooting

### GUI tidak terbuka

Pastikan Tkinter tersedia:

```powershell
python -c "import tkinter"
```

Jika memakai Windows Store Python, coba Python Windows lain yang mendukung Tkinter.

### Kedua ZIP tidak dapat dimuat

Periksa:

- ZIP tidak rusak
- Kelima ARC ada
- Nama file slot benar
- ARC memiliki header `ARC\0`
- ARC memiliki resource `rModel`

### Model terlihat ganda

Kemungkinan:

- internal path tidak cocok
- indeks atau vertex buffer tidak cocok
- Armor A dipindahkan ke slot yang salah
- plugin belum dibangun ulang
- ARC lama masih terinstal di lokasi game
- plugin lain mengandung hook/model yang sama

Gunakan ZIP dan ARC final saat mengisi nilai plugin.

### Model selalu normal

Periksa:

- nilai model aktif dan normal
- log `armor ready`
- hunter lokal dikenali
- dua slot sudah dipasangkan
- mode bukan `always_normal`
- kondisi Valor atau kondisi kustom benar

### Model selalu aktif

Periksa mode:

```text
always_active
```

Untuk mode `valor`, periksa gaya dan flag aktif.

### NRO gagal dibangun

Pastikan compiler tersedia:

```powershell
& "D:\devkitPro\devkitARM\bin\arm-none-eabi-gcc.exe" --version
```

Periksa:

- output berakhiran `.nro`
- compiler berakhiran `.exe`
- field numerik hanya berisi angka
- `indices` dan `vertex_bytes` ditulis sebagai integer
- internal path tidak kosong

### `Unsupported layout`

Template ini memakai alamat dan layout spesifik dari Unicorn:

```text
MHGU Recomp 0.21.0
Forge 2.0.0
```

Versi lain dapat memiliki:

- alamat player manager berubah;
- offset equipment berubah;
- offset alpha berubah;
- signature state berbeda;
- draw routine berbeda;
- bounds routine berbeda.

Plugin tidak boleh diasumsikan kompatibel lintas build.

---

## Batasan Saat Ini

- Pemetaan GUI mengganti seluruh ARC tujuan dengan ARC sumber, bukan menggabungkan satu entry model; metadata XFS untuk slot helm dipertahankan dan dinormalkan.
- Rewrite mengganti entry ARC dan referensi path yang ditemukan pada MRL; lookup di
  resource selain MRL tidak diubah otomatis.
- Slot mapping GUI saat ini mengasumsikan satu model utama `rModel` pada setiap ARC.
- ARC yang memiliki banyak resource `rModel`, atau lookup material di luar MRL,
  memerlukan pemeriksaan manual.
- Pemetaan lintas slot mengganti seluruh ARC dan menyesuaikan internal model path,
  tetapi tidak melakukan retarget mesh atau rig MOD.
- Template NRO memakai layout MHGU Recomp 0.21.0 dan Forge 2.0.0.
- Kondisi default template saat ini adalah Valor dari Unicorn.
- Kondisi kustom selain Valor perlu ditambahkan manual ke `dual_nro_template.py`.
- GUI belum menampilkan preview 3D hasil pemindahan slot.
- GUI belum memverifikasi CTC/CCL/TEX antar slot secara otomatis.
- Copy ARC lintas slot menempatkan ARC pada slot tujuan dan mengganti internal model
  path; transformasi mesh/skeleton lintas slot belum dilakukan otomatis.

---

## Contoh Pemakaian Cepat

```powershell
cd D:\Project\mod\Apperances\DualModelTools

python -m py_compile dual_model_gui.py dual_nro_builder.py arc_slot_tool.py

python dual_model_gui.py
```

Di GUI:

1. Tab **Merge Armor ZIPs**: pilih ZIP A dan ZIP B.
2. Tarik kotak ARC A ke slot B yang diinginkan, atau tarik dua kotak ARC B untuk
   menukar isinya. Double-click kotak A untuk mempertahankan ARC B pada slot itu.
3. Ekspor **merged armor ZIP** tanpa plugin.
4. Tab **Build NRO from Merged Armor**: load ZIP merge dan pilih model Normal serta
   Valor-active dari slot hasil merge.
5. Isi nama dan versi plugin, pilih final ZIP, lalu klik **Build NRO + final ZIP**.

Untuk test build NRO tanpa GUI:

```powershell
python dual_nro_builder.py example_config.json --out build\example-custom.nro
```