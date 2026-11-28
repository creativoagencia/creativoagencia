import os
os.environ["TORCH_FORCE_WEIGHTS_ONLY_LOAD"] = "0"
import sys
import json
import re
import shutil
import subprocess
import threading
import urllib.parse
from http.server import HTTPServer, SimpleHTTPRequestHandler
import email

PORT = int(os.environ.get("PORT", 8085))
BASE_DIR = os.path.dirname(os.path.abspath(__file__))
SONGS_DIR = os.path.dirname(BASE_DIR)  # /Users/nexostreaming/Music/Pistas_Musicales
default_sep_dir = os.path.join(SONGS_DIR, "Convertidos") if os.path.exists(SONGS_DIR) else os.path.join(BASE_DIR, "Convertidos")
SEPARATED_DIR = os.environ.get("CONVERTIDOS_DIR", default_sep_dir)
UPLOADS_DIR = os.path.join(BASE_DIR, "uploads")
BIN_DIR = os.path.join(BASE_DIR, "bin")
MODELS_DIR = os.path.join(BASE_DIR, "models")

def resolve_bin(name, local_relative):
    local_path = os.path.join(BASE_DIR, local_relative)
    if os.path.isfile(local_path) and os.access(local_path, os.X_OK):
        return local_path
    found = shutil.which(name)
    if found:
        return found
    return local_path

FFMPEG_BIN = resolve_bin("ffmpeg", "bin/ffmpeg")
DEMUCS_BIN = resolve_bin("demucs", "venv/bin/demucs")
AUDIO_SEP_BIN = resolve_bin("audio-separator", "venv/bin/audio-separator")
YT_DLP_BIN = resolve_bin("yt-dlp", "venv/bin/yt-dlp")

os.makedirs(SEPARATED_DIR, exist_ok=True)
os.makedirs(UPLOADS_DIR, exist_ok=True)
os.makedirs(MODELS_DIR, exist_ok=True)

# Add local bin and system bins to PATH for ffmpeg and yt-dlp
current_path = os.environ.get("PATH", "")
os.environ["PATH"] = f"{BIN_DIR}:/usr/local/bin:/usr/bin:{current_path}"

jobs = {}

import unicodedata

def get_clean_song_title(filename):
    base = os.path.basename(str(filename or ''))
    base = base.replace('\ufffd', '')
    try:
        normalized = unicodedata.normalize('NFKD', base)
        base = "".join([c for c in normalized if not unicodedata.combining(c)])
    except Exception:
        pass
    for ext in ['.mp3.mpeg', '.mpeg', '.mp3', '.wav', '.flac', '.m4a', '.ogg', '.aac']:
        if base.lower().endswith(ext):
            base = base[:-len(ext)]
            break
    cleaned = re.sub(r'\(mp3cut\.net\)', '', base, flags=re.IGNORECASE)
    cleaned = re.sub(r'_\s*PISTAS\s*', '', cleaned, flags=re.IGNORECASE)
    cleaned = re.sub(r'_\s*PISTA\s*', '', cleaned, flags=re.IGNORECASE)
    cleaned = re.sub(r'\(Official\s*(Music\s*)?Video\)', '', cleaned, flags=re.IGNORECASE)
    cleaned = re.sub(r'\[Official\s*(Music\s*)?Video\]', '', cleaned, flags=re.IGNORECASE)
    cleaned = re.sub(r'\(Video\s*Oficial\)', '', cleaned, flags=re.IGNORECASE)
    cleaned = re.sub(r'\[Video\s*Oficial\]', '', cleaned, flags=re.IGNORECASE)
    cleaned = re.sub(r'\(Audio\)', '', cleaned, flags=re.IGNORECASE)
    cleaned = re.sub(r'\[Audio\]', '', cleaned, flags=re.IGNORECASE)
    cleaned = re.sub(r'[^\w\s\-\.]', '', cleaned)
    cleaned = cleaned.strip().strip('_').strip('-').strip()
    return cleaned if cleaned else "Cancion"

def make_job_folder(filename):
    song_title = get_clean_song_title(filename)
    slug = re.sub(r'[^\w\s\-\.]', '', song_title).strip()
    slug = re.sub(r'[\s\-]+', '_', slug)
    base_folder = f"job_{slug}"
    folder_name = base_folder
    counter = 2
    while os.path.exists(os.path.join(SEPARATED_DIR, folder_name)):
        folder_name = f"{base_folder}_{counter}"
        counter += 1
    return folder_name, song_title

