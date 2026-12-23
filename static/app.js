const conversationList = document.getElementById("conversationList");
const messages = document.getElementById("messages");
const welcomeState = document.getElementById("welcomeState");
const chatForm = document.getElementById("chatForm");
const queryInput = document.getElementById("queryInput");
const sendButton = document.getElementById("sendButton");
const newChatButton = document.getElementById("newChatButton");
const uploadCard = document.getElementById("uploadCard");
const chatUploadButton = document.getElementById("chatUploadButton");
const fileInput = document.getElementById("fileInput");
const uploadStatus = document.getElementById("uploadStatus");
const toast = document.getElementById("toast");
const sidebar = document.getElementById("sidebar");
const sidebarScrim = document.getElementById("sidebarScrim");
const mobileMenuButton = document.getElementById("mobileMenuButton");

let activeConversationId = null;
let openRequestToken = 0;
let sending = false;
let uploading = false;
let toastTimer;

const UPLOAD_POLL_INTERVAL_MS = 1500;
const UPLOAD_MAX_WAIT_MS = 20 * 60 * 1000;
const UPLOAD_MAX_TRANSIENT_ERRORS = 5;

async function requestJson(url, options = {}) {
    const response = await fetch(url, options);
    let data = {};
    try {
        data = await response.json();
    } catch {
        data = {};
    }

    if (!response.ok) {
        const error = new Error(data.error || `Request failed (${response.status}).`);
        error.status = response.status;
        throw error;
    }
    return data;
}

function showToast(message, isError = false) {
    window.clearTimeout(toastTimer);
    toast.textContent = message;
    toast.classList.toggle("error", isError);
    toast.classList.add("visible");
    toastTimer = window.setTimeout(() => toast.classList.remove("visible"), 3500);
}

function formatTime(value) {
    if (!value) return "";
    const date = new Date(`${value.replace(" ", "T")}Z`);
    return Number.isNaN(date.getTime())
        ? ""
        : date.toLocaleTimeString([], { hour: "numeric", minute: "2-digit" });
}

function renderConversations(conversations) {
    conversationList.replaceChildren();
    if (conversations.length === 0) {
        const empty = document.createElement("p");
        empty.className = "history-empty";
        empty.textContent = "Your conversations will appear here.";
        conversationList.append(empty);
        return;
    }

    for (const conversation of conversations) {
        const entry = document.createElement("div");
        entry.className = "history-entry";

        const selectButton = document.createElement("button");
        selectButton.className = "history-item";
        selectButton.type = "button";
        selectButton.classList.toggle(
            "active",
            Number(conversation.id) === Number(activeConversationId),
        );
        selectButton.setAttribute(
            "aria-current",
            selectButton.classList.contains("active") ? "page" : "false",
        );

        const icon = document.createElementNS("http://www.w3.org/2000/svg", "svg");
        icon.setAttribute("viewBox", "0 0 20 20");
        icon.setAttribute("fill", "none");
        icon.setAttribute("aria-hidden", "true");
        const path = document.createElementNS("http://www.w3.org/2000/svg", "path");
        path.setAttribute("d", "M4 5.5A2.5 2.5 0 0 1 6.5 3h7A2.5 2.5 0 0 1 16 5.5v5a2.5 2.5 0 0 1-2.5 2.5H9l-3.5 3v-3.3A2.5 2.5 0 0 1 4 10.5v-5Z");
        path.setAttribute("stroke", "currentColor");
        path.setAttribute("stroke-width", "1.4");
        path.setAttribute("stroke-linejoin", "round");
        icon.append(path);

        const title = document.createElement("span");
        title.textContent = conversation.title;
        selectButton.append(icon, title);
        selectButton.addEventListener("click", () => openConversation(conversation.id));

        const menuButton = document.createElement("button");
        menuButton.className = "history-menu-trigger";
        menuButton.type = "button";
        menuButton.textContent = "⋯";
        menuButton.setAttribute("aria-label", `Options for ${conversation.title}`);
        menuButton.setAttribute("aria-haspopup", "menu");
        menuButton.setAttribute("aria-expanded", "false");

        const menu = document.createElement("div");
        menu.className = "conversation-menu";
        menu.hidden = true;
        menu.setAttribute("role", "menu");

        const deleteButton = document.createElement("button");
        deleteButton.className = "conversation-delete";
        deleteButton.type = "button";
        deleteButton.textContent = "Delete conversation";
        deleteButton.setAttribute("role", "menuitem");
        deleteButton.addEventListener("click", () => {
            menu.hidden = true;
            menuButton.setAttribute("aria-expanded", "false");
            deleteConversation(conversation.id, conversation.title);
        });
        menu.append(deleteButton);

        menuButton.addEventListener("click", (event) => {
            event.stopPropagation();
            const shouldOpen = menu.hidden;
            closeConversationMenus();
            menu.hidden = !shouldOpen;
            menuButton.setAttribute("aria-expanded", String(shouldOpen));
        });

        entry.append(selectButton, menuButton, menu);
        conversationList.append(entry);
    }
}

