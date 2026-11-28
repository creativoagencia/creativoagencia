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

# Parche de compatibilidad PyTorch 2.6+ (desactivar weights_only estricto para checkpoints complejos)
find /usr/local -name "mdxc_separator.py" -exec sed -i 's/torch.load(self.model_path, map_location/torch.load(self.model_path, weights_only=False, map_location/g' {} + 2>/dev/null || true

# 3. Descargar cloudflared si no existe
if [ ! -f "/usr/local/bin/cloudflared" ]; then
    echo "-> [3/4] Configurando acceso web seguro HTTPS..."
    wget -q -O /usr/local/bin/cloudflared "https://github.com/cloudflare/cloudflared/releases/latest/download/cloudflared-linux-amd64"
    chmod +x /usr/local/bin/cloudflared
fi

# 4. Carpetas y verificar integridad del modelo BS-RoFormer (609 MB)
mkdir -p /workspace/Convertidos
mkdir -p /workspace/SeparadorStudio/models

MODEL_FILE="/workspace/SeparadorStudio/models/model_bs_roformer_ep_317_sdr_12.9755.ckpt"
FILE_SIZE=0
if [ -f "$MODEL_FILE" ]; then
    FILE_SIZE=$(wc -c < "$MODEL_FILE" 2>/dev/null || echo 0)
fi

if [ "$FILE_SIZE" -lt 600000000 ]; then
    echo "-> [4/4] Descargando modelo neuronal BS-RoFormer ViperX completo (609 MB)..."
    rm -f "$MODEL_FILE"
    wget --show-progress -O "$MODEL_FILE" \
      "https://github.com/TRvlvr/model_repo/releases/download/all_public_uvr_models/model_bs_roformer_ep_317_sdr_12.9755.ckpt"
else
    echo "-> [4/4] Modelo BS-RoFormer verificado en disco ($(numfmt --to=iec-i --suffix=B $FILE_SIZE 2>/dev/null || echo "$FILE_SIZE bytes"))."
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
    echo "-> Servidor Python activo correctamente."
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
