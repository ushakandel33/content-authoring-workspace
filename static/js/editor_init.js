import { initializeWorkspace } from "./auto_pipeline.js";

initializeWorkspace().catch((error) => {
  console.error("Could not initialize the editor.", error);
  const editor = document.getElementById("editor");
  if (!editor) return;
  const message = document.createElement("p");
  message.className = "editor-startup-error";
  message.textContent = `The editor could not start: ${error.message || "unknown error"}`;
  const retry = document.createElement("button");
  retry.type = "button";
  retry.textContent = "Reload editor";
  retry.addEventListener("click", () => window.location.reload());
  editor.replaceChildren(message, retry);
});
