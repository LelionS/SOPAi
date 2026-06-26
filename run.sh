#!/usr/bin/env bash
# ═══════════════════════════════════════════════════════════
#  SOP Assistant — Start server
# ═══════════════════════════════════════════════════════════
SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
cd "$SCRIPT_DIR"

TEAL='\033[0;36m'; GREEN='\033[0;32m'; YELLOW='\033[1;33m'; NC='\033[0m'

if [ ! -d "venv" ]; then
  echo "Run ./setup.sh first"
  exit 1
fi

source venv/bin/activate

echo ""
echo -e "${TEAL}⚡ SOP Assistant${NC}"
echo "════════════════"

# Start Ollama if not running
if command -v ollama &>/dev/null; then
  if ! pgrep -x "ollama" > /dev/null; then
    echo -e "${YELLOW}Starting Ollama in background...${NC}"
    ollama serve &>/dev/null &
    OLLAMA_PID=$!
    sleep 2
    echo -e "${GREEN}Ollama started (PID $OLLAMA_PID)${NC}"
  else
    echo -e "${GREEN}Ollama already running${NC}"
  fi
fi

PORT=${PORT:-8000}
echo -e "${GREEN}Starting Django on http://0.0.0.0:$PORT${NC}"
echo "  Press Ctrl+C to stop"
echo ""

exec python manage.py runserver "0.0.0.0:$PORT"
