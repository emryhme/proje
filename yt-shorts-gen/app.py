"""
YouTube Klip + Altyazı Aracı
-----------------------------
YouTube linki ya da yerel video dosyası ve zaman damgası listesi verirsin;
script videoyu (gerekiyorsa) indirir, belirtilen aralıkları keser, her klip
için otomatik altyazı üretir (dilini kendi algılar), altyazıyı videoya yakar
ve seçtiğin klasöre kaydeder.

Altyazı görünümü (font, boyut, renk, konum) ve işlemci (CPU/GPU) arayüzden
seçilebilir.

Kullanım:
    pip install -r requirements.txt
    python app.py
Tarayıcıda http://127.0.0.1:7860 açılır.

Gereksinimler: ffmpeg sistemde kurulu olmalı (PATH'te bulunmalı).
"""

import re
import shutil
import subprocess
import sys
import tempfile
from pathlib import Path

import gradio as gr

# faster-whisper modeli tembel (lazy) yüklenir, (model_size, device) başına cache'lenir.
_whisper_model_cache = {}

FONT_CHOICES = ["Arial", "Verdana", "Tahoma", "Georgia", "Impact", "Courier New", "Comic Sans MS"]
POSITION_CHOICES = {"Alt (varsayılan)": 2, "Orta": 5, "Üst": 8}


# --------------------------------------------------------------------------
# Yardımcı fonksiyonlar
# --------------------------------------------------------------------------

TIMESTAMP_LINE_RE = re.compile(
    r"^\s*(\d{1,2}:\d{2}:\d{2})\s*-\s*(\d{1,2}:\d{2}:\d{2})\s+(.+?)\s*$"
)


def parse_timestamps(text: str):
    """
    Kullanıcının yapıştırdığı metni satır satır ayrıştırır.
    Beklenen format: 00:02:10 - 00:03:28 Klip Başlığı
    """
    segments = []
    for line_no, raw_line in enumerate(text.splitlines(), start=1):
        line = raw_line.strip()
        if not line:
            continue
        match = TIMESTAMP_LINE_RE.match(line)
        if not match:
            raise ValueError(
                f"Satır {line_no} anlaşılamadı: '{raw_line}'\n"
                f"Beklenen format: 00:02:10 - 00:03:28 Klip Başlığı"
            )
        start_str, end_str, title = match.groups()
        start_sec = timestamp_to_seconds(start_str)
        end_sec = timestamp_to_seconds(end_str)
        if end_sec <= start_sec:
            raise ValueError(f"Satır {line_no}: bitiş zamanı başlangıçtan önce olamaz.")
        segments.append({"start": start_sec, "end": end_sec, "title": title})
    if not segments:
        raise ValueError("Hiç geçerli zaman damgası bulunamadı.")
    return segments


def timestamp_to_seconds(ts: str) -> float:
    parts = [int(p) for p in ts.split(":")]
    while len(parts) < 3:
        parts.insert(0, 0)
    h, m, s = parts
    return h * 3600 + m * 60 + s


def sanitize_filename(name: str) -> str:
    name = re.sub(r"[^\w\s.,çğıöşüÇĞİÖŞÜ-]", "", name, flags=re.UNICODE)
    name = re.sub(r"\s+", "_", name).strip("_")
    return name[:80] if name else "klip"


def hex_to_ass_color(hex_color: str, alpha_hex: str = "00") -> str:
    """
    '#RRGGBB' formatındaki rengi ASS/SSA altyazı formatının kullandığı
    '&HAABBGGRR' formatına çevirir (alpha varsayılan 00 = tam opak).
    """
    hex_color = (hex_color or "#FFFFFF").lstrip("#")
    if len(hex_color) != 6:
        hex_color = "FFFFFF"
    rr, gg, bb = hex_color[0:2], hex_color[2:4], hex_color[4:6]
    return f"&H{alpha_hex}{bb}{gg}{rr}".upper()


