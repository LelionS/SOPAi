# ⚡ SOP Assistant

AI-powered SOP Q&A system using Ollama (100% offline). Upload PDFs, ask questions, get cited answers instantly.

## Quick Start

```bash
tar xf sop_assistant.tar.gz
cd sop_assistant
chmod +x setup.sh run.sh
./setup.sh    # installs everything, pulls Ollama models
./run.sh      # starts server
```

Open **http://localhost:8000**

## Requirements

- Python 3.10+
- Ollama installed (`curl -fsSL https://ollama.ai/install.sh | sh`)
- ~4GB RAM for llama3.2

## Configuration

Edit `.env` to change models:

```
OLLAMA_MODEL=llama3.2        # try mistral, phi3, gemma2
OLLAMA_EMBED_MODEL=nomic-embed-text
```

## How It Works

1. **Upload** a PDF SOP → extracted into overlapping 600-token chunks
2. **Each chunk** gets a vector embedding via `nomic-embed-text`
3. **Questions** are embedded and matched via cosine similarity
4. **Top matching chunks** are sent to llama3.2 as context (RAG)
5. **Answer includes references** — click any source to open the PDF at that page

## Speed Optimizations

- **File-based cache** for embeddings (24h TTL) and answers (10min TTL)  
- **Batch DB writes** during indexing  
- **Background threading** for PDF processing (no blocking)  
- **WhiteNoise** for compressed static file serving  
- Ollama temperature=0.1 for fast, deterministic answers  
- Fallback embedding if Ollama embed model unavailable  

## Admin

http://localhost:8000/admin — login: `admin` / `admin123`

## Folder Structure

```
sop_assistant/
├── sop_assistant/    Django project
├── sops/             App (models, views, engine)
├── templates/        HTML templates
├── static/           CSS + JS
├── media/sops/       Uploaded PDFs
├── db.sqlite3        Database
├── cache/            File cache
├── setup.sh          One-time setup
└── run.sh            Start server
```
# SOPAi
