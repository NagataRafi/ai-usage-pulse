# AI Usage Pulse

Pemantau penggunaan API AI lokal untuk Windows. Gateway HTTP lokal meneruskan
request ke OpenAI, Anthropic, Google Gemini, atau OpenRouter, membaca token
usage dari respons JSON/SSE, menyimpan ringkasan pada SQLite, dan menampilkan
statistik melalui ikon System Tray. Hybrid Mode menggabungkan proxy ini dengan
watcher sesi VS Code/GitHub Copilot, sehingga percakapan IDE dapat dipantau
tanpa mengubah Base URL.

## Instalasi dan menjalankan

Persyaratan: Python 3.10+ dan Windows.

```powershell
py -3 -m venv .venv
.\.venv\Scripts\Activate.ps1
python -m pip install -r requirements.txt
.\.venv\Scripts\pythonw.exe main.py
```

`pythonw.exe` menjalankan aplikasi tanpa jendela console. Untuk debugging,
jalankan `python main.py` dari terminal. Tray dan watcher akan berjalan di
background. Klik kanan ikon untuk mengaktifkan
proxy (default `127.0.0.1:8787`), melihat ringkasan, menghapus statistik hari
ini, membuka folder data, atau keluar. Log tersimpan di `data/ai-usage-pulse.log`
dan database di `data/usage.db`.

## VS Code & GitHub Copilot (Hybrid Mode)

Watcher otomatis memantau penyimpanan lokal:

- `%APPDATA%\Code\User\workspaceStorage` (termasuk `chatSessions\*.json` dan
  `state.vscdb`).
- `%APPDATA%\Code\User\globalStorage` (termasuk `state.vscdb`).

Saat pertama kali aktif, riwayat yang sudah ada dijadikan baseline dan tidak
dihitung ulang. Turn baru yang stabil dipasangkan prompt/respons-nya, dihitung
menggunakan `tiktoken`, lalu dicatat sebagai provider `vscode-copilot`.
Fingerprint/hash dan offset disimpan di `data/watcher_state.json` untuk
deduplikasi; teks percakapan tidak disimpan di state atau dikirim ke layanan
eksternal. Ikon tray menampilkan status watcher. Jika metadata model sesi
tersedia, model tersebut dipakai untuk tarif; model yang tidak dikenal tetap
dicatat dengan biaya nol sampai tarifnya ditambahkan ke `config/pricing.json`.

Token dari sesi adalah estimasi teks lokal, bukan angka usage resmi provider:
system prompt, tool, gambar, dan detail tokenisasi internal mungkin tidak
terwakili. File sesi yang tidak disimpan oleh VS Code juga tidak dapat dibaca
watcher. Proxy tetap menjadi jalur yang dapat membaca usage resmi respons API
jika aplikasi mendukung custom Base URL.

## CLI Dashboard

```powershell
.\.venv\Scripts\python.exe cli.py
.\.venv\Scripts\python.exe cli.py --days 30
.\.venv\Scripts\python.exe cli.py --watch
```

Dashboard Rich menampilkan ringkasan hari ini, 7 hari terakhir, dan bulan ini,
agregasi provider/model, grafik token harian, serta 10 aktivitas terakhir.
`--days` mengatur rentang rincian provider/grafik (default `7`); `--watch`
memperbarui tampilan setiap 5 detik.

## Mengarahkan aplikasi AI/IDE

Atur Base URL aplikasi ke prefiks provider yang sesuai, lalu gunakan API key
provider Anda seperti biasa. Contoh:

| Provider | Base URL lokal |
| --- | --- |
| OpenAI | `http://127.0.0.1:8787/openai/v1` |
| Anthropic | `http://127.0.0.1:8787/anthropic/v1` |
| Google Gemini | `http://127.0.0.1:8787/gemini/v1beta` |
| OpenRouter | `http://127.0.0.1:8787/openrouter/api/v1` |

Misalnya request OpenAI `/chat/completions` diteruskan ke
`https://api.openai.com/v1/chat/completions`. Gateway tidak menyimpan API key
atau payload request. Ia hanya menyimpan provider, model, timestamp, durasi,
jumlah token, dan estimasi biaya. Untuk stream, SSE diteruskan tanpa
dikumpulkan sebelum dikirim; usage pada event stream dicatat jika tersedia.
Jika usage tidak tersedia, jumlah token teks diperkirakan menggunakan
`tiktoken`. Pastikan aplikasi mengizinkan penggunaan custom Base URL.

## Harga

Tarif dan kurs dapat diubah pada `config/pricing.json`; tarif dihitung per satu
juta token dan nilai yang disediakan adalah contoh estimasi yang bisa
disesuaikan. Model yang tidak memiliki tarif akan dicatat dengan biaya nol
sampai tarif model ditambahkan. Perkiraan tidak menggantikan tagihan provider.

## Pengembangan dan tes

```powershell
python -m pytest
```

## Roadmap

### v1.1.0

- Filter dan ekspor laporan usage dari CLI Dashboard.
- Pengaturan provider, tarif, serta kurs lewat UI.
