# AI Usage Pulse

Pemantau penggunaan API AI lokal untuk Windows. Gateway HTTP lokal meneruskan
request ke OpenAI, Anthropic, Google Gemini, atau OpenRouter, membaca token
usage dari respons JSON/SSE, menyimpan ringkasan pada SQLite, dan menampilkan
statistik melalui ikon System Tray.

## Instalasi dan menjalankan

Persyaratan: Python 3.10+ dan Windows.

```powershell
py -3 -m venv .venv
.\.venv\Scripts\Activate.ps1
python -m pip install -r requirements.txt
.\.venv\Scripts\pythonw.exe main.py
```

`pythonw.exe` menjalankan aplikasi tanpa jendela console. Untuk debugging,
jalankan `python main.py` dari terminal. Tray akan mulai berjalan di background. Klik kanan ikon untuk mengaktifkan
proxy (default `127.0.0.1:8787`), melihat ringkasan, menghapus statistik hari
ini, membuka folder data, atau keluar. Log tersimpan di `data/ai-usage-pulse.log`
dan database di `data/usage.db`.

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

- CLI Dashboard untuk membaca agregasi dan riwayat dari SQLite.
- Filter dan ekspor laporan usage.
- Pengaturan provider, tarif, serta kurs lewat UI.
