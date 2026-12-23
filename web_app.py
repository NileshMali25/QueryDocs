import gc
import json
import os
import sqlite3
import uuid
from concurrent.futures import ThreadPoolExecutor
from contextlib import contextmanager
from functools import lru_cache
from pathlib import Path

from dotenv import load_dotenv
from flask import Flask, jsonify, render_template, request
from langchain_core.prompts import ChatPromptTemplate
from langchain_groq import ChatGroq
from werkzeug.exceptions import HTTPException
from werkzeug.utils import secure_filename

from create_database import BASE_DIR, _vectorstore_lock, add_document, get_vectorstore


load_dotenv(BASE_DIR / ".env")

UPLOAD_DIRECTORY = BASE_DIR / "uploads"
CHAT_DATABASE = BASE_DIR / "chat_history.sqlite3"
ALLOWED_EXTENSIONS = {".pdf", ".txt"}
MAX_UPLOAD_SIZE = 100 * 1024 * 1024
NO_ANSWER = "I could not find the answer in the document."
MODEL_NAME = os.environ.get("GROQ_MODEL", "openai/gpt-oss-120b")

app = Flask(__name__)
app.config["MAX_CONTENT_LENGTH"] = MAX_UPLOAD_SIZE
UPLOAD_EXECUTOR = ThreadPoolExecutor(
    max_workers=1,
    thread_name_prefix="document-indexer",
)

PROMPT = ChatPromptTemplate.from_messages(
    [
        (
            "system",
            """You are a helpful AI assistant.

Use ONLY the provided context to answer the question.
If the answer is not present in the context, say:
"I could not find the answer in the document."
Do not add facts from outside the context.""",
        ),
        (
            "human",
            """Context:
{context}

Question:
{question}""",
        ),
    ]
)


class ConfigurationError(RuntimeError):
    """Raised when a required runtime setting such as GROQ_API_KEY is missing."""


@contextmanager
def database_connection():
    connection = sqlite3.connect(CHAT_DATABASE, timeout=30)
    connection.row_factory = sqlite3.Row
    connection.execute("PRAGMA foreign_keys = ON")
    connection.execute("PRAGMA busy_timeout = 30000")
    try:
        with connection:
            yield connection
    finally:
        connection.close()


def initialize_chat_database():
    CHAT_DATABASE.parent.mkdir(parents=True, exist_ok=True)
    with database_connection() as connection:
        connection.execute("PRAGMA journal_mode = WAL")
        connection.executescript(
            """
            CREATE TABLE IF NOT EXISTS conversations (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                title TEXT NOT NULL DEFAULT 'New chat',
                created_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP,
                updated_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP
            );

            CREATE TABLE IF NOT EXISTS messages (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                conversation_id INTEGER NOT NULL,
                role TEXT NOT NULL CHECK (role IN ('user', 'assistant')),
                content TEXT NOT NULL,
                sources TEXT NOT NULL DEFAULT '[]',
                created_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP,
                FOREIGN KEY (conversation_id)
                    REFERENCES conversations(id) ON DELETE CASCADE
            );

            CREATE TABLE IF NOT EXISTS upload_jobs (
                id TEXT PRIMARY KEY,
                conversation_id INTEGER,
                filename TEXT NOT NULL,
                file_path TEXT NOT NULL,
                status TEXT NOT NULL
                    CHECK (status IN ('queued', 'processing', 'completed', 'failed')),
                result_json TEXT,
                error TEXT,
                created_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP,
                FOREIGN KEY (conversation_id)
                    REFERENCES conversations(id) ON DELETE CASCADE
            );
            """
        )
        interrupted_jobs = connection.execute(
            """
            SELECT file_path FROM upload_jobs
            WHERE status IN ('queued', 'processing')
            """
        ).fetchall()
        connection.execute(
            """
            UPDATE upload_jobs
            SET status = 'failed',
                error = 'The server restarted before indexing finished. Please upload again.'
            WHERE status IN ('queued', 'processing')
            """
        )

    for job in interrupted_jobs:
        try:
            Path(job["file_path"]).unlink(missing_ok=True)
        except OSError:
            app.logger.exception(
                "Could not remove interrupted upload %s", job["file_path"]
            )


def _normalize_upload_filename(raw_filename: str) -> tuple[str | None, str | None]:
    original_name = Path(raw_filename).name
    extension = Path(original_name).suffix.lower()
    if extension not in ALLOWED_EXTENSIONS:
        return None, None

    cleaned = secure_filename(original_name)
    if not cleaned:
        return f"document{extension}", extension

    cleaned_path = Path(cleaned)
    if cleaned_path.suffix.lower() != extension:
        stem = cleaned_path.stem.strip("._-") or "document"
        if stem.lower() == extension.lstrip("."):
            stem = "document"
        cleaned = f"{stem}{extension}"
    return cleaned, extension


