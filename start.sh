#!/bin/bash
# ═══════════════════════════════════════════════
# SOP Assistant — Start Script
# ═══════════════════════════════════════════════
set -e

cd "$(dirname "$0")"

echo ""
echo "╔═══════════════════════════════════╗"
echo "║       SOP Assistant v1.0          ║"
echo "╚═══════════════════════════════════╝"
echo ""

# Check Python
if ! command -v python3 &>/dev/null; then
  echo "❌ Python 3 not found. Install Python 3.10+"
  exit 1
fi

# Install deps if needed
if ! python3 -c "import django" 2>/dev/null; then
  echo "📦 Installing dependencies…"
  pip install -r requirements.txt --break-system-packages -q
fi

# Ensure logs dir
mkdir -p logs media/sop_pdfs staticfiles

# Run migrations
echo "🗄  Running migrations…"
python3 manage.py migrate --run-syncdb -q 2>/dev/null || true

# Collect static
echo "🎨 Collecting static files…"
python3 manage.py collectstatic --noinput -q 2>/dev/null || true

# Check Ollama
echo ""
echo "🤖 Checking Ollama…"
if curl -sf http://127.0.0.1:11434/api/tags >/dev/null 2>&1; then
  MODEL="${OLLAMA_MODEL:-mistral}"
  echo "   ✅ Ollama running"
  # Pull model if not present
  if ! curl -sf http://127.0.0.1:11434/api/tags | grep -q "$MODEL"; then
    echo "   📥 Pulling model: $MODEL (this may take a while…)"
    ollama pull "$MODEL"
  else
    echo "   ✅ Model '$MODEL' ready"
  fi
else
  echo "   ⚠️  Ollama not running. Start it with: ollama serve"
  echo "   The app will still start but AI features won't work until Ollama is running."
fi

echo ""
echo "🚀 Starting SOP Assistant on http://127.0.0.1:8000"
echo "   Admin: http://127.0.0.1:8000/admin  (admin / admin123)"
echo "   Press Ctrl+C to stop"
echo ""

python3 manage.py runserver 0.0.0.0:8000