def get_youtube_title(url):
    try:
        cmd = [
            YT_DLP_BIN,
            "--extractor-args", "youtube:player_client=ios,android,mweb",
            "--no-playlist",
            "--print", "title",
            url
        ]
        res = subprocess.run(cmd, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL, text=True, timeout=15)
        if res.returncode == 0 and res.stdout.strip():
            lines = [l.strip() for l in res.stdout.strip().splitlines() if l.strip() and not l.startswith("Deprecated") and not l.startswith("WARNING") and not l.startswith("/")]
            if lines:
                return lines[-1]
    except Exception:
        pass
    return None

def trim_silence_ffmpeg(file_path, threshold_db=-45):
    """Trims leading and trailing silence using FFmpeg silenceremove filter."""
    if not os.path.exists(FFMPEG_BIN) or not os.path.exists(file_path):
        return file_path
    
    tmp_path = file_path + ".trimmed" + os.path.splitext(file_path)[1]
    filter_expr = (
        f"silenceremove=start_periods=1:start_duration=0.06:start_threshold={threshold_db}dB:detection=peak,"
        f"areverse,"
        f"silenceremove=start_periods=1:start_duration=0.06:start_threshold={threshold_db}dB:detection=peak,"
        f"areverse"
    )
    
    ext = os.path.splitext(file_path)[1].lower()
    codec_args = ["-c:a", "libmp3lame", "-b:a", "320k"] if ext == ".mp3" else ["-c:a", "pcm_s16le"]
    
    cmd = [
        FFMPEG_BIN,
        "-y",
        "-i", file_path,
        "-af", filter_expr
    ] + codec_args + [tmp_path]
    
    try:
        res = subprocess.run(cmd, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, timeout=120)
        if res.returncode == 0 and os.path.exists(tmp_path) and os.path.getsize(tmp_path) > 1000:
            os.replace(tmp_path, file_path)
    except Exception:
        if os.path.exists(tmp_path):
            try: os.remove(tmp_path)
            except: pass

def process_demucs(job_id, audio_path, mode, output_format, quality="max", trim_silence=True, song_title=""):
    jobs[job_id]["status"] = "processing"
    jobs[job_id]["progress"] = "Inicializando Demucs v4..."
    jobs[job_id]["logs"].append("Inicializando motor Demucs...")
    
    job_out_dir = os.path.join(SEPARATED_DIR, job_id)
    os.makedirs(job_out_dir, exist_ok=True)
    
    cmd = [
        DEMUCS_BIN,
        "-n", "htdemucs",
        "-o", job_out_dir,
        "--clip-mode", "rescale"
    ]
    
    if quality == "ultra":
        cmd.extend(["--shifts", "2", "--overlap", "0.25"])
        jobs[job_id]["logs"].append("Modo Ultra Calidad: Shifts=2, Overlap=0.25")
    elif quality == "max":
        cmd.extend(["--shifts", "1", "--overlap", "0.25"])
        jobs[job_id]["logs"].append("Modo Calidad Alta: Shifts=1, Overlap=0.25")
    else:
        cmd.extend(["--shifts", "0", "--overlap", "0.25"])
        
    if output_format == "mp3":
        cmd.append("--mp3")
        cmd.extend(["--mp3-bitrate", "320", "--mp3-preset", "2"])
    elif output_format == "wav":
        cmd.append("--float32")
    
    if mode == "vocals":
        cmd.extend(["--two-stems", "vocals"])
    elif mode == "drums":
        cmd.extend(["--two-stems", "drums"])
    elif mode == "bass":
        cmd.extend(["--two-stems", "bass"])

    cmd.append(audio_path)
    
    try:
        proc = subprocess.Popen(
            cmd,
            stdout=subprocess.PIPE,
            stderr=subprocess.STDOUT,
            text=True,
            env=os.environ
        )
        
        for line in iter(proc.stdout.readline, ''):
            if line:
                line_clean = line.strip()
                if line_clean:
                    jobs[job_id]["logs"].append(line_clean)
                    jobs[job_id]["progress"] = line_clean
        
        proc.wait()
        
        if proc.returncode == 0:
            raw_files = []
            for root, dirs, files in os.walk(job_out_dir):
                for f in files:
                    if f.lower().endswith((".mp3", ".wav")):
                        raw_files.append(os.path.join(root, f))

            renamed_files = []
            for fpath in raw_files:
                fname = os.path.basename(fpath)
                f_lower = fname.lower()
                ext = os.path.splitext(fname)[1]
                
                if "vocal" in f_lower:
                    stem_key = "vocals"
                    tag = "VOCAL"
                    display_title = f"{song_title} - Vocales"
                    new_name = f"{song_title} - Vocales{ext}"
                elif "no_vocals" in f_lower or "other" in f_lower:
                    stem_key = "instrumental"
                    tag = "INSTRUMENTAL"
                    display_title = f"{song_title} - Instrumental"
                    new_name = f"{song_title} - Instrumental{ext}"
                elif "drum" in f_lower:
                    stem_key = "drums"
                    tag = "BATERÍA"
                    display_title = f"{song_title} - Batería"
                    new_name = f"{song_title} - Bateria{ext}"
                elif "bass" in f_lower:
                    stem_key = "bass"
                    tag = "BAJO"
                    display_title = f"{song_title} - Bajo"
                    new_name = f"{song_title} - Bajo{ext}"
                else:
                    stem_key = os.path.splitext(fname)[0]
                    tag = "PISTA"
                    display_title = f"{song_title} - {stem_key}"
                    new_name = f"{song_title} - {stem_key}{ext}"
                    
                target_path = os.path.join(job_out_dir, new_name)
                if fpath != target_path:
                    shutil.move(fpath, target_path)
                renamed_files.append((target_path, stem_key, display_title, tag))

            # Clean empty directories
            for item in os.listdir(job_out_dir):
                p = os.path.join(job_out_dir, item)
                if os.path.isdir(p):
                    shutil.rmtree(p, ignore_errors=True)

            if trim_silence and renamed_files:
                jobs[job_id]["progress"] = "Recortando silencios (-45dB)..."
                jobs[job_id]["logs"].append("Recortando silencios con FFmpeg en inicio y fin...")
                for fpath, _, _, _ in renamed_files:
                    trim_silence_ffmpeg(fpath, threshold_db=-45)

            stems = {}
            for fpath, key, title, tag in renamed_files:
                final_fname = os.path.basename(fpath)
                stems[key] = {
                    "title": title,
                    "tag": tag,
                    "filename": final_fname,
                    "url": f"/separated/{urllib.parse.quote(job_id)}/{urllib.parse.quote(final_fname)}"
                }
            
            jobs[job_id]["status"] = "completed"
            jobs[job_id]["progress"] = "Separación finalizada"
            jobs[job_id]["logs"].append("Pistas listas en: " + job_out_dir)
            jobs[job_id]["stems"] = stems
            jobs[job_id]["folder_path"] = job_out_dir
        else:
            jobs[job_id]["status"] = "failed"
            jobs[job_id]["progress"] = f"Error Demucs (código {proc.returncode})"
            
    except Exception as e:
        jobs[job_id]["status"] = "failed"
        jobs[job_id]["progress"] = f"Error: {str(e)}"
        jobs[job_id]["logs"].append(f"Excepción: {str(e)}")