def _extract_response_text(content) -> str:
    if isinstance(content, str):
        return content
    if isinstance(content, list):
        parts = []
        for item in content:
            if isinstance(item, str):
                parts.append(item)
            elif isinstance(item, dict) and isinstance(item.get("text"), str):
                parts.append(item["text"])
        return "".join(parts).strip()
    return str(content or "")


@lru_cache(maxsize=1)
def _build_chat_model(api_key: str, model_name: str):
    return ChatGroq(
        model=model_name,
        api_key=api_key,
    )


def get_chat_model():
    api_key = (os.environ.get("GROQ_API_KEY") or "").strip()
    if not api_key:
        raise ConfigurationError(
            "GROQ_API_KEY is not configured on the server. Add it in your environment variables and redeploy."
        )
    return _build_chat_model(api_key, MODEL_NAME)


def get_source_details(document):
    source = str(document.metadata.get("source") or "Uploaded document")
    name = Path(source).name or source
    page_number = document.metadata.get("page")
    page = page_number + 1 if isinstance(page_number, int) else None
    return {"name": name, "page": page}


def answer_question(question):
    vectorstore = get_vectorstore()
    with _vectorstore_lock:
        if vectorstore._collection.count() == 0:
            return NO_ANSWER, []
        retriever = vectorstore.as_retriever(
            search_type="mmr",
            search_kwargs={"k": 4, "fetch_k": 10, "lambda_mult": 0.5},
        )
        documents = retriever.invoke(question)

    if not documents:
        return NO_ANSWER, []

    context_parts = []
    sources = []
    seen_sources = set()
    for document in documents:
        source = get_source_details(document)
        label = source["name"]
        if source["page"] is not None:
            label = f"{label}, page {source['page']}"
        context_parts.append(f"[Source: {label}]\n{document.page_content}")

        source_key = (source["name"], source["page"])
        if source_key not in seen_sources:
            seen_sources.add(source_key)
            sources.append(source)

    prompt = PROMPT.invoke(
        {
            "context": "\n\n".join(context_parts),
            "question": question,
        }
    )
    response = get_chat_model().invoke(prompt)
    return _extract_response_text(response.content) or NO_ANSWER, sources


def row_to_dict(row):
    return dict(row) if row is not None else None


def conversation_exists(connection, conversation_id: int) -> bool:
    row = connection.execute(
        "SELECT 1 FROM conversations WHERE id = ?",
        (conversation_id,),
    ).fetchone()
    return row is not None


def create_conversation():
    with database_connection() as connection:
        cursor = connection.execute(
            "INSERT INTO conversations (title) VALUES ('New chat')"
        )
        conversation = connection.execute(
            """
            SELECT id, title, created_at, updated_at
            FROM conversations WHERE id = ?
            """,
            (cursor.lastrowid,),
        ).fetchone()
    return row_to_dict(conversation)


def fail_upload_job(job_id, error):
    with database_connection() as connection:
        connection.execute(
            "UPDATE upload_jobs SET status = 'failed', error = ? WHERE id = ?",
            (error, job_id),
        )


def process_upload_job(job_id, stored_path, filename, conversation_id):
    indexed = False
    try:
        with database_connection() as connection:
            if conversation_id is not None and not conversation_exists(
                connection, conversation_id
            ):
                raise ValueError("Conversation was deleted before indexing started.")
            connection.execute(
                "UPDATE upload_jobs SET status = 'processing' WHERE id = ?",
                (job_id,),
            )

        chunk_count = add_document(stored_path, source_name=filename)
        indexed = True

        target_conversation_id = conversation_id
        if target_conversation_id is None:
            target_conversation_id = create_conversation()["id"]

        sources = [
            {"type": "attachment", "name": filename, "chunk_count": chunk_count}
        ]
        with database_connection() as connection:
            conversation = connection.execute(
                "SELECT title FROM conversations WHERE id = ?",
                (target_conversation_id,),
            ).fetchone()
            if conversation is None:
                raise ValueError("Conversation was deleted before indexing finished.")

            cursor = connection.execute(
                """
                INSERT INTO messages (conversation_id, role, content, sources)
                VALUES (?, 'user', ?, ?)
                """,
                (target_conversation_id, f"Uploaded {filename}", json.dumps(sources)),
            )
            if conversation["title"] == "New chat":
                connection.execute(
                    """
                    UPDATE conversations
                    SET title = ?, updated_at = CURRENT_TIMESTAMP
                    WHERE id = ?
                    """,
                    (filename[:48], target_conversation_id),
                )
            else:
                connection.execute(
                    """
                    UPDATE conversations
                    SET updated_at = CURRENT_TIMESTAMP
                    WHERE id = ?
                    """,
                    (target_conversation_id,),
                )
            message = connection.execute(
                """
                SELECT id, role, content, sources, created_at
                FROM messages WHERE id = ?
                """,
                (cursor.lastrowid,),
            ).fetchone()

            result = row_to_dict(message)
            result["sources"] = json.loads(result["sources"])
            connection.execute(
                """
                UPDATE upload_jobs
                SET status = 'completed',
                    conversation_id = ?,
                    result_json = ?,
                    error = NULL
                WHERE id = ?
                """,
                (
                    target_conversation_id,
                    json.dumps(
                        {
                            "filename": filename,
                            "chunk_count": chunk_count,
                            "conversation_id": target_conversation_id,
                            "message": result,
                        }
                    ),
                    job_id,
                ),
            )
    except ValueError as error:
        fail_upload_job(job_id, str(error))
    except Exception:
        app.logger.exception(
            "Document upload job %s failed while indexing %s", job_id, filename
        )
        fail_upload_job(
            job_id,
            "Document indexing failed. Check the service logs and try again.",
        )
    finally:
        if not indexed:
            try:
                stored_path.unlink(missing_ok=True)
            except OSError:
                app.logger.exception("Could not remove failed upload %s", stored_path)
        gc.collect()


