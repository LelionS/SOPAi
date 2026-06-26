#!/usr/bin/env bash
set -e
SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
cd "$SCRIPT_DIR"

GREEN='\033[0;32m'; TEAL='\033[0;36m'; YELLOW='\033[1;33m'; RED='\033[0;31m'; NC='\033[0m'
info()    { echo -e "${TEAL}[INFO]${NC} $1"; }
success() { echo -e "${GREEN}[OK]${NC}   $1"; }
warn()    { echo -e "${YELLOW}[WARN]${NC} $1"; }
error()   { echo -e "${RED}[ERR]${NC}  $1"; exit 1; }

echo ""
echo "⚡  SOP Assistant Setup"
echo "══════════════════════"

python3 --version &>/dev/null || error "Python 3 not found"
info "Python: $(python3 --version)"

if [ ! -d "venv" ]; then
  info "Creating virtual environment..."
  python3 -m venv venv
fi
source venv/bin/activate
success "Virtual environment active"

pip install --upgrade pip -q
info "Installing dependencies (may take a few minutes)..."
pip install -r requirements.txt -q
success "Dependencies installed"

mkdir -p media/sops static_root cache
success "Directories ready"

if [ ! -f ".env" ]; then
  cp .env.example .env
  info "Created .env — edit OLLAMA_MODEL if needed"
fi

info "Setting up database..."
python manage.py migrate --run-syncdb -q
success "Database ready"

info "Creating default admin user (admin / admin123)..."
python manage.py shell -c "
from django.contrib.auth.models import User
if not User.objects.filter(username='admin').exists():
    User.objects.create_superuser('admin','admin@sop.local','admin123')
    print('  Created: admin / admin123')
else:
    print('  Already exists')
" 2>/dev/null || true

info "Collecting static files..."
python manage.py collectstatic --noinput -v 0
success "Static files collected"

info "Checking Ollama..."
if command -v ollama &>/dev/null; then
  success "Ollama: $(ollama --version 2>/dev/null | head -1)"
  if ! ollama list 2>/dev/null | grep -q "llama3.2"; then
    warn "Pulling llama3.2 (this takes time)..."
    ollama pull llama3.2
  else
    success "llama3.2 ready"
  fi
  if ! ollama list 2>/dev/null | grep -q "nomic-embed-text"; then
    warn "Pulling nomic-embed-text (embeddings)..."
    ollama pull nomic-embed-text
  else
    success "nomic-embed-text ready"
  fi
else
  warn "Ollama CLI not in PATH — make sure 'ollama serve' is running"
fi

echo ""
echo -e "${GREEN}✅  Setup complete!${NC}"
echo ""
echo "  Start:     ./run.sh"
echo "  App:       http://localhost:8000"
echo "  Login:     admin / admin123  (or create account at /register/)"
echo "  Admin:     http://localhost:8000/admin"
echo ""