def process_roformer(job_id, audio_path, output_format, trim_silence=True, song_title=""):
    jobs[job_id]["status"] = "processing"
    jobs[job_id]["progress"] = "Inicializando BS-RoFormer (ViperX SDR 12.97)..."
    jobs[job_id]["logs"].append("Cargando arquitectura BS-RoFormer desde models/...")
    
    job_out_dir = os.path.join(SEPARATED_DIR, job_id)
    os.makedirs(job_out_dir, exist_ok=True)
    
    model_name = "model_bs_roformer_ep_317_sdr_12.9755.ckpt"
    out_fmt = "MP3" if output_format.lower() == "mp3" else "WAV"
    
    cmd = [
        AUDIO_SEP_BIN,
        "-m", model_name,
        "--model_file_dir", MODELS_DIR,
        "--output_format", out_fmt,
        "--output_dir", job_out_dir,
        audio_path
    ]
    
    try:
        proc = subprocess.Popen(
            cmd,
            stdout=subprocess.PIPE,
            stderr=subprocess.STDOUT,
            text=True,
            env=os.environ
        )
        
        for line in iter(proc.stdout.readline, ''):
            if line:
                line_clean = line.strip()
                if line_clean:
                    jobs[job_id]["logs"].append(line_clean)
                    if "Inference" in line_clean or "Separating" in line_clean or "%" in line_clean:
                        jobs[job_id]["progress"] = line_clean
        
        proc.wait()
        
        if proc.returncode == 0:
            raw_files = []
            for f in os.listdir(job_out_dir):
                if f.lower().endswith((".mp3", ".wav")):
                    raw_files.append(os.path.join(job_out_dir, f))

            renamed_files = []
            for fpath in raw_files:
                fname = os.path.basename(fpath)
                f_lower = fname.lower()
                ext = os.path.splitext(fname)[1]
                
                if "vocal" in f_lower:
                    stem_key = "vocals"
                    tag = "VOCAL"
                    display_title = f"{song_title} - Vocales"
                    new_name = f"{song_title} - Vocales{ext}"
                elif "instrumental" in f_lower or "inst" in f_lower or "no_vocals" in f_lower:
                    stem_key = "instrumental"
                    tag = "INSTRUMENTAL"
                    display_title = f"{song_title} - Instrumental"
                    new_name = f"{song_title} - Instrumental{ext}"
                else:
                    stem_key = os.path.splitext(fname)[0]
                    tag = "PISTA"
                    display_title = f"{song_title} - {stem_key}"
                    new_name = f"{song_title} - {stem_key}{ext}"

                target_path = os.path.join(job_out_dir, new_name)
                if fpath != target_path:
                    shutil.move(fpath, target_path)
                renamed_files.append((target_path, stem_key, display_title, tag))

            if trim_silence and renamed_files:
                jobs[job_id]["progress"] = "Recortando silencios (-45dB)..."
                jobs[job_id]["logs"].append("Recortando silencios con FFmpeg silenceremove (-45dB)...")
                for fpath, _, _, _ in renamed_files:
                    trim_silence_ffmpeg(fpath, threshold_db=-45)

            stems = {}
            for fpath, key, title, tag in renamed_files:
                final_fname = os.path.basename(fpath)
                stems[key] = {
                    "title": title,
                    "tag": tag,
                    "filename": final_fname,
                    "url": f"/separated/{urllib.parse.quote(job_id)}/{urllib.parse.quote(final_fname)}"
                }
            
            jobs[job_id]["status"] = "completed"
            jobs[job_id]["progress"] = "Separación BS-RoFormer completada"
            jobs[job_id]["logs"].append("Separación finalizada. Archivos listos en: " + job_out_dir)
            jobs[job_id]["stems"] = stems
            jobs[job_id]["folder_path"] = job_out_dir
        else:
            jobs[job_id]["status"] = "failed"
            jobs[job_id]["progress"] = f"Error en RoFormer (código {proc.returncode})"
            
    except Exception as e:
        jobs[job_id]["status"] = "failed"
        jobs[job_id]["progress"] = f"Error: {str(e)}"
        jobs[job_id]["logs"].append(f"Excepción: {str(e)}")

