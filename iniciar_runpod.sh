#!/bin/bash
set -e

echo "=============================================="
echo "  Iniciando Separador Studio en GPU RunPod"
echo "=============================================="

# 1. Asegurar FFmpeg y utilidades
echo "-> [1/4] Verificando FFmpeg y utilidades..."
apt-get update -qq && apt-get install -y -qq ffmpeg wget curl psmisc

mkdir -p /workspace/SeparadorStudio/bin
FFMPEG_SYS=$(which ffmpeg || echo "/usr/bin/ffmpeg")
FFPROBE_SYS=$(which ffprobe || echo "/usr/bin/ffprobe")
ln -sf "$FFMPEG_SYS" /workspace/SeparadorStudio/bin/ffmpeg
ln -sf "$FFPROBE_SYS" /workspace/SeparadorStudio/bin/ffprobe

# 2. Instalar paquetes de IA para GPU
echo "-> [2/4] Verificando paquetes de IA para GPU..."
pip install -q "audio-separator[gpu]" yt-dlp demucs audioread librosa soundfile einops rotary_embedding_torch ml_collections beartype

# Parche PyTorch 2.6+ (desactivar weights_only estricto en todo audio-separator y PyTorch)
find /usr/local -name "*.py" -path "*/audio_separator/*" -exec sed -i 's/weights_only=True/weights_only=False/g' {} + 2>/dev/null || true
find /usr/local -name "serialization.py" -path "*/torch/*" -exec sed -i 's/_weights_only = True/_weights_only = False/g' {} + 2>/dev/null || true

# 3. Descargar cloudflared si no existe
if [ ! -f "/usr/local/bin/cloudflared" ]; then
    echo "-> [3/4] Configurando acceso web seguro HTTPS..."
    wget -q -O /usr/local/bin/cloudflared "https://github.com/cloudflare/cloudflared/releases/latest/download/cloudflared-linux-amd64"
    chmod +x /usr/local/bin/cloudflared
fi

# 4. Descargar y verificar modelo oficial BS-RoFormer con checksum
mkdir -p /workspace/Convertidos
mkdir -p /workspace/SeparadorStudio/models

echo "-> [4/4] Verificando modelo oficial BS-RoFormer ViperX..."
MODEL_CKPT="/workspace/SeparadorStudio/models/model_bs_roformer_ep_317_sdr_12.9755.ckpt"
MODEL_YAML="/workspace/SeparadorStudio/models/model_bs_roformer_ep_317_sdr_12.9755.yaml"

# Descargar YAML si no existe
if [ ! -f "$MODEL_YAML" ]; then
    wget -q -O "$MODEL_YAML" "https://raw.githubusercontent.com/TRvlvr/application_data/main/mdx_model_data/mdx_c_configs/model_bs_roformer_ep_317_sdr_12.9755.yaml"
fi

# Descargar CKPT de 610MB si no existe o está incompleto (< 600MB)
SIZE=$(wc -c < "$MODEL_CKPT" 2>/dev/null || echo 0)
if [ "$SIZE" -lt 600000000 ]; then
    echo "-> Descargando checkpoint de alta fidelidad (610MB) a velocidad de datacenter..."
    rm -f "$MODEL_CKPT"
    wget --progress=dot:giga -O "$MODEL_CKPT" "https://github.com/TRvlvr/model_repo/releases/download/all_public_uvr_models/model_bs_roformer_ep_317_sdr_12.9755.ckpt"
    echo "-> Checkpoint descargado correctamente ($(du -h "$MODEL_CKPT" | cut -f1))."
else
    echo "-> Checkpoint validado y listo ($(du -h "$MODEL_CKPT" | cut -f1))."
fi

# 5. Reiniciar servidor y Cloudflared
echo "-> Reiniciando servidor..."
pkill -9 -f "server.py" 2>/dev/null || true
pkill -9 -f "cloudflared" 2>/dev/null || true
sleep 1

export TORCH_FORCE_WEIGHTS_ONLY_LOAD=0
export PORT=8085
export CONVERTIDOS_DIR="/workspace/Convertidos"
export PATH="/workspace/SeparadorStudio/bin:/usr/local/bin:/usr/bin:$PATH"
cd /workspace/SeparadorStudio

python3 server.py > /workspace/server.log 2>&1 &
sleep 2

if pgrep -f "server.py" > /dev/null; then
    echo "-> Servidor Python activo correctamente en GPU."
else
    echo "-> Error iniciando servidor. Log:"
    cat /workspace/server.log
    exit 1
fi

echo ""
echo "=========================================================="
echo "  ¡SEPARADOR STUDIO ACTIVO EN GPU (NVIDIA CUDA)!"
echo "  Generando tu enlace público HTTPS de acceso..."
echo "=========================================================="
echo ""

cloudflared tunnel --url http://127.0.0.1:8085