def log_upload_job_exception(future):
    try:
        future.result()
    except Exception:
        app.logger.exception("Document upload background worker failed")


def parse_conversation_id(value) -> int | None:
    if isinstance(value, bool) or value is None:
        return None
    if isinstance(value, int):
        return value if value > 0 else None
    if isinstance(value, str):
        stripped = value.strip()
        if not stripped:
            return None
        try:
            parsed = int(stripped)
        except ValueError:
            return None
        return parsed if parsed > 0 else None
    return None


initialize_chat_database()


@app.get("/")
def home():
    return render_template("index.html")


@app.get("/health")
def health():
    return jsonify({"status": "ok"})


@app.get("/api/conversations")
def list_conversations():
    with database_connection() as connection:
        conversations = connection.execute(
            """
            SELECT id, title, created_at, updated_at
            FROM conversations
            ORDER BY updated_at DESC, id DESC
            """
        ).fetchall()
    return jsonify([row_to_dict(row) for row in conversations])


@app.post("/api/conversations")
def new_conversation():
    return jsonify(create_conversation()), 201


@app.delete("/api/conversations/<int:conversation_id>")
def delete_conversation(conversation_id):
    with database_connection() as connection:
        if not conversation_exists(connection, conversation_id):
            return jsonify({"error": "Conversation not found."}), 404

        connection.execute(
            "DELETE FROM messages WHERE conversation_id = ?",
            (conversation_id,),
        )
        connection.execute(
            "DELETE FROM conversations WHERE id = ?",
            (conversation_id,),
        )
    return jsonify({"deleted": True, "conversation_id": conversation_id})


@app.get("/api/conversations/<int:conversation_id>/messages")
def list_messages(conversation_id):
    with database_connection() as connection:
        if not conversation_exists(connection, conversation_id):
            return jsonify({"error": "Conversation not found."}), 404

        messages = connection.execute(
            """
            SELECT id, role, content, sources, created_at
            FROM messages
            WHERE conversation_id = ?
            ORDER BY id
            """,
            (conversation_id,),
        ).fetchall()

    result = []
    for message in messages:
        item = row_to_dict(message)
        item["sources"] = json.loads(item["sources"])
        result.append(item)
    return jsonify(result)


@app.post("/api/upload")
def upload_document():
    uploaded_file = request.files.get("file")
    if uploaded_file is None or not uploaded_file.filename:
        return jsonify({"error": "Choose a PDF or TXT file to upload."}), 400

    filename, extension = _normalize_upload_filename(uploaded_file.filename)
    if filename is None or extension is None:
        return jsonify({"error": "Only PDF and TXT files are supported."}), 400

    raw_conversation_id = (request.form.get("conversation_id") or "").strip()
    conversation_id = None
    if raw_conversation_id:
        conversation_id = parse_conversation_id(raw_conversation_id)
        if conversation_id is None:
            return jsonify({"error": "Select a valid conversation."}), 400

        with database_connection() as connection:
            if not conversation_exists(connection, conversation_id):
                return jsonify({"error": "Conversation not found."}), 404

    UPLOAD_DIRECTORY.mkdir(parents=True, exist_ok=True)
    stored_path = UPLOAD_DIRECTORY / f"{uuid.uuid4().hex}{extension}"
    uploaded_file.save(stored_path)
    if stored_path.stat().st_size == 0:
        stored_path.unlink(missing_ok=True)
        return jsonify({"error": "The uploaded file is empty."}), 400

    job_id = uuid.uuid4().hex

    try:
        with database_connection() as connection:
            connection.execute(
                """
                INSERT INTO upload_jobs (
                    id, conversation_id, filename, file_path, status
                )
                VALUES (?, ?, ?, ?, 'queued')
                """,
                (job_id, conversation_id, filename, str(stored_path)),
            )
    except sqlite3.Error:
        stored_path.unlink(missing_ok=True)
        raise

    try:
        future = UPLOAD_EXECUTOR.submit(
            process_upload_job, job_id, stored_path, filename, conversation_id
        )
    except RuntimeError:
        app.logger.exception("Could not queue document upload job %s", job_id)
        fail_upload_job(job_id, "Upload processing is unavailable. Please try again.")
        stored_path.unlink(missing_ok=True)
        return (
            jsonify({"error": "Upload processing is unavailable. Please try again."}),
            503,
        )

    future.add_done_callback(log_upload_job_exception)
    return jsonify({"job_id": job_id}), 202


