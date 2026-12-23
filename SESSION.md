# Catatan implementasi — v1.1.0

## Selesai

- Gateway async lokal dengan routing tetap untuk OpenAI, Anthropic, Gemini,
  dan OpenRouter serta penerusan SSE.
- Parser usage lintas provider dengan fallback hitung token menggunakan
  `tiktoken`.
- Engine estimasi biaya USD/IDR yang tarif dan kursnya dapat diubah.
- Penyimpanan dan agregasi usage SQLite.
- UI Windows System Tray dengan kontrol proxy dan ringkasan harian/bulanan.
- Dokumentasi instalasi, integrasi Base URL, arsitektur, dan tes unit.

## Pembaruan v1.1.0

- Hybrid Mode memantau `workspaceStorage` dan `globalStorage` VS Code, termasuk
  `chatSessions/*.json` dan perubahan JSON di `state.vscdb`.
- Riwayat yang sudah ada dijadikan baseline; hash turn, settle period, dan
  `source_key` unik mencegah prompt/respons dihitung ganda.
- Token sesi dihitung lokal menggunakan `tiktoken`, ditaksir biayanya dari
  konfigurasi harga, lalu dicatat dengan provider `vscode-copilot`.
- `logs` menjadi tabel agregasi bersama; data `usage` lama dimigrasikan sekali
  dan penulisan proxy tetap kompatibel.
- CLI Rich menyediakan ringkasan harian/7 hari/bulanan, provider/model, grafik
  token per hari, dan 10 aktivitas terbaru. `--days` mengubah rentang rincian,
  sementara `--watch` memperbarui setiap lima detik.

## Pengembangan selanjutnya

- Filter provider/model serta ekspor laporan dari CLI.
- Konfigurasi tarif/kurs yang dapat dikelola lewat UI.
- Dukungan parser tambahan saat format penyimpanan sesi VS Code berubah.
