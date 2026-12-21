import argparse
from functools import lru_cache
from pathlib import Path
from threading import Lock

from dotenv import load_dotenv
from langchain_chroma import Chroma
from langchain_community.document_loaders import PyPDFLoader, TextLoader
from langchain_huggingface import HuggingFaceEmbeddings
from langchain_text_splitters import RecursiveCharacterTextSplitter


load_dotenv()

BASE_DIR = Path(__file__).resolve().parent
PERSIST_DIRECTORY = BASE_DIR / "ChromaDB"
DEFAULT_DOCUMENT = BASE_DIR / "documentLoaders" / "deeplearning.pdf"
_vectorstore_lock = Lock()


@lru_cache(maxsize=1)
def get_embedding_model():
    return HuggingFaceEmbeddings(
        model_name="sentence-transformers/all-MiniLM-L6-v2"
    )


@lru_cache(maxsize=1)
def _create_vectorstore():
    return Chroma(
        persist_directory=str(PERSIST_DIRECTORY),
        embedding_function=get_embedding_model(),
    )


def get_vectorstore():
    with _vectorstore_lock:
        return _create_vectorstore()


def add_document(file_path, source_name=None):
    file_path = Path(file_path)
    if not file_path.is_file():
        raise FileNotFoundError("The selected document does not exist.")

    extension = file_path.suffix.lower()
    if extension == ".pdf":
        documents = PyPDFLoader(str(file_path)).load()
    elif extension == ".txt":
        documents = TextLoader(str(file_path), encoding="utf-8").load()
    else:
        raise ValueError("Only PDF and TXT files are supported.")

    source = source_name or file_path.name
    for document in documents:
        document.metadata["source"] = source

    splitter = RecursiveCharacterTextSplitter(
        chunk_size=1000,
        chunk_overlap=200,
    )
    chunks = splitter.split_documents(documents)
    if not chunks:
        raise ValueError("No readable text was found in the selected document.")

    get_vectorstore().add_documents(chunks)
    return len(chunks)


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