@app.get("/api/uploads/<job_id>")
def get_upload_job_status(job_id):
    with database_connection() as connection:
        job = connection.execute(
            """
            SELECT status, result_json, error
            FROM upload_jobs WHERE id = ?
            """,
            (job_id,),
        ).fetchone()

    if job is None:
        return jsonify({"error": "Upload job not found."}), 404

    response = {"status": job["status"]}
    if job["status"] == "completed":
        response["result"] = json.loads(job["result_json"])
    elif job["status"] == "failed":
        response["error"] = job["error"]
    return jsonify(response)


@app.post("/api/chat")
def chat():
    payload = request.get_json(silent=True)
    if not isinstance(payload, dict):
        return jsonify({"error": "A JSON request body is required."}), 400

    question = payload.get("message")
    if not isinstance(question, str) or not question.strip():
        return jsonify({"error": "Enter a message before sending."}), 400

    question = question.strip()
    if len(question) > 4000:
        return jsonify({"error": "Messages must be 4,000 characters or fewer."}), 400

    conversation_id = parse_conversation_id(payload.get("conversation_id"))
    if conversation_id is None:
        return jsonify({"error": "Select a valid conversation."}), 400

    with database_connection() as connection:
        if not conversation_exists(connection, conversation_id):
            return jsonify({"error": "Conversation not found."}), 404

    try:
        answer, sources = answer_question(question)
    except ConfigurationError as error:
        return jsonify({"error": str(error)}), 503
    except Exception:
        app.logger.exception("Failed to generate answer for conversation %s", conversation_id)
        return (
            jsonify(
                {
                    "error": (
                        "Could not generate an answer right now. Verify GROQ_API_KEY "
                        "and check the server logs, then try again."
                    )
                }
            ),
            502,
        )

    with database_connection() as connection:
        conversation = connection.execute(
            "SELECT title FROM conversations WHERE id = ?",
            (conversation_id,),
        ).fetchone()
        if conversation is None:
            return jsonify({"error": "Conversation not found."}), 404

        connection.execute(
            """
            INSERT INTO messages (conversation_id, role, content)
            VALUES (?, 'user', ?)
            """,
            (conversation_id, question),
        )
        cursor = connection.execute(
            """
            INSERT INTO messages (conversation_id, role, content, sources)
            VALUES (?, 'assistant', ?, ?)
            """,
            (conversation_id, answer, json.dumps(sources)),
        )
        if conversation["title"] == "New chat":
            title = question[:48].strip()
            if len(question) > 48:
                title = f"{title}..."
            connection.execute(
                """
                UPDATE conversations
                SET title = ?, updated_at = CURRENT_TIMESTAMP
                WHERE id = ?
                """,
                (title, conversation_id),
            )
        else:
            connection.execute(
                """
                UPDATE conversations
                SET updated_at = CURRENT_TIMESTAMP
                WHERE id = ?
                """,
                (conversation_id,),
            )
        message = connection.execute(
            """
            SELECT id, role, content, sources, created_at
            FROM messages WHERE id = ?
            """,
            (cursor.lastrowid,),
        ).fetchone()

    result = row_to_dict(message)
    result["sources"] = json.loads(result["sources"])
    return jsonify({"message": result})


@app.errorhandler(413)
def upload_too_large(error):
    return jsonify({"error": "Files must be 100 MB or smaller."}), error.code


@app.errorhandler(HTTPException)
def handle_http_exception(error):
    if request.path.startswith("/api/"):
        return jsonify({"error": error.description or error.name}), error.code
    return error


@app.errorhandler(Exception)
def handle_unexpected_exception(error):
    app.logger.exception("Unhandled error on %s", request.path)
    if request.path.startswith("/api/"):
        return jsonify({"error": "An unexpected server error occurred."}), 500
    return "Internal Server Error", 500


if __name__ == "__main__":
    try:
        port = int(os.environ.get("PORT", "5000"))
    except ValueError:
        port = 5000
    app.run(host="0.0.0.0", port=port, debug=False)