function closeConversationMenus() {
    document.querySelectorAll(".conversation-menu").forEach((menu) => {
        menu.hidden = true;
    });
    document.querySelectorAll(".history-menu-trigger").forEach((button) => {
        button.setAttribute("aria-expanded", "false");
    });
}

async function deleteConversation(conversationId, title) {
    const confirmed = window.confirm(
        `Delete "${title}" and its saved messages? Uploaded documents will remain.`,
    );
    if (!confirmed) return;

    try {
        await requestJson(`/api/conversations/${conversationId}`, {
            method: "DELETE",
        });
        const conversations = await refreshConversations();
        if (Number(activeConversationId) === Number(conversationId)) {
            activeConversationId = null;
            if (conversations.length > 0) {
                await openConversation(conversations[0].id);
            } else {
                resetMessages();
            }
        }
        showToast("Conversation deleted.");
    } catch (error) {
        showToast(error.message, true);
    }
}

async function refreshConversations() {
    const conversations = await requestJson("/api/conversations");
    renderConversations(conversations);
    return conversations;
}

function resetMessages() {
    messages.replaceChildren();
    messages.append(welcomeState);
}

function createSourceList(sources) {
    if (!Array.isArray(sources) || sources.length === 0) return null;
    const list = document.createElement("div");
    list.className = "source-list";
    for (const source of sources) {
        const chip = document.createElement("span");
        chip.className = "source-chip";
        chip.textContent = source.page
            ? `${source.name} · page ${source.page}`
            : source.name;
        list.append(chip);
    }
    return list;
}

function createAttachmentCard(attachment) {
    const card = document.createElement("div");
    card.className = "attachment-card";

    const fileType = document.createElement("span");
    fileType.className = "attachment-file-type";
    fileType.textContent = attachment.name.split(".").pop().toUpperCase();
    fileType.setAttribute("aria-hidden", "true");

    const details = document.createElement("span");
    details.className = "attachment-details";
    const name = document.createElement("strong");
    name.className = "attachment-name";
    name.textContent = attachment.name;
    const status = document.createElement("small");
    status.textContent = `Added to knowledge base · ${attachment.chunk_count} sections indexed`;
    details.append(name, status);
    card.append(fileType, details);
    return card;
}

function appendMessage(message) {
    const welcome = document.getElementById("welcomeState");
    if (welcome) welcome.remove();

    const role = message.role === "user" ? "user" : "assistant";
    const row = document.createElement("article");
    row.className = `message-row ${role}`;

    const avatar = document.createElement("span");
    avatar.className = "message-avatar";
    avatar.textContent = role === "user" ? "You" : "A";
    avatar.setAttribute("aria-hidden", "true");

    const content = document.createElement("div");
    content.className = "message-content";
    const meta = document.createElement("div");
    meta.className = "message-meta";
    const author = document.createElement("strong");
    author.textContent = role === "user" ? "You" : "QueryDocs";
    meta.append(author);
    if (message.created_at) {
        const time = document.createElement("span");
        time.textContent = formatTime(message.created_at);
        meta.append(time);
    }

    const attachment = Array.isArray(message.sources)
        ? message.sources.find((source) => source.type === "attachment")
        : null;
    if (attachment) {
        content.append(meta, createAttachmentCard(attachment));
    } else {
        const bubble = document.createElement("div");
        bubble.className = "message-bubble";
        bubble.textContent = message.content || "";
        content.append(meta, bubble);

        const sources = createSourceList(message.sources);
        if (sources) content.append(sources);
    }
    row.append(avatar, content);
    messages.append(row);
    messages.scrollTop = messages.scrollHeight;
    return row;
}

function appendTypingIndicator() {
    const row = document.createElement("article");
    row.className = "message-row assistant";

    const avatar = document.createElement("span");
    avatar.className = "message-avatar";
    avatar.textContent = "A";
    avatar.setAttribute("aria-hidden", "true");

    const content = document.createElement("div");
    content.className = "message-content";
    const meta = document.createElement("div");
    meta.className = "message-meta";
    const author = document.createElement("strong");
    author.textContent = "QueryDocs";
    meta.append(author);

    const bubble = document.createElement("div");
    bubble.className = "message-bubble";
    const indicator = document.createElement("div");
    indicator.className = "typing-indicator";
    indicator.setAttribute("aria-label", "QueryDocs is thinking");
    for (let index = 0; index < 3; index += 1) {
        indicator.append(document.createElement("span"));
    }
    bubble.append(indicator);
    content.append(meta, bubble);
    row.append(avatar, content);
    messages.append(row);
    messages.scrollTop = messages.scrollHeight;
    return row;
}

