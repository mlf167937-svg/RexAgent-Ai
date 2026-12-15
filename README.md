# GitHub Actions Autonomous Coding Agent

Agent ini menjalankan DeepSeek Coder 6.7B melalui Ollama pada GitHub-hosted Ubuntu runner.
Agent membaca `prompt.txt`, mengekstrak ZIP dari `workspace/`, menggunakan tools terbatas,
lalu mengunggah dua artifact:

- `penjelasan-ai` → `penjelasan-ai.txt`
- `hasil-build-atau-coding` → `hasil-build-atau-coding.zip`

## Cara menggunakan 

1. Buat repository GitHub dan salin seluruh isi folder proyek ini ke root repository.
2. Masukkan project ZIP ke `workspace/`.
3. Edit `prompt.txt`, ganti `[TULIS INSTRUKSI PEKERJAAN DI SINI]` dengan tugas yang diinginkan.
4. Commit dan push.
5. Buka tab **Actions** → **Autonomous Coding Agent** → **Run workflow**.
6. Setelah selesai, buka run tersebut dan unduh kedua artifact.

Workflow juga berjalan otomatis saat ada push yang mengubah `prompt.txt`, `workspace/`, `agent/`,
atau workflow itu sendiri.

## Kebutuhan resource / keterbatasan model

Workflow mengunduh `deepseek-coder:6.7b` dari Ollama setiap kali cache model tidak tersedia.
Model 6.7B membutuhkan beberapa GB RAM dan penyimpanan. GitHub-hosted runner standar dapat
kehabisan memori, terutama pada runner private repository dengan resource lebih kecil.
Jika terjadi OOM atau proses model dihentikan, gunakan runner yang lebih besar atau model
quantized yang lebih kecil dengan mengubah `OLLAMA_MODEL`.

## Tools yang tersedia untuk model

- `list_files`, `read_file`, `write_file`, `delete_file`
- `search_text`
- `unzip`, `zip`
- `run_command` dengan allowlist terbatas

`run_command` tidak menggunakan shell dan hanya menerima:
- `python -m compileall ...`
- `python -m pytest ...`
- `python -m unittest ...`
- `pytest ...`
- `npm test ...`
- `npm run build`
- `npm run test`

Tidak tersedia `curl`, `wget`, `sudo`, shell, package manager, atau akses bebas ke jaringan.

## Keamanan penting

- Gunakan hanya ZIP dan prompt yang kamu percaya. Project test/build dapat menjalankan kode project.
- Jangan menaruh token, password, SSH key, atau secrets di ZIP maupun prompt.
- Workflow menggunakan `contents: read` dan checkout tanpa menyimpan credential Git.
- Tool paths dibatasi ke folder project; ekstraksi ZIP memeriksa path traversal dan menolak symlink.
- Runner hosted bersifat sementara, tetapi ini bukan sandbox keamanan sempurna.
- Agent tidak boleh mengubah `.github/`, folder `agent/`, atau kebijakan keamanan.
- Periksa hasil ZIP sebelum menjalankan atau menerapkannya di sistem lain.

## Catatan kompatibilitas

DeepSeek Coder 6.7B bukan model tool-calling native yang dijamin konsisten. Implementasi ini
menggunakan protokol JSON sederhana yang dipandu system prompt. Model dapat salah format,
mengulang langkah, atau berhenti sebelum selesai. Batas default adalah 30 langkah.

Artifacts disimpan selama 14 hari. Riwayat run tetap terlihat di tab Actions sesuai retensi
log GitHub repository.
