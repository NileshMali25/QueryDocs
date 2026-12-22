# QueryDocs

QueryDocs is a local Retrieval-Augmented Generation (RAG) app for asking questions about PDF and TXT documents. It combines a Flask web app, a persistent Chroma vector store, and a chat interface with saved conversations.

## Features

- Upload PDF or TXT documents from the sidebar or chat composer (up to 25 MB).
- Ask questions grounded in the uploaded documents.
- View source document names and PDF page numbers with answers.
- Keep chat history across restarts in a local SQLite database.
- Delete conversations without deleting uploaded files or indexed documents.
- Keep uploaded originals unchanged; the app stores its own copy for indexing.

## Tech stack

- **Backend:** Python and Flask
- **Frontend:** HTML, CSS, and vanilla JavaScript
- **RAG orchestration and document processing:** LangChain
- **Document loaders:** `PyPDFLoader` and `TextLoader`
- **Text splitting:** `RecursiveCharacterTextSplitter`
- **Embeddings:** Hugging Face `sentence-transformers/all-MiniLM-L6-v2`
- **Vector store:** ChromaDB through `langchain-chroma`
- **Chat model:** Groq `openai/gpt-oss-120b`
- **Conversation storage:** SQLite

## RAG architecture

```text
PDF/TXT upload
      |
      v
Flask validates the file, stores an app-owned copy in uploads/, and queues an indexing job
      |
      v
Background indexer: PyPDFLoader or TextLoader
      |
      v
RecursiveCharacterTextSplitter (1,000-character chunks, 200 overlap)
      |
      v
Hugging Face embeddings
      |
      v
Persistent ChromaDB collection

The upload request returns after the job is queued. The browser polls for completion while
the background indexer extracts, splits, embeds, and stores the document.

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
Answer and source details saved to SQLite and shown in the UI
```

The prompt instructs the model to answer only from retrieved context and to say when the answer is not present. Retrieved PDF page numbers are included in source details where available.

Document indexing runs in a background thread so long embedding work does not hold the upload request open. The first upload can take longer while the embedding model is downloaded and initialized; larger documents take longer because each text chunk must be embedded. Upload job status is stored in the chat-history SQLite database.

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



## Render deployment

Configure the Render start command as:

```text
gunicorn web_app:app --bind 0.0.0.0:$PORT --workers 1 --timeout 300
```

Set `GROQ_API_KEY` in the Render environment. Keep one Gunicorn worker because the background indexer runs inside the web process. The app also reads `PORT` automatically when starting with `python web_app.py`.

## Local data

The app keeps runtime data in the project directory:

- `ChromaDB/` — persistent document vectors
- `uploads/` — app-owned uploaded document copies
- `chat_history.sqlite3` — conversations and messages

These are local runtime data, not source files, and are excluded by `.gitignore`. Deleting a conversation removes its messages but intentionally leaves uploaded copies and ChromaDB vectors untouched.

`main.py` is the separate terminal-based prototype. The browser UI and upload workflow are started with `web_app.py`.



For behavior changes, test the affected upload, retrieval, conversation, or UI flow. Pull requests should describe the change and include the checks performed; screenshots are helpful for UI updates.