function uploadWithProgress(formData) {
    return new Promise((resolve, reject) => {
        const xhr = new XMLHttpRequest();
        xhr.open("POST", "/api/upload");
        xhr.upload.addEventListener("progress", (event) => {
            if (event.lengthComputable) {
                const percent = Math.round((event.loaded / event.total) * 100);
                uploadStatus.textContent = `Uploading file… ${percent}%`;
            }
        });
        xhr.upload.addEventListener("load", () => {
            uploadStatus.textContent =
                "File sent. Extracting and indexing… first upload may take longer while the embedding model loads.";
        });
        xhr.addEventListener("load", () => {
            let data = {};
            try {
                data = JSON.parse(xhr.responseText);
            } catch {
                data = {};
            }

            if (xhr.status < 200 || xhr.status >= 300) {
                reject(new Error(data.error || `Request failed (${xhr.status}).`));
                return;
            }
            resolve(data);
        });
        xhr.addEventListener("error", () => {
            reject(new Error("Network error while uploading the document."));
        });
        xhr.addEventListener("abort", () => {
            reject(new Error("Upload was canceled."));
        });
        xhr.send(formData);
    });
}

async function waitForUpload(jobId) {
    const deadline = Date.now() + UPLOAD_MAX_WAIT_MS;
    let consecutiveErrors = 0;

    while (Date.now() < deadline) {
        let job;
        try {
            job = await requestJson(`/api/uploads/${encodeURIComponent(jobId)}`);
            consecutiveErrors = 0;
        } catch (error) {
            if (error.status === 404) {
                throw new Error(
                    "The upload job was lost (the server may have restarted). Please upload again.",
                );
            }
            consecutiveErrors += 1;
            if (consecutiveErrors >= UPLOAD_MAX_TRANSIENT_ERRORS) {
                throw error;
            }
            uploadStatus.textContent = "Connection hiccup while checking status. Retrying…";
            await new Promise((resolve) => window.setTimeout(resolve, UPLOAD_POLL_INTERVAL_MS * 2));
            continue;
        }

        if (job.status === "completed") {
            return job.result;
        }
        if (job.status === "failed") {
            throw new Error(job.error || "Document indexing failed.");
        }

        uploadStatus.textContent = job.status === "queued"
            ? "File received. Waiting for the indexer…"
            : "Extracting and indexing the document…";
        await new Promise((resolve) => window.setTimeout(resolve, UPLOAD_POLL_INTERVAL_MS));
    }

    throw new Error("Document indexing is taking too long. Please refresh and try again.");
}

async function openConversation(conversationId) {
    const targetId = Number(conversationId);
    const requestToken = ++openRequestToken;
    activeConversationId = targetId;
    closeSidebar();
    try {
        const history = await requestJson(
            `/api/conversations/${targetId}/messages`,
        );
        if (requestToken !== openRequestToken) return;
        resetMessages();
        if (history.length > 0) {
            history.forEach(appendMessage);
        }
        await refreshConversations();
    } catch (error) {
        if (requestToken === openRequestToken) {
            showToast(error.message, true);
        }
    }
}

async function startNewConversation() {
    try {
        const conversation = await requestJson("/api/conversations", {
            method: "POST",
        });
        activeConversationId = Number(conversation.id);
        resetMessages();
        await refreshConversations();
        queryInput.focus();
        closeSidebar();
    } catch (error) {
        showToast(error.message, true);
    }
}

async function sendMessage(text) {
    if (sending || !text.trim()) return;
    sending = true;
    sendButton.disabled = true;
    let typingRow = null;

    try {
        if (activeConversationId === null) {
            const conversation = await requestJson("/api/conversations", {
                method: "POST",
            });
            activeConversationId = Number(conversation.id);
        }
        appendMessage({ role: "user", content: text });
        typingRow = appendTypingIndicator();
        const result = await requestJson("/api/chat", {
            method: "POST",
            headers: { "Content-Type": "application/json" },
            body: JSON.stringify({
                conversation_id: activeConversationId,
                message: text,
            }),
        });
        typingRow.remove();
        typingRow = null;
        appendMessage(result.message);
        try {
            await refreshConversations();
        } catch (error) {
            showToast(`Message saved, but chat list did not refresh: ${error.message}`, true);
        }
    } catch (error) {
        if (typingRow) {
            typingRow.remove();
        }
        if (activeConversationId !== null) {
            appendMessage({
                role: "assistant",
                content: `I couldn't complete that request. ${error.message}`,
            }).classList.add("error");
        }
        if (!queryInput.value.trim()) {
            queryInput.value = text;
            queryInput.dispatchEvent(new Event("input"));
        }
        showToast(error.message, true);
    } finally {
        sending = false;
        sendButton.disabled = !queryInput.value.trim();
        queryInput.focus();
    }
}

