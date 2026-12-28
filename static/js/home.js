const documentList = document.getElementById("document-list");
const homeError = document.getElementById("home-error");
const documentCount = document.getElementById("document-count");

document.querySelectorAll(".document-modified time").forEach((time) => {
  const date = new Date(time.dateTime);
  if (!Number.isNaN(date.getTime())) {
    time.textContent = new Intl.DateTimeFormat(undefined, {
      dateStyle: "medium",
      timeStyle: "short",
    }).format(date);
  }
});

documentList.addEventListener("click", async (event) => {
  const button = event.target.closest(".delete-document");
  if (!button) return;

  const documentId = button.dataset.documentId;
  if (!window.confirm("Delete this document permanently?")) return;

  button.disabled = true;
  homeError.textContent = "";
  try {
    const response = await fetch(`/api/documents/${encodeURIComponent(documentId)}`, {
      method: "DELETE",
    });
    const result = await response.json();
    if (!response.ok) throw new Error(result.error || `Request failed (${response.status}).`);

    documentList.querySelector(`[data-document-row="${CSS.escape(documentId)}"]`)?.remove();
    const remaining = documentList.querySelectorAll(".document-row").length;
    documentCount.textContent = `${remaining} ${remaining === 1 ? "document" : "documents"}`;
    if (remaining === 0) {
      const emptyState = document.createElement("div");
      emptyState.className = "empty-state";
      emptyState.innerHTML = '<span class="empty-icon" aria-hidden="true">✦</span><h3>No documents yet</h3><p>Your new documents will appear here.</p><form action="/editor/new" method="post"><button class="primary-button" type="submit">Create your first document</button></form>';
      documentList.append(emptyState);
    }
  } catch (error) {
    button.disabled = false;
    homeError.textContent = error.message || "The document could not be deleted.";
  }
});