def run_cmd(cmd: list, log_fn):
    """Bir komutu çalıştırır, hata olursa istisna fırlatır."""
    log_fn(f"$ {' '.join(cmd)}")
    result = subprocess.run(cmd, capture_output=True, text=True)
    if result.returncode != 0:
        raise RuntimeError(f"Komut başarısız oldu:\n{result.stderr[-2000:]}")
    return result


DOWNLOAD_PERCENT_RE = re.compile(r"\[download\]\s+([\d.]+)%")


def download_video(youtube_url: str, workdir: Path, log_fn):
    """
    yt-dlp'yi canlı çıktısını okuyarak çalıştırır.
    ('progress', 0.0-1.0) veya ('log', mesaj) olaylarını yield eder,
    sonunda indirilen dosyanın Path'ini return eder.
    """
    output_template = str(workdir / "source.%(ext)s")
    cmd = [
        sys.executable, "-m", "yt_dlp",
        "-f", "bv*[ext=mp4]+ba[ext=m4a]/bv*+ba/b[ext=mp4]/best",
        "--merge-output-format", "mp4",
        "--newline",
        "--progress-template", "[download] %(progress._percent_str)s",
        "-o", output_template,
        youtube_url,
    ]
    log_fn(f"$ {' '.join(cmd)}")

    proc = subprocess.Popen(
        cmd, stdout=subprocess.PIPE, stderr=subprocess.STDOUT,
        text=True, bufsize=1, universal_newlines=True,
    )
    tail_lines = []
    for raw_line in proc.stdout:
        line = raw_line.strip()
        if not line:
            continue
        tail_lines.append(line)
        tail_lines = tail_lines[-30:]
        match = DOWNLOAD_PERCENT_RE.search(line)
        if match:
            pct = float(match.group(1))
            yield ("progress", pct / 100.0)
        else:
            yield ("log", line)
    proc.wait()

    if proc.returncode != 0:
        raise RuntimeError("yt-dlp indirme başarısız oldu:\n" + "\n".join(tail_lines[-15:]))

    candidates = list(workdir.glob("source.*"))
    video_candidates = [p for p in candidates if p.suffix.lower() in (".mp4", ".mkv", ".webm")]
    if not video_candidates:
        raise RuntimeError("İndirilen video dosyası bulunamadı.")
    yield ("log", f"İndirme tamamlandı: {video_candidates[0].name}")
    return video_candidates[0]


def cut_clip(source: Path, start: float, end: float, output_path: Path, log_fn):
    duration = end - start
    log_fn(f"Kesiliyor: {output_path.name} ({duration:.1f} sn)")
    cmd = [
        "ffmpeg", "-y",
        "-ss", str(start),
        "-i", str(source),
        "-t", str(duration),
        "-c:v", "libx264", "-c:a", "aac",
        "-avoid_negative_ts", "make_zero",
        str(output_path),
    ]
    run_cmd(cmd, log_fn)


def get_whisper_model(model_size: str, device: str, log_fn):
    cache_key = (model_size, device)
    if cache_key not in _whisper_model_cache:
        log_fn(f"Whisper modeli yükleniyor ({model_size}, cihaz: {device})... İlk seferde biraz sürebilir.")
        from faster_whisper import WhisperModel
        compute_type = "float16" if device == "cuda" else "int8"
        try:
            model = WhisperModel(model_size, device=device, compute_type=compute_type)
        except Exception as e:
            if device == "cuda":
                log_fn(f"GPU kullanılamadı ({e}), CPU'ya düşülüyor.")
                model = WhisperModel(model_size, device="cpu", compute_type="int8")
            else:
                raise
        _whisper_model_cache[cache_key] = model
    return _whisper_model_cache[cache_key]


