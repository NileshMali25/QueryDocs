# QueryDocs
live Demo-https://querydocs-6mce.onrender.com/

QueryDocs is a Retrieval-Augmented Generation (RAG) web app for asking questions about PDF and TXT documents. It combines a Flask web app, a persistent Chroma vector store, and a chat interface with saved conversations.

## Features

- Upload PDF or TXT documents from the sidebar or chat composer (up to 100 MB).
- Ask questions grounded in the uploaded documents.
- View source document names and PDF page numbers with answers.
- Keep chat history across restarts in a local SQLite database (WAL mode for concurrent access).
- Delete conversations without deleting uploaded files or indexed documents.
- Keep uploaded originals unchanged; the app stores its own copy for indexing.
- Low-memory ONNX Runtime embeddings (`all-MiniLM-L6-v2`) so the app runs within 512 MB free-tier hosting limits without requiring PyTorch.

## Tech stack

- **Backend:** Python, Flask, and Gunicorn
- **Frontend:** HTML, CSS, and vanilla JavaScript
- **RAG orchestration and text splitting:** LangChain (`langchain-core`, `langchain-text-splitters`)
- **Document parsing:** `pypdf` (with encrypted PDF handling) and multi-encoding TXT reader (`utf-8-sig`, `utf-8`, `cp1252`, `latin-1`)
- **Embeddings:** ChromaDB built-in `ONNXMiniLM_L6_V2` (`all-MiniLM-L6-v2`, 384-dim, PyTorch-free)
- **Vector store:** ChromaDB through `langchain-chroma`
- **Chat model:** Groq `openai/gpt-oss-120b` via `langchain-groq`
- **Conversation storage:** SQLite

## RAG architecture

```text
PDF/TXT upload
      |
      v
Flask validates the file, stores an app-owned copy in uploads/, and queues an indexing job
      |
      v
Background indexer: pypdf or TXT loader
      |
      v
RecursiveCharacterTextSplitter (1,000-character chunks, 200 overlap)
      |
      v
ONNX all-MiniLM-L6-v2 embeddings (batched for low memory usage)
      |
      v
Persistent ChromaDB collection

User question
      |
      v
MMR retrieval from ChromaDB (k=4, fetch_k=10, lambda_mult=0.5)
      |
      v
Context-only prompt with source labels
      |
      v
Groq chat model
      |
      v
Answer and source details saved atomically to SQLite and shown in the UI
```

The prompt instructs the model to answer only from retrieved context and to say when the answer is not present. Retrieved PDF page numbers are included in source details where available.

Document indexing runs in a background thread so long embedding work does not hold the upload request open. Upload job status is stored in SQLite, and the browser polls with retry and timeout handling.

## Run locally

Use Python 3.10 or newer.

```powershell
py -m venv .venv
.\.venv\Scripts\Activate.ps1
python -m pip install --upgrade pip
python -m pip install -r requirements.txt
```

Create a `.env` file in the project directory and add your Groq API key:

```text
GROQ_API_KEY=your_groq_api_key
```

Start the web app:

```powershell
python web_app.py
```

Open `http://127.0.0.1:5000` in your browser.

## Render deployment

This repository includes `render.yaml` and `Procfile` for one-step deployment on Render.

If configuring manually on Render:

- **Build command:**
  ```text
  pip install --upgrade pip && pip install -r requirements.txt && python -c "from chromadb.utils.embedding_functions import ONNXMiniLM_L6_V2; ONNXMiniLM_L6_V2()(['warmup'])"
  ```
- **Start command:**
  ```text
  gunicorn web_app:app --bind 0.0.0.0:$PORT --workers 1 --timeout 300
  ```
- **Health check path:** `/health`
- **Environment variable:** Set `GROQ_API_KEY` in the Render dashboard.
- Keep **one** Gunicorn worker because the background indexer runs inside the web process.

> Note: On Render's free tier, the filesystem is ephemeral, so uploaded files, ChromaDB vectors, and SQLite chat history reset on redeploy or spin-down restart. Attach a Render persistent disk if you want data to survive restarts.

## Local data

The app keeps runtime data in the project directory:

- `ChromaDB/` — persistent document vectors
- `uploads/` — app-owned uploaded document copies
- `chat_history.sqlite3` — conversations, messages, and upload job status

These are local runtime data, not source files, and are excluded by `.gitignore`.

`main.py` is the separate terminal-based prototype (unchanged). If you run `main.py` in a fresh environment, install `langchain`, `langchain-huggingface`, `sentence-transformers`, and `torch` in addition to `requirements.txt`.