def process_youtube_and_separate(job_id, url, engine, mode, output_format, quality, trim_silence, song_title):
    jobs[job_id]["status"] = "processing"
    jobs[job_id]["progress"] = "Descargando audio original de YouTube en máxima fidelidad..."
    jobs[job_id]["logs"].append("Conectando con YouTube a través de yt-dlp (máxima calidad de audio sin recodificar)...")
    
    out_tmpl = os.path.join(UPLOADS_DIR, f"{job_id}.%(ext)s")
    target_wav = os.path.join(UPLOADS_DIR, f"{job_id}.wav")
    
    ffmpeg_loc = os.path.dirname(FFMPEG_BIN) if (FFMPEG_BIN and os.path.exists(FFMPEG_BIN)) else (BIN_DIR if os.path.exists(BIN_DIR) else None)

    cmd = [YT_DLP_BIN]
    if ffmpeg_loc:
        cmd.extend(["--ffmpeg-location", ffmpeg_loc])
    cmd.extend([
        "--extractor-args", "youtube:player_client=android,web,mweb",
        "--retries", "10",
        "--fragment-retries", "10",
        "--no-playlist",
        "-x",
        "--audio-format", "wav",
        "--audio-quality", "0",
        "-o", out_tmpl,
        url
    ])
    
    try:
        proc = subprocess.Popen(
            cmd,
            stdout=subprocess.PIPE,
            stderr=subprocess.STDOUT,
            text=True,
            env=os.environ
        )
        
        for line in iter(proc.stdout.readline, ''):
            if line:
                clean = line.strip()
                if clean:
                    jobs[job_id]["logs"].append(clean)
                    if "[download]" in clean or "[ExtractAudio]" in clean:
                        jobs[job_id]["progress"] = clean
                        
        proc.wait()
        
        if not os.path.exists(target_wav):
            candidates = [f for f in os.listdir(UPLOADS_DIR) if f.startswith(job_id) and f.endswith(".wav")]
            if candidates:
                target_wav = os.path.join(UPLOADS_DIR, candidates[0])

        if not os.path.exists(target_wav):
            last_err = jobs[job_id]["logs"][-1] if jobs[job_id]["logs"] else f"código {proc.returncode}"
            jobs[job_id]["status"] = "failed"
            jobs[job_id]["progress"] = f"Error descargando audio de YouTube: {last_err}"
            return
            
        jobs[job_id]["logs"].append("Descarga de audio en formato WAV completada sin pérdida. Iniciando separación neuronal...")
        
        if engine == "roformer":
            process_roformer(job_id, target_wav, output_format, trim_silence, song_title)
        else:
            process_demucs(job_id, target_wav, mode, output_format, quality, trim_silence, song_title)
            
    except Exception as e:
        jobs[job_id]["status"] = "failed"
        jobs[job_id]["progress"] = f"Error en descarga YouTube: {str(e)}"
        jobs[job_id]["logs"].append(f"Excepción: {str(e)}")