def format_srt_timestamp(seconds: float) -> str:
    h = int(seconds // 3600)
    m = int((seconds % 3600) // 60)
    s = int(seconds % 60)
    ms = int((seconds - int(seconds)) * 1000)
    return f"{h:02d}:{m:02d}:{s:02d},{ms:03d}"


def transcribe_to_srt(clip_path: Path, srt_path: Path, model_size: str, device: str, log_fn):
    """
    Altyazı çıkarır. GPU seçiliyse ama CUDA/cuBLAS/cuDNN kütüphaneleri eksikse
    (hata model oluşturulurken değil, ilk transkripsiyon anında ortaya çıkabilir),
    otomatik olarak CPU'ya düşer. Kullanılan gerçek cihazı geri döndürür ki
    sonraki kliplerde tekrar tekrar başarısız GPU denemesi yapılmasın.
    """
    log_fn(f"Altyazı çıkarılıyor: {clip_path.name}")
    effective_device = device
    try:
        model = get_whisper_model(model_size, device, log_fn)
        segments_iter, info = model.transcribe(str(clip_path), beam_size=5)
        segments = list(segments_iter)  # generator burada değerlendirilir, hata varsa burada patlar
    except Exception as e:
        if device == "cuda":
            log_fn(f"GPU ile altyazı çıkarma başarısız oldu ({e}). CPU'ya geçiliyor.")
            _whisper_model_cache.pop((model_size, "cuda"), None)
            effective_device = "cpu"
            model = get_whisper_model(model_size, "cpu", log_fn)
            segments_iter, info = model.transcribe(str(clip_path), beam_size=5)
            segments = list(segments_iter)
        else:
            raise

    log_fn(f"Algılanan dil: {info.language} (güven: {info.language_probability:.2f})")
    with open(srt_path, "w", encoding="utf-8") as f:
        idx = 1
        for seg in segments:
            f.write(f"{idx}\n")
            f.write(f"{format_srt_timestamp(seg.start)} --> {format_srt_timestamp(seg.end)}\n")
            f.write(f"{seg.text.strip()}\n\n")
            idx += 1
    return effective_device


def burn_subtitles(clip_path: Path, srt_path: Path, output_path: Path, style_opts: dict, log_fn):
    log_fn(f"Altyazı videoya yakılıyor: {output_path.name}")
    srt_escaped = str(srt_path).replace("\\", "/").replace(":", "\\:")

    primary = hex_to_ass_color(style_opts["font_color"])
    outline = hex_to_ass_color(style_opts["outline_color"])
    alignment = POSITION_CHOICES.get(style_opts["position"], 2)

    style = (
        f"FontName={style_opts['font_name']},"
        f"FontSize={style_opts['font_size']},"
        f"PrimaryColour={primary},"
        f"OutlineColour={outline},"
        f"BorderStyle=1,"
        f"Outline={style_opts['outline_width']},"
        f"Shadow=0,"
        f"Bold={1 if style_opts.get('bold') else 0},"
        f"Alignment={alignment},"
        f"MarginV={style_opts['margin_v']}"
    )
    cmd = [
        "ffmpeg", "-y",
        "-i", str(clip_path),
        "-vf", f"subtitles='{srt_escaped}':force_style='{style}'",
        "-c:a", "copy",
        str(output_path),
    ]
    run_cmd(cmd, log_fn)


def check_dependencies(need_ytdlp: bool):
    """ffmpeg PATH'te mi ve (gerekiyorsa) yt-dlp modülü kurulu mu diye önceden kontrol eder."""
    problems = []
    if shutil.which("ffmpeg") is None:
        problems.append(
            "ffmpeg bulunamadı. Kurup PATH'e eklediğinizden emin olun "
            "(README.md > Kurulum bölümüne bakın)."
        )
    if need_ytdlp:
        try:
            import yt_dlp  # noqa: F401
        except ImportError:
            problems.append("yt-dlp Python paketi kurulu değil: `pip install -r requirements.txt` çalıştırın.")
    if problems:
        raise RuntimeError(" | ".join(problems))


# --------------------------------------------------------------------------
# Ana işlem
# --------------------------------------------------------------------------

def process(
    source_type,
    youtube_url,
    local_path,
    timestamps_text,
    output_folder,
    whisper_model_size,
    device,
    font_name,
    font_size,
    font_color,
    outline_color,
    outline_width,
    bold,
    position,
    margin_v,
    progress=gr.Progress(),
):
    logs = []

    def log(msg):
        logs.append(msg)

    style_opts = {
        "font_name": font_name,
        "font_size": int(font_size),
        "font_color": font_color,
        "outline_color": outline_color,
        "outline_width": int(outline_width),
        "bold": bold,
        "position": position,
        "margin_v": int(margin_v),
    }

    is_youtube = source_type == "YouTube Linki"

    try:
        check_dependencies(need_ytdlp=is_youtube)

        if is_youtube:
            if not youtube_url or not youtube_url.strip():
                raise ValueError("YouTube linki boş olamaz.")
        else:
            if not local_path or not local_path.strip():
                raise ValueError("Video dosya yolu boş olamaz.")
            local_video_path = Path(local_path.strip()).expanduser()
            if not local_video_path.is_file():
                raise ValueError(f"Dosya bulunamadı: {local_video_path}")

        segments = parse_timestamps(timestamps_text)

        out_dir = Path(output_folder).expanduser()
        out_dir.mkdir(parents=True, exist_ok=True)

        with tempfile.TemporaryDirectory() as tmp:
            workdir = Path(tmp)

            # İndirme adımı sadece YouTube modunda vardır.
            total_steps = (1 if is_youtube else 0) + (len(segments) * 3)
            current_step = 0

            if is_youtube:
                log("YouTube videosu indiriliyor...")
                download_gen = download_video(youtube_url.strip(), workdir, log)
                last_pct_logged = -1
                source_video = None
                while True:
                    try:
                        event, payload = next(download_gen)
                    except StopIteration as stop:
                        source_video = stop.value
                        break
                    if event == "progress":
                        progress((current_step + payload) / total_steps, desc=f"İndiriliyor: %{payload * 100:.0f}")
                        pct_int = int(payload * 100)
                        if pct_int != last_pct_logged and pct_int % 5 == 0:
                            last_pct_logged = pct_int
                            yield "\n".join(logs + [f"İndiriliyor... %{pct_int}"]), []
                    else:
                        log(payload)
                        yield "\n".join(logs), []
                current_step += 1
                progress(current_step / total_steps, desc="İndirme tamamlandı")
                yield "\n".join(logs), []
            else:
                source_video = local_video_path
                log(f"Yerel video kullanılıyor: {source_video}")
                yield "\n".join(logs), []

            output_files = []
            total = len(segments)
            for i, seg in enumerate(segments, start=1):
                safe_title = sanitize_filename(seg["title"])
                raw_clip = workdir / f"clip_{i:02d}_{safe_title}.mp4"
                srt_file = workdir / f"clip_{i:02d}_{safe_title}.srt"
                final_clip = out_dir / f"{i:02d}_{safe_title}.mp4"

                progress(current_step / total_steps, desc=f"Klip {i}/{total}: kesiliyor")
                cut_clip(source_video, seg["start"], seg["end"], raw_clip, log)
                current_step += 1
                yield "\n".join(logs), output_files

                progress(current_step / total_steps, desc=f"Klip {i}/{total}: altyazı çıkarılıyor")
                device = transcribe_to_srt(raw_clip, srt_file, whisper_model_size, device, log)
                current_step += 1
                yield "\n".join(logs), output_files

                progress(current_step / total_steps, desc=f"Klip {i}/{total}: altyazı yakılıyor")
                burn_subtitles(raw_clip, srt_file, final_clip, style_opts, log)
                current_step += 1
                output_files.append(str(final_clip))
                log(f"✅ Kaydedildi: {final_clip}")
                yield "\n".join(logs), output_files

            progress(1.0, desc="Tamamlandı")
            log(f"\nTüm klipler tamamlandı. Toplam {len(output_files)} dosya '{out_dir}' klasörüne kaydedildi.")
            yield "\n".join(logs), output_files

    except Exception as e:
        log(f"\n❌ HATA: {e}")
        yield "\n".join(logs), []


# --------------------------------------------------------------------------
# Gradio arayüzü
# --------------------------------------------------------------------------

EXAMPLE_TIMESTAMPS = """00:02:10 - 00:03:28 Piyasalardaki rotasyon ve yayının önemi
00:03:29 - 00:05:06 Kriz yönetimi ve erteleme alışkanlığının maliyeti"""

with gr.Blocks(title="YouTube Klip + Altyazı Aracı") as demo:
    gr.Markdown("# 🎬 YouTube Klip + Altyazı Aracı")
    gr.Markdown(
        "YouTube linkini ya da bilgisayarındaki video dosyasını ver, klip "
        "zaman damgalarını gir, aracı çalıştır. Belirttiğin aralıklar "
        "kesilecek, otomatik altyazı eklenecek ve seçtiğin klasöre kaydedilecek."
    )

    with gr.Row():
        with gr.Column(scale=1):
            source_type = gr.Radio(
                choices=["YouTube Linki", "Bilgisayarımda video dosyası var"],
                value="YouTube Linki",
                label="Video Kaynağı",
            )
            youtube_url = gr.Textbox(
                label="YouTube Linki",
                placeholder="https://www.youtube.com/watch?v=...",
                visible=True,
            )
            local_path = gr.Textbox(
                label="Video Dosya Yolu",
                placeholder=r"C:\Users\isim\Videos\video.mp4",
                visible=False,
            )
            timestamps_text = gr.Textbox(
                label="Zaman Damgaları (her satıra bir klip)",
                placeholder=EXAMPLE_TIMESTAMPS,
                lines=8,
            )
            output_folder = gr.Textbox(label="Kayıt Klasörü", value=str(Path.home() / "OpenShorts_Klipler"))

            with gr.Accordion("İşlemci Ayarları", open=True):
                device = gr.Radio(
                    choices=["cpu", "cuda"],
                    value="cpu",
                    label="İşlemci",
                    info="'cuda' NVIDIA GPU'nuz varsa çok daha hızlıdır. Yoksa otomatik CPU'ya döner.",
                )
                whisper_model_size = gr.Dropdown(
                    choices=["tiny", "base", "small", "medium", "large-v3"],
                    value="base",
                    label="Altyazı Model Boyutu",
                    info="Büyüdükçe daha doğru ama daha yavaş. Türkçe için small/medium önerilir.",
                )

            with gr.Accordion("Altyazı Görünümü", open=True):
                with gr.Row():
                    font_name = gr.Dropdown(choices=FONT_CHOICES, value="Arial", label="Font")
                    font_size = gr.Slider(minimum=10, maximum=48, value=16, step=1, label="Font Boyutu")
                with gr.Row():
                    font_color = gr.ColorPicker(value="#FFFFFF", label="Yazı Rengi")
                    outline_color = gr.ColorPicker(value="#000000", label="Kontur (Outline) Rengi")
                with gr.Row():
                    outline_width = gr.Slider(minimum=0, maximum=6, value=2, step=1, label="Kontur Kalınlığı")
                    bold = gr.Checkbox(value=True, label="Kalın (Bold)")
                with gr.Row():
                    position = gr.Radio(
                        choices=list(POSITION_CHOICES.keys()),
                        value="Alt (varsayılan)",
                        label="Konum",
                    )
                    margin_v = gr.Slider(minimum=0, maximum=200, value=40, step=5, label="Kenar Boşluğu (dikey)")

            run_btn = gr.Button("Klipleri Oluştur", variant="primary")

        with gr.Column(scale=1):
            log_output = gr.Textbox(label="İşlem Günlüğü", lines=24, interactive=False)
            files_output = gr.Files(label="Oluşturulan Klipler")

    def toggle_source(choice):
        is_yt = choice == "YouTube Linki"
        return gr.update(visible=is_yt), gr.update(visible=not is_yt)

    source_type.change(
        fn=toggle_source,
        inputs=[source_type],
        outputs=[youtube_url, local_path],
    )

    run_btn.click(
        fn=process,
        inputs=[
            source_type,
            youtube_url,
            local_path,
            timestamps_text,
            output_folder,
            whisper_model_size,
            device,
            font_name,
            font_size,
            font_color,
            outline_color,
            outline_width,
            bold,
            position,
            margin_v,
        ],
        outputs=[log_output, files_output],
    )

if __name__ == "__main__":
    demo.queue().launch()