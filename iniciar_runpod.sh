#!/bin/bash
set -e

echo "=============================================="
echo "  Iniciando Separador Studio en GPU RunPod"
echo "=============================================="

# 1. Asegurar FFmpeg y herramientas en el sistema
echo "-> [1/4] Verificando FFmpeg y utilidades..."
apt-get update -qq && apt-get install -y -qq ffmpeg wget curl psmisc

# Crear carpeta bin con enlaces a ffmpeg para compatibilidad total
mkdir -p /workspace/SeparadorStudio/bin
FFMPEG_SYS=$(which ffmpeg || echo "/usr/bin/ffmpeg")
FFPROBE_SYS=$(which ffprobe || echo "/usr/bin/ffprobe")
ln -sf "$FFMPEG_SYS" /workspace/SeparadorStudio/bin/ffmpeg
ln -sf "$FFPROBE_SYS" /workspace/SeparadorStudio/bin/ffprobe

# 2. Instalar librerías de IA para GPU
echo "-> [2/4] Verificando paquetes de IA para GPU..."
pip install -q "audio-separator[gpu]" yt-dlp demucs audioread librosa soundfile einops rotary_embedding_torch ml_collections beartype

# 3. Descargar cloudflared si no existe
if [ ! -f "/usr/local/bin/cloudflared" ]; then
    echo "-> [3/4] Configurando acceso web seguro HTTPS..."
    wget -q -O /usr/local/bin/cloudflared "https://github.com/cloudflare/cloudflared/releases/latest/download/cloudflared-linux-amd64"
    chmod +x /usr/local/bin/cloudflared
fi

# 4. Carpetas y modelo BS-RoFormer
mkdir -p /workspace/Convertidos
mkdir -p /workspace/SeparadorStudio/models

MODEL_FILE="/workspace/SeparadorStudio/models/model_bs_roformer_ep_317_sdr_12.9755.ckpt"
if [ ! -f "$MODEL_FILE" ] || [ $(stat -c%s "$MODEL_FILE" 2>/dev/null || stat -f%z "$MODEL_FILE" 2>/dev/null || echo 0) -lt 500000000 ]; then
    echo "-> [4/4] Descargando modelo neuronal BS-RoFormer ViperX..."
    wget -q --show-progress -O "$MODEL_FILE" \
      "https://github.com/TRvlvr/model_repo/releases/download/all_public_uvr_models/model_bs_roformer_ep_317_sdr_12.9755.ckpt"
fi

# 5. MATAR cualquier proceso previo de Python y Cloudflared
echo "-> Reiniciando servidor..."
pkill -9 -f "server.py" 2>/dev/null || true
pkill -9 -f "cloudflared" 2>/dev/null || true
sleep 1

export TORCH_FORCE_WEIGHTS_ONLY_LOAD=0
export PORT=8085
export CONVERTIDOS_DIR="/workspace/Convertidos"
export PATH="/workspace/SeparadorStudio/bin:/usr/local/bin:/usr/bin:$PATH"
cd /workspace/SeparadorStudio

# Iniciar servidor y verificar que arrancó
python3 server.py > /workspace/server.log 2>&1 &
sleep 2

# Verificar si el servidor está corriendo
if pgrep -f "server.py" > /dev/null; then
    echo "-> Servidor Python activo correctamente."
else
    echo "-> Error iniciando servidor. Revisando log:"
    cat /workspace/server.log
    exit 1
fi

echo ""
echo "=========================================================="
echo "  ¡SEPARADOR STUDIO ACTIVO EN GPU!"
echo "  Generando tu enlace público HTTPS de acceso..."
echo "=========================================================="
echo ""

cloudflared tunnel --url http://127.0.0.1:8085