async function uploadDocument(file) {
    if (!file || uploading) return;
    const dotIndex = file.name.lastIndexOf(".");
    const extension = dotIndex >= 0 ? file.name.slice(dotIndex + 1).toLowerCase() : "";
    if (!["pdf", "txt"].includes(extension)) {
        showToast("Choose a PDF or TXT file.", true);
        fileInput.value = "";
        return;
    }

    const formData = new FormData();
    formData.append("file", file);
    if (activeConversationId !== null) {
        formData.append("conversation_id", String(activeConversationId));
    }
    uploading = true;
    uploadCard.disabled = true;
    chatUploadButton.disabled = true;
    fileInput.disabled = true;
    uploadStatus.className = "upload-status";
    uploadStatus.textContent = "Uploading file…";

    try {
        const job = await uploadWithProgress(formData);
        const result = await waitForUpload(job.job_id);
        activeConversationId = Number(result.conversation_id);
        appendMessage(result.message);
        uploadStatus.classList.add("is-success");
        uploadStatus.textContent = `${result.filename} added · ${result.chunk_count} sections indexed`;
        showToast(`${result.filename} is ready to search.`);
        try {
            await refreshConversations();
        } catch (error) {
            showToast(`File added, but chat list did not refresh: ${error.message}`, true);
        }
    } catch (error) {
        uploadStatus.classList.add("is-error");
        uploadStatus.textContent = error.message;
        showToast(error.message, true);
    } finally {
        uploading = false;
        uploadCard.disabled = false;
        chatUploadButton.disabled = false;
        fileInput.disabled = false;
        fileInput.value = "";
    }
}

function closeSidebar() {
    sidebar.classList.remove("open");
    sidebarScrim.classList.remove("visible");
}

chatForm.addEventListener("submit", (event) => {
    event.preventDefault();
    const text = queryInput.value.trim();
    if (!text || sending) return;
    queryInput.value = "";
    queryInput.style.height = "25px";
    sendButton.disabled = true;
    sendMessage(text);
});

queryInput.addEventListener("input", () => {
    queryInput.style.height = "25px";
    queryInput.style.height = `${Math.min(queryInput.scrollHeight, 140)}px`;
    sendButton.disabled = sending || !queryInput.value.trim();
});

queryInput.addEventListener("keydown", (event) => {
    if (event.key === "Enter" && !event.shiftKey) {
        event.preventDefault();
        chatForm.requestSubmit();
    }
});

newChatButton.addEventListener("click", startNewConversation);
uploadCard.addEventListener("click", () => fileInput.click());
chatUploadButton.addEventListener("click", () => fileInput.click());
fileInput.addEventListener("change", () => uploadDocument(fileInput.files[0]));

uploadCard.addEventListener("dragover", (event) => {
    event.preventDefault();
    uploadCard.classList.add("dragging");
});
uploadCard.addEventListener("dragleave", () => uploadCard.classList.remove("dragging"));
uploadCard.addEventListener("drop", (event) => {
    event.preventDefault();
    uploadCard.classList.remove("dragging");
    uploadDocument(event.dataTransfer.files[0]);
});

document.querySelectorAll(".suggestion-chip").forEach((button) => {
    button.addEventListener("click", () => {
        queryInput.value = button.dataset.prompt;
        queryInput.dispatchEvent(new Event("input"));
        queryInput.focus();
    });
});

mobileMenuButton.addEventListener("click", () => {
    sidebar.classList.add("open");
    sidebarScrim.classList.add("visible");
});
sidebarScrim.addEventListener("click", closeSidebar);
document.addEventListener("click", closeConversationMenus);
document.addEventListener("keydown", (event) => {
    if (event.key === "Escape") closeConversationMenus();
});

async function initialize() {
    try {
        const conversations = await refreshConversations();
        if (conversations.length > 0) {
            await openConversation(conversations[0].id);
        } else {
            activeConversationId = null;
            resetMessages();
        }
    } catch (error) {
        showToast(error.message, true);
    }
}

initialize();
