#!/bin/bash
set -e

echo "=============================================="
echo "  Iniciando Separador Studio en GPU RunPod"
echo "=============================================="

# 1. Instalar dependencias del sistema y Python
echo "-> [1/4] Instalando FFmpeg y utilidades del sistema..."
apt-get update -qq && apt-get install -y -qq ffmpeg wget curl

echo "-> [2/4] Instalando librerías de IA para GPU (audio-separator y yt-dlp)..."
pip install -q "audio-separator[gpu]" yt-dlp demucs

# 2. Descargar cloudflared para túnel HTTPS público y seguro
if [ ! -f "/usr/local/bin/cloudflared" ]; then
    echo "-> [3/4] Configurando acceso web seguro HTTPS..."
    wget -q -O /usr/local/bin/cloudflared "https://github.com/cloudflare/cloudflared/releases/latest/download/cloudflared-linux-amd64"
    chmod +x /usr/local/bin/cloudflared
fi

# 3. Carpetas de trabajo
mkdir -p /workspace/Convertidos
mkdir -p /workspace/SeparadorStudio/models

# 4. Descargar modelo BS-RoFormer ViperX si no existe
MODEL_FILE="/workspace/SeparadorStudio/models/model_bs_roformer_ep_317_sdr_12.9755.ckpt"
YAML_FILE="/workspace/SeparadorStudio/models/model_bs_roformer_ep_317_sdr_12.9755.yaml"

if [ ! -f "$MODEL_FILE" ]; then
    echo "-> [4/4] Descargando modelo neuronal BS-RoFormer ViperX (SDR 12.97)..."
    wget -q --show-progress -O "$MODEL_FILE" \
      "https://github.com/TRvlvr/model_repo/releases/download/all_public_uvr_models/model_bs_roformer_ep_317_sdr_12.9755.ckpt"
    wget -q -O "$YAML_FILE" \
      "https://raw.githubusercontent.com/TRvlvr/application_data/main/bs_roformer/model_bs_roformer_ep_317_sdr_12.9755.yaml"
fi

# 5. Iniciar servidor SeparadorStudio
export PORT=8085
export CONVERTIDOS_DIR="/workspace/Convertidos"
cd /workspace/SeparadorStudio

# Matar instancia previa si existiera en 8085
kill -9 $(lsof -t -i:8085) 2>/dev/null || true

python3 server.py > /workspace/server.log 2>&1 &
sleep 2

echo ""
echo "=========================================================="
echo "  ¡SEPARADOR STUDIO ACTIVO EN GPU!"
echo "  Generando tu enlace público HTTPS de acceso..."
echo "=========================================================="
echo ""

# Cloudflare Tunnel crea un enlace HTTPS público directo y seguro
cloudflared tunnel --url http://127.0.0.1:8085