def parse_multipart_request(headers, rfile):
    content_type = headers.get('Content-Type', '')
    content_length = int(headers.get('Content-Length', 0))
    body = rfile.read(content_length)
    msg_bytes = f"Content-Type: {content_type}\r\n\r\n".encode() + body
    msg = email.message_from_bytes(msg_bytes)
    fields = {}
    files = {}
    if msg.is_multipart():
        for part in msg.get_payload():
            cd = str(part.get('Content-Disposition') or '')
            name = part.get_param('name', header='content-disposition')
            filename = part.get_filename()
            if not name:
                name_m = re.search(r'name="([^"]+)"', cd)
                if name_m:
                    name = name_m.group(1)
            if not filename:
                fname_m = re.search(r'filename="([^"]+)"', cd)
                if fname_m:
                    filename = fname_m.group(1)
            if name:
                if filename:
                    files[name] = {'filename': filename, 'data': part.get_payload(decode=True)}
                else:
                    payload = part.get_payload(decode=True)
                    if isinstance(payload, bytes):
                        payload = payload.decode(errors='ignore')
                    fields[name] = payload
    return fields, files

class AudioSeparatorHandler(SimpleHTTPRequestHandler):
    def __init__(self, *args, **kwargs):
        super().__init__(*args, directory=BASE_DIR, **kwargs)

    def translate_path(self, path):
        clean_path = urllib.parse.unquote(path.split('?', 1)[0].split('#', 1)[0])
        if clean_path.startswith('/separated/'):
            rel = clean_path[len('/separated/'):].lstrip('/')
            full_path = os.path.normpath(os.path.join(SEPARATED_DIR, rel))
            if full_path.startswith(os.path.normpath(SEPARATED_DIR)):
                return full_path
        return super().translate_path(path)

    def do_HEAD(self):
        parsed = urllib.parse.urlparse(self.path)
        if parsed.path == "/" or parsed.path == "/index.html":
            self.send_response(302)
            self.send_header('Location', '/roformer.html')
            self.end_headers()
            return
        super().do_HEAD()

    def do_GET(self):
        parsed = urllib.parse.urlparse(self.path)
        
        # Redirigir por defecto al estudio principal BS-RoFormer
        if parsed.path == "/" or parsed.path == "/index.html":
            self.send_response(302)
            self.send_header('Location', '/roformer.html')
            self.end_headers()
            return

        if parsed.path == "/api/converted-list":
            import time
            results = []
            if os.path.exists(SEPARATED_DIR):
                for folder in sorted(os.listdir(SEPARATED_DIR)):
                    folder_path = os.path.join(SEPARATED_DIR, folder)
                    if os.path.isdir(folder_path) and not folder.startswith('.'):
                        mtime = os.path.getmtime(folder_path)
                        song_title = folder
                        if song_title.startswith("job_"):
                            song_title = song_title[4:]
                        song_title = song_title.replace("_", " ")
                        
                        stems = []
                        total_bytes = 0
                        for f in sorted(os.listdir(folder_path)):
                            if f.lower().endswith(('.wav', '.mp3', '.flac', '.m4a')):
                                fp = os.path.join(folder_path, f)
                                sz = os.path.getsize(fp)
                                total_bytes += sz
                                is_vocal = "vocal" in f.lower()
                                is_inst = "instrumental" in f.lower() or "inst" in f.lower() or "no_vocals" in f.lower()
                                tag = "VOCAL" if is_vocal else ("INSTRUMENTAL" if is_inst else "PISTA")
                                stems.append({
                                    "filename": f,
                                    "tag": tag,
                                    "size": f"{sz / (1024*1024):.1f} MB",
                                    "url": f"/separated/{urllib.parse.quote(folder)}/{urllib.parse.quote(f)}"
                                })
                        if stems:
                            results.append({
                                "job_id": folder,
                                "song_title": song_title,
                                "mtime": mtime,
                                "date_str": time.strftime("%Y-%m-%d %H:%M", time.localtime(mtime)),
                                "total_size": f"{total_bytes / (1024*1024):.1f} MB",
                                "stems": stems
                            })
            results.sort(key=lambda x: x["mtime"], reverse=True)
            self.send_response(200)
            self.send_header("Content-Type", "application/json; charset=utf-8")
            self.end_headers()
            self.wfile.write(json.dumps(results).encode())
            return
        
        if parsed.path == "/api/open-folder":
            query = urllib.parse.parse_qs(parsed.query)
            job_id = query.get("job_id", [""])[0]
            target_dir = os.path.join(SEPARATED_DIR, job_id) if job_id else SEPARATED_DIR
            if not os.path.exists(target_dir):
                target_dir = SEPARATED_DIR
            
            try:
                subprocess.Popen(["open", target_dir])
                self.send_response(200)
                self.send_header("Content-Type", "application/json")
                self.end_headers()
                self.wfile.write(b'{"ok": true}')
            except Exception as e:
                self.send_response(500)
                self.end_headers()
                self.wfile.write(json.dumps({"error": str(e)}).encode())
            return

        if parsed.path == "/api/existing-audios":
            files = []
            if os.path.exists(SONGS_DIR):
                for f in sorted(os.listdir(SONGS_DIR)):
                    if f in ("Convertidos", "SeparadorStudio") or f.startswith('.'):
                        continue
                    if f.lower().endswith(('.mp3', '.wav', '.m4a', '.flac', '.mp3.mpeg', '.ogg')):
                        p = os.path.join(SONGS_DIR, f)
                        if os.path.isfile(p):
                            sz = os.path.getsize(p) / (1024 * 1024)
                            files.append({
                                "filename": f,
                                "path": p,
                                "size": f"{sz:.2f} MB",
                                "title": get_clean_song_title(f)
                            })
            self.send_response(200)
            self.send_header("Content-Type", "application/json; charset=utf-8")
            self.end_headers()
            self.wfile.write(json.dumps(files).encode())
            return

        if parsed.path.startswith("/api/job-status"):
            query = urllib.parse.parse_qs(parsed.query)
            job_id = query.get("job_id", [""])[0]
            data = jobs.get(job_id, {"status": "not_found"})
            self.send_response(200)
            self.send_header("Content-Type", "application/json; charset=utf-8")
            self.end_headers()
            self.wfile.write(json.dumps(data).encode())
            return

        # Direct file download with attachment header
        query = urllib.parse.parse_qs(parsed.query)
        if query.get("download", ["0"])[0] == "1" or parsed.path.startswith('/separated/'):
            if parsed.path.startswith('/separated/'):
                rel = urllib.parse.unquote(parsed.path[len('/separated/'):].lstrip('/'))
                full_file = os.path.normpath(os.path.join(SEPARATED_DIR, rel))
            elif parsed.path.startswith('/uploads/'):
                rel = urllib.parse.unquote(parsed.path[len('/uploads/'):].lstrip('/'))
                full_file = os.path.normpath(os.path.join(UPLOADS_DIR, rel))
            else:
                rel_file = urllib.parse.unquote(parsed.path.lstrip("/"))
                full_file = os.path.normpath(os.path.join(BASE_DIR, rel_file))
                
            # If path didn't match directly due to special characters, search directory
            if not os.path.exists(full_file):
                folder = os.path.dirname(full_file)
                target_stem = os.path.basename(full_file).lower()
                if os.path.exists(folder) and os.path.isdir(folder):
                    files_in_dir = os.listdir(folder)
                    for f in files_in_dir:
                        f_low = f.lower()
                        if ("instrumental" in target_stem and "instrumental" in f_low) or \
                           ("vocal" in target_stem and "vocal" in f_low):
                            full_file = os.path.join(folder, f)
                            break
                    if (not os.path.exists(full_file) or not os.path.isfile(full_file)) and files_in_dir:
                        for f in files_in_dir:
                            candidate = os.path.join(folder, f)
                            if os.path.isfile(candidate) and f.lower().endswith(('.wav', '.mp3')):
                                full_file = candidate
                                break

            if os.path.exists(full_file) and os.path.isfile(full_file):
                filename = os.path.basename(full_file)
                ext = os.path.splitext(filename)[1].lower()
                mime = "audio/wav" if ext == ".wav" else ("audio/mpeg" if ext == ".mp3" else "application/octet-stream")
                filesize = os.path.getsize(full_file)
                
                # RFC 6266 safe ASCII filename for HTTP headers (avoids latin-1 crash)
                ascii_filename = re.sub(r'[^\w\s\-\.]', '', filename).strip()
                if not ascii_filename:
                    ascii_filename = f"audio{ext}"
                encoded_filename = urllib.parse.quote(filename, encoding='utf-8')
                
                self.send_response(200)
                self.send_header("Content-Type", mime)
                self.send_header("Content-Length", str(filesize))
                self.send_header("Content-Disposition", f'attachment; filename="{ascii_filename}"; filename*=UTF-8\'\'{encoded_filename}')
                self.send_header("Access-Control-Allow-Origin", "*")
                self.send_header("Cache-Control", "no-cache")
                self.end_headers()
                
                try:
                    with open(full_file, "rb") as f:
                        shutil.copyfileobj(f, self.wfile, length=64*1024)
                except (BrokenPipeError, ConnectionResetError):
                    pass
                return
            
        super().do_GET()

    def do_POST(self):
        parsed = urllib.parse.urlparse(self.path)

        if parsed.path == "/api/delete-job":
            content_length = int(self.headers.get('Content-Length', 0))
            body = self.rfile.read(content_length)
            params = json.loads(body.decode())
            job_id = params.get("job_id", "").strip()
            
            if not job_id:
                self.send_response(400)
                self.end_headers()
                self.wfile.write(b'{"error": "job_id requerido"}')
                return
                
            target_dir = os.path.normpath(os.path.join(SEPARATED_DIR, job_id))
            if target_dir.startswith(os.path.normpath(SEPARATED_DIR)) and os.path.exists(target_dir) and os.path.isdir(target_dir):
                try:
                    shutil.rmtree(target_dir)
                    if job_id in jobs:
                        del jobs[job_id]
                    self.send_response(200)
                    self.send_header("Content-Type", "application/json")
                    self.end_headers()
                    self.wfile.write(b'{"ok": true}')
                    return
                except Exception as e:
                    self.send_response(500)
                    self.end_headers()
                    self.wfile.write(json.dumps({"error": str(e)}).encode())
                    return
            else:
                self.send_response(404)
                self.end_headers()
                self.wfile.write(b'{"error": "Carpeta no encontrada"}')
                return

        if parsed.path == "/api/download-youtube-only":
            content_length = int(self.headers.get('Content-Length', 0))
            body = self.rfile.read(content_length)
            params = json.loads(body.decode())
            url = params.get("url", "").strip()
            fmt = params.get("format", "mp3").lower()
            
            if not url:
                self.send_response(400)
                self.end_headers()
                self.wfile.write(b'{"error": "URL requerida"}')
                return
            
            try:
                yt_title = get_youtube_title(url) or "Audio_YouTube"
                clean_title = get_clean_song_title(yt_title)
                out_ext = "wav" if fmt == "wav" else "mp3"
                final_filename = f"{clean_title}.{out_ext}"
                out_path = os.path.join(UPLOADS_DIR, final_filename)
                
                ffmpeg_loc = os.path.dirname(FFMPEG_BIN) if (FFMPEG_BIN and os.path.exists(FFMPEG_BIN)) else (BIN_DIR if os.path.exists(BIN_DIR) else None)
                cmd = [YT_DLP_BIN]
                if ffmpeg_loc:
                    cmd.extend(["--ffmpeg-location", ffmpeg_loc])
                cmd.extend([
                    "--extractor-args", "youtube:player_client=ios,android,web",
                    "--no-playlist",
                    "-x",
                    "--audio-format", out_ext,
                    "--audio-quality", "0",
                    "-o", os.path.join(UPLOADS_DIR, f"{clean_title}.%(ext)s"),
                    url
                ])
                res = subprocess.run(cmd, stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True, timeout=120)
                
                if not os.path.exists(out_path):
                    cand = [f for f in os.listdir(UPLOADS_DIR) if f.startswith(clean_title) and f.endswith(f".{out_ext}")]
                    if cand:
                        out_path = os.path.join(UPLOADS_DIR, cand[0])
                        final_filename = cand[0]
                
                if os.path.exists(out_path):
                    dl_url = f"/uploads/{urllib.parse.quote(final_filename)}?download=1"
                    self.send_response(200)
                    self.send_header("Content-Type", "application/json; charset=utf-8")
                    self.end_headers()
                    self.wfile.write(json.dumps({
                        "ok": True,
                        "title": clean_title,
                        "filename": final_filename,
                        "download_url": dl_url
                    }).encode())
                else:
                    self.send_response(500)
                    self.end_headers()
                    self.wfile.write(json.dumps({"error": f"No se pudo generar el archivo: {res.stderr[-250:]}"}).encode())
            except Exception as e:
                self.send_response(500)
                self.end_headers()
                self.wfile.write(json.dumps({"error": str(e)}).encode())
            return

        if parsed.path == "/api/youtube-separate":
            content_length = int(self.headers.get('Content-Length', 0))
            body = self.rfile.read(content_length)
            params = json.loads(body.decode())
            
            url = params.get("url", "").strip()
            engine = params.get("engine", "roformer")
            mode = params.get("mode", "4stems")
            output_format = params.get("format", "wav")
            quality = params.get("quality", "max")
            trim_silence = bool(params.get("trim_silence", True))
            
            if not url:
                self.send_response(400)
                self.end_headers()
                self.wfile.write(b'{"error": "URL requerida"}')
                return
            
            # Fetch real title from YouTube
            yt_title = get_youtube_title(url) or "Pista_YouTube"
            job_id, song_title = make_job_folder(yt_title)
            
            jobs[job_id] = {
                "id": job_id,
                "song_title": song_title,
                "status": "pending",
                "progress": "Iniciando descarga de YouTube...",
                "logs": [f"Enlace recibido: {url}", f"Título detectado: {song_title}"],
                "filename": yt_title,
                "stems": {},
                "folder_path": os.path.join(SEPARATED_DIR, job_id)
            }
            
            t = threading.Thread(
                target=process_youtube_and_separate,
                args=(job_id, url, engine, mode, output_format, quality, trim_silence, song_title),
                daemon=True
            )
            t.start()
            
            self.send_response(200)
            self.send_header("Content-Type", "application/json; charset=utf-8")
            self.end_headers()
            self.wfile.write(json.dumps({"job_id": job_id, "title": song_title}).encode())
            return

        if parsed.path == "/api/separate-existing":
            content_length = int(self.headers.get('Content-Length', 0))
            body = self.rfile.read(content_length)
            params = json.loads(body.decode())
            
            filename = params.get("filename")
            engine = params.get("engine", "demucs")
            mode = params.get("mode", "4stems")
            output_format = params.get("format", "mp3")
            quality = params.get("quality", "max")
            trim_silence = bool(params.get("trim_silence", True))
            
            src_path = os.path.join(SONGS_DIR, filename)
            if not os.path.exists(src_path):
                self.send_response(404)
                self.end_headers()
                self.wfile.write(b'{"error": "Archivo no encontrado"}')
                return
            
            job_id, song_title = make_job_folder(filename)
            jobs[job_id] = {
                "id": job_id,
                "song_title": song_title,
                "status": "pending",
                "progress": "En cola...",
                "logs": [],
                "filename": filename,
                "stems": {},
                "folder_path": os.path.join(SEPARATED_DIR, job_id)
            }
            
            if engine == "roformer":
                t = threading.Thread(
                    target=process_roformer,
                    args=(job_id, src_path, output_format, trim_silence, song_title),
                    daemon=True
                )
            else:
                t = threading.Thread(
                    target=process_demucs,
                    args=(job_id, src_path, mode, output_format, quality, trim_silence, song_title),
                    daemon=True
                )
            t.start()
            
            self.send_response(200)
            self.send_header("Content-Type", "application/json; charset=utf-8")
            self.end_headers()
            self.wfile.write(json.dumps({"job_id": job_id}).encode())
            return

        if parsed.path == "/api/upload-and-separate":
            fields, files = parse_multipart_request(self.headers, self.rfile)
            file_item = files.get('audio_file')
            engine = fields.get('engine', 'demucs')
            mode = fields.get('mode', '4stems')
            output_format = fields.get('format', 'mp3')
            quality = fields.get('quality', 'max')
            trim_silence = fields.get('trim_silence', 'true') == 'true'
            
            if file_item and file_item.get('filename') and file_item.get('data'):
                orig_filename = os.path.basename(file_item['filename'])
                job_id, song_title = make_job_folder(orig_filename)
                ext = os.path.splitext(orig_filename)[1].lower() or ".mp3"
                save_path = os.path.join(UPLOADS_DIR, f"{job_id}{ext}")
                
                with open(save_path, 'wb') as f:
                    f.write(file_item['data'])
                    
                jobs[job_id] = {
                    "id": job_id,
                    "song_title": song_title,
                    "status": "pending",
                    "progress": "En cola...",
                    "logs": [],
                    "filename": orig_filename,
                    "stems": {},
                    "folder_path": os.path.join(SEPARATED_DIR, job_id)
                }
                
                if engine == "roformer":
                    t = threading.Thread(
                        target=process_roformer,
                        args=(job_id, save_path, output_format, trim_silence, song_title),
                        daemon=True
                    )
                else:
                    t = threading.Thread(
                        target=process_demucs,
                        args=(job_id, save_path, mode, output_format, quality, trim_silence, song_title),
                        daemon=True
                    )
                t.start()
                
                self.send_response(200)
                self.send_header("Content-Type", "application/json; charset=utf-8")
                self.end_headers()
                self.wfile.write(json.dumps({"job_id": job_id}).encode())
                return
            else:
                self.send_response(400)
                self.end_headers()
                self.wfile.write(b'{"error": "No se subio archivo"}')
                return

        self.send_response(404)
        self.end_headers()

if __name__ == '__main__':
    HTTPServer.allow_reuse_address = True
    server_address = ('', PORT)
    httpd = HTTPServer(server_address, AudioSeparatorHandler)
    print(f"=====================================================")
    print(f"  Separador de Pistas Activo (con YouTube yt-dlp)")
    print(f"  - Demucs:   http://localhost:{PORT}/")
    print(f"  - RoFormer: http://localhost:{PORT}/roformer.html")
    print(f"  - Destino:  {SEPARATED_DIR}")
    print(f"=====================================================")
    httpd.serve_forever()
