import argparse
import gc
from functools import lru_cache
from pathlib import Path
from threading import Lock

from chromadb.utils import embedding_functions
from dotenv import load_dotenv
from langchain_chroma import Chroma
from langchain_core.documents import Document
from langchain_core.embeddings import Embeddings
from langchain_text_splitters import RecursiveCharacterTextSplitter
from pypdf import PdfReader


load_dotenv()

BASE_DIR = Path(__file__).resolve().parent
PERSIST_DIRECTORY = BASE_DIR / "ChromaDB"
DEFAULT_DOCUMENT = BASE_DIR / "documentLoaders" / "deeplearning.pdf"
INDEX_BATCH_SIZE = 4
_vectorstore_lock = Lock()


class ONNXMiniLMEmbeddings(Embeddings):
    """Lightweight all-MiniLM-L6-v2 embeddings powered by ONNX Runtime.

    Produces 384-dim normalized vectors compatible with
    sentence-transformers/all-MiniLM-L6-v2 without requiring PyTorch.
    """

    def __init__(self):
        self._function = embedding_functions.ONNXMiniLM_L6_V2()

    def embed_documents(self, texts: list[str]) -> list[list[float]]:
        if not texts:
            return []
        return [list(map(float, vector)) for vector in self._function(texts)]

    def embed_query(self, text: str) -> list[float]:
        return list(map(float, self._function([text])[0]))


@lru_cache(maxsize=1)
def get_embedding_model() -> Embeddings:
    return ONNXMiniLMEmbeddings()


@lru_cache(maxsize=1)
def _create_vectorstore() -> Chroma:
    PERSIST_DIRECTORY.mkdir(parents=True, exist_ok=True)
    return Chroma(
        persist_directory=str(PERSIST_DIRECTORY),
        embedding_function=get_embedding_model(),
    )


def get_vectorstore() -> Chroma:
    with _vectorstore_lock:
        return _create_vectorstore()


def _load_pdf_documents(file_path: Path, source: str) -> list[Document]:
    try:
        reader = PdfReader(str(file_path))
    except Exception as error:
        raise ValueError(f"Could not read the PDF file: {error}") from error

    if reader.is_encrypted:
        try:
            decrypted = reader.decrypt("")
        except Exception as error:
            raise ValueError(
                "This PDF is password-protected and cannot be indexed."
            ) from error
        if not decrypted:
            raise ValueError(
                "This PDF is password-protected and cannot be indexed."
            )

    documents: list[Document] = []
    for page_index, page in enumerate(reader.pages):
        try:
            text = (page.extract_text() or "").strip()
        except Exception:
            text = ""
        if text:
            documents.append(
                Document(
                    page_content=text,
                    metadata={"source": source, "page": page_index},
                )
            )
    return documents


def _load_text_documents(file_path: Path, source: str) -> list[Document]:
    raw_bytes = file_path.read_bytes()
    text = None
    for encoding in ("utf-8-sig", "utf-8", "cp1252", "latin-1"):
        try:
            text = raw_bytes.decode(encoding)
            break
        except UnicodeDecodeError:
            continue

    if text is None or not text.strip():
        return []
    return [Document(page_content=text, metadata={"source": source})]


def add_document(file_path, source_name=None) -> int:
    file_path = Path(file_path)
    if not file_path.is_file():
        raise FileNotFoundError("The selected document does not exist.")

    source = source_name or file_path.name
    extension = file_path.suffix.lower()
    if extension == ".pdf":
        documents = _load_pdf_documents(file_path, source)
    elif extension == ".txt":
        documents = _load_text_documents(file_path, source)
    else:
        raise ValueError("Only PDF and TXT files are supported.")

    if not documents:
        raise ValueError("No readable text was found in the selected document.")

    splitter = RecursiveCharacterTextSplitter(
        chunk_size=1000,
        chunk_overlap=200,
    )
    chunks = splitter.split_documents(documents)
    chunks = [chunk for chunk in chunks if chunk.page_content.strip()]
    if not chunks:
        raise ValueError("No readable text was found in the selected document.")

    del documents
    vectorstore = get_vectorstore()
    for start in range(0, len(chunks), INDEX_BATCH_SIZE):
        batch = chunks[start : start + INDEX_BATCH_SIZE]
        with _vectorstore_lock:
            vectorstore.add_documents(batch)

    total_chunks = len(chunks)
    del chunks
    gc.collect()
    return total_chunks


def main():
    parser = argparse.ArgumentParser(
        description="Add a PDF or TXT file to the RAG Chroma database."
    )
    parser.add_argument(
        "file",
        nargs="?",
        type=Path,
        default=DEFAULT_DOCUMENT,
        help="PDF or TXT file to index (defaults to the sample PDF).",
    )
    args = parser.parse_args()
    chunk_count = add_document(args.file)
    print(f"Added {chunk_count} chunks from {args.file.name} to ChromaDB.")


if __name__ == "__main__":
    main()
