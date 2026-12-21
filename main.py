from dotenv import load_dotenv
from pathlib import Path
from langchain_huggingface import HuggingFaceEmbeddings
from langchain_chroma import Chroma
from langchain.chat_models import init_chat_model
from langchain_core.prompts import ChatPromptTemplate
load_dotenv()

embedding_model = HuggingFaceEmbeddings(model_name="sentence-transformers/all-MiniLM-L6-v2")

vectorstore=Chroma(
    persist_directory="./ChromaDB",
    embedding_function=embedding_model
)

retriever=vectorstore.as_retriever(
    search_type="mmr",
    search_kwargs={
        "k":4,
        "fetch_k":10,
        "lambda_mult":0.5}
)
llm=init_chat_model(
    model="openai/gpt-oss-120b",
    model_provider="groq"
)

prompt=ChatPromptTemplate.from_messages(
    [
        ("system",
            """You are a helpful AI assistant.

        Use ONLY the provided context to answer the question.

        If the answer is not present in the context,
        say: "I could not find the answer in the document."
        """
      ),
      ( "human",
            """Context:
        {context}

        Question:
        {question}
        """)
    ]
)

print("\n-------RAG SYSTEM-------\n")
print("type 'exit' to quit the program.\n")

while True:
    query=input("You:")
    if query.lower() == "exit":
        break

    docs=retriever.invoke(query)

    context="\n\n".join(
        [doc.page_content for doc in docs]
    )

    final_prompt=prompt.invoke(
        {
            "context":context,
            "question":query
        }
    )
    response=llm.invoke(final_prompt)
    print("\nAI:", response.content)