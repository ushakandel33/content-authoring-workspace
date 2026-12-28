export function initializeAssistant({ editor, requestJson, pollJob, toast, getDocumentText }) {
  let lastResult = "";
  let selectedRange = null;
  let selectedSource = "";
  const status = document.getElementById("assistant-status");
  const resultPanel = document.getElementById("assistant-result");
  const resultText = document.getElementById("assistant-text");

  async function runAssistant(task, button, customInstruction = "") {
    const { from, to } = editor.state.selection;
    const selectedText = from !== to ? editor.state.doc.textBetween(from, to, "\n") : "";
    const text = selectedText || getDocumentText();
    if (!text.trim()) {
      status.textContent = "Write or select some text first.";
      return;
    }
    selectedRange = selectedText ? { from, to } : null;
    selectedSource = selectedText;
    status.textContent = "Working…";
    resultPanel.classList.add("hidden");
    button.disabled = true;
    try {
      const data = await requestJson("/api/assistant/jobs", {
        method: "POST",
        body: JSON.stringify({
          task,
          text,
          context: selectedText ? getDocumentText() : "",
          custom_instruction: customInstruction,
        }),
      });
      const result = await pollJob("/api/assistant/jobs", data.job);
      lastResult = result.text;
      resultText.textContent = lastResult;
      resultPanel.classList.remove("hidden");
      status.textContent = "Suggestion ready";
    } catch (error) {
      status.textContent = error.message;
    } finally {
      button.disabled = false;
    }
  }

  document.querySelectorAll("[data-assistant-task]").forEach((button) => {
    button.addEventListener("click", () => {
      runAssistant(button.dataset.assistantTask, button);
    });
  });

  const customForm = document.getElementById("assistant-custom-form");
  const customInput = document.getElementById("assistant-custom-instruction");
  const customSubmit = customForm.querySelector('button[type="submit"]');
  customForm.addEventListener("submit", (event) => {
    event.preventDefault();
    const customInstruction = customInput.value.trim();
    if (!customInstruction) {
      status.textContent = "Enter a custom instruction first.";
      customInput.focus();
      return;
    }
    runAssistant("custom", customSubmit, customInstruction);
  });

  document.getElementById("apply-assistant").addEventListener("click", () => {
    if (!lastResult) return;
    const chain = editor.chain().focus();
    if (selectedRange) {
      const currentSelection = editor.state.doc.textBetween(
        selectedRange.from, selectedRange.to, "\n",
      );
      if (currentSelection !== selectedSource) {
        toast("The selected text changed. Run the assistant again before applying.");
        return;
      }
      chain.insertContentAt(selectedRange, lastResult).run();
    } else {
      chain.setContent(lastResult.split(/\n{2,}/).map((paragraph) => `<p>${escapeHtml(paragraph).replace(/\n/g, "<br>")}</p>`).join("")).run();
    }
    resultPanel.classList.add("hidden");
    status.textContent = "Suggestion applied";
    toast("Suggestion applied");
  });
  document.getElementById("dismiss-assistant").addEventListener("click", () => {
    resultPanel.classList.add("hidden");
    status.textContent = "";
  });
}

function escapeHtml(text) {
  return String(text).replace(/[&<>"']/g, (character) => ({
    "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;",
  })[character]);
}
