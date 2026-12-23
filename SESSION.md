# Sesi implementasi awal — v1.0.0

## Selesai

- Gateway async lokal dengan routing tetap untuk OpenAI, Anthropic, Gemini,
  dan OpenRouter serta penerusan SSE.
- Parser usage lintas provider dengan fallback hitung token menggunakan
  `tiktoken`.
- Engine estimasi biaya USD/IDR yang tarif dan kursnya dapat diubah.
- Penyimpanan dan agregasi usage SQLite.
- UI Windows System Tray dengan kontrol proxy dan ringkasan harian/bulanan.
- Dokumentasi instalasi, integrasi Base URL, arsitektur, dan tes unit.

## Rencana v1.1.0

- CLI dashboard baca-saja untuk agregasi dan riwayat database SQLite.
- Filter rentang waktu/provider/model dan ekspor laporan.
- Konfigurasi tarif/kurs serta provider yang dapat dikelola tanpa mengedit JSON.
