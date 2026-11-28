#!/bin/bash
set -e

echo "=============================================="
echo "  Iniciando Instalación en GPU RunPod"
echo "=============================================="

# 1. Liberar puerto 8888 (usado por Jupyter) para nuestro servidor con proxy HTTP de RunPod
pkill -9 -f jupyter 2>/dev/null || true
fuser -k 8888/tcp 2>/dev/null || true
sleep 1

# 2. Instalar dependencias del sistema y Python
echo "-> Instalando ffmpeg y herramientas..."
apt-get update -qq && apt-get install -y -qq ffmpeg psmisc wget

echo "-> Instalando paquetes de IA para GPU (audio-separator y yt-dlp)..."
pip install -q "audio-separator[gpu]" yt-dlp demucs

# 3. Crear carpetas de trabajo
mkdir -p /workspace/Convertidos
mkdir -p /workspace/SeparadorStudio/models

# 4. Descargar modelo BS-RoFormer si no existe
MODEL_FILE="/workspace/SeparadorStudio/models/model_bs_roformer_ep_317_sdr_12.9755.ckpt"
YAML_FILE="/workspace/SeparadorStudio/models/model_bs_roformer_ep_317_sdr_12.9755.yaml"

if [ ! -f "$MODEL_FILE" ]; then
    echo "-> Descargando modelo BS-RoFormer ViperX (SDR 12.97)..."
    wget -q --show-progress -O "$MODEL_FILE" \
      "https://github.com/TRvlvr/model_repo/releases/download/all_public_uvr_models/model_bs_roformer_ep_317_sdr_12.9755.ckpt"
    wget -q -O "$YAML_FILE" \
      "https://raw.githubusercontent.com/TRvlvr/application_data/main/bs_roformer/model_bs_roformer_ep_317_sdr_12.9755.yaml"
fi

# 5. Iniciar servidor en puerto 8888
echo "=============================================="
echo "  ¡Servidor Listo en GPU!"
echo "  Abriendo en http://0.0.0.0:8888"
echo "  Haz clic en 'Port 8888' en tu panel de RunPod"
echo "=============================================="

export PORT=8888
export CONVERTIDOS_DIR="/workspace/Convertidos"
cd /workspace/SeparadorStudio
python3 server.py
