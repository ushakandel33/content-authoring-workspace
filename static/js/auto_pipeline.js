import { Editor } from "@tiptap/core";
import StarterKit from "@tiptap/starter-kit";
import Image from "@tiptap/extension-image";
import Table from "@tiptap/extension-table";
import TableRow from "@tiptap/extension-table-row";
import TableHeader from "@tiptap/extension-table-header";
import TableCell from "@tiptap/extension-table-cell";
import Underline from "@tiptap/extension-underline";
import TextAlign from "@tiptap/extension-text-align";
import { initializeAssistant } from "./ai_assistant.js";

const $ = (id) => document.getElementById(id);
let editor;
let documentId = null;
let updatedAt = null;
let saveTimer = null;
let readabilityTimer = null;
let readabilityRunId = 0;
let visionTimer = null;
let visionRunId = 0;
let lastVisionText = "";
let visionResult = null;
let selectionVisionResults = [];
let selectionRunIds = new Map();
let selectionRunId = 0;
let saveQueue = Promise.resolve();
let toastTimer;
let readabilityWords = [];
let readabilityCounts = {};
let selectedWordCategory = "Primary";
let visibleWordCount = 50;

function toast(message) {
  const element = $("toast");
  element.textContent = message;
  element.classList.add("visible");
  clearTimeout(toastTimer);
  toastTimer = setTimeout(() => element.classList.remove("visible"), 2600);
}

function escapeHtml(text) {
  return String(text ?? "").replace(/[&<>"']/g, (character) => ({
    "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;",
  })[character]);
}

async function requestJson(url, options = {}) {
  const response = await fetch(url, {
    ...options,
    headers: { ...(options.body ? { "Content-Type": "application/json" } : {}), ...options.headers },
  });
  const data = await response.json().catch(() => ({}));
  if (!response.ok) throw new Error(data.error || `Request failed (${response.status}).`);
  return data;
}

function createImageExtension(Image) {
  return Image.extend({
    draggable: true,
    addAttributes() {
      return {
        ...this.parent?.(),
        width: { default: "70%", parseHTML: (element) => element.style.width || element.getAttribute("width") || "70%" },
        align: { default: "center", parseHTML: (element) => element.getAttribute("data-align") || "center" },
      };
    },
    renderHTML({ HTMLAttributes }) {
      const align = HTMLAttributes.align || "center";
      const float = align === "left" || align === "right" ? align : "none";
      const margin = align === "left" ? "0 20px 16px 0" : align === "right" ? "0 0 16px 20px" : "16px auto";
      return ["img", {
        ...HTMLAttributes,
        "data-align": align,
        style: `width: ${HTMLAttributes.width || "70%"}; max-width: 100%; height: auto; display: block; float: ${float}; margin: ${margin}`,
      }];
    },
  });
}

function setImageToolState() {
  const imageSelected = editor?.isActive("image") || false;
  $("image-tools").classList.toggle("hidden", !imageSelected);
  if (imageSelected) {
    const width = Number.parseInt(editor.getAttributes("image").width, 10) || 70;
    $("image-width").value = String(Math.min(Math.max(width, 15), 100));
    $("image-width-value").value = `${$("image-width").value}%`;
  }
}

function wordCount() {
  const words = editor?.getText().trim().split(/\s+/u).filter(Boolean).length || 0;
  $("word-count").textContent = `${words.toLocaleString()} words`;
}

function setStatus(text, state = "") {
  $("save-state").textContent = text;
  $("save-state").className = `save-state ${state}`;
}

function scheduleSave() {
  setStatus("Unsaved changes");
  clearTimeout(saveTimer);
  saveTimer = setTimeout(() => {
    saveQueue = saveQueue.then(saveNow).catch((error) => {
      setStatus("Save failed");
      toast(error.message);
    });
  }, 900);
}

async function saveNow() {
  if (!documentId || !editor) return;
  setStatus("Saving…", "saving");
  const data = await requestJson(`/api/documents/${documentId}`, {
    method: "PUT",
    body: JSON.stringify({
      title: $("document-title").value,
      content: editor.getHTML(),
      updated_at: updatedAt,
    }),
  });
  updatedAt = data.document.updated_at;
  $("page-title").textContent = data.document.title;
  setStatus("Saved", "saved");
  await refreshDocuments(data.document);
}

async function refreshDocuments(selected = null) {
  const { documents } = await requestJson("/api/documents");
  const select = $("document-list");
  select.replaceChildren();
  for (const document of documents) {
    const option = new Option(document.title, document.id);
    select.add(option);
  }
  if (selected) select.value = selected.id;
  else if (documentId) select.value = documentId;
}

async function openDocument(id) {
  clearTimeout(visionTimer);
  visionRunId += 1;
  visionResult = null;
  selectionRunIds = new Map();
  $("vision-progress").replaceChildren();
  $("vision-results").replaceChildren();
  $("vision-selection-results").replaceChildren();
  const { document } = await requestJson(`/api/documents/${id}`);
  documentId = document.id;
  updatedAt = document.updated_at;
  visionResult = document.vision_suggestions;
  selectionVisionResults = document.vision_selection_suggestions || [];
  $("document-title").value = document.title;
  $("page-title").textContent = document.title;
  editor.commands.setContent(document.content || "<p></p>", false);
  lastVisionText = normalizeVisionText(editor.getText());
  if (visionResult) {
    $("grade-level").value = visionResult.grade || "Grade 5";
    renderVision(visionResult);
  } else {
    $("vision-results").replaceChildren();
  }
  renderSelectionVision();
  $("vision-status").textContent = $("auto-vision").checked ? "Auto on" : "Manual";
  wordCount();
  setStatus("Saved", "saved");
  await refreshDocuments(document);
  scheduleReadability();
}

async function createDocument(title = "Untitled document") {
  const { document } = await requestJson("/api/documents", {
    method: "POST",
    body: JSON.stringify({ title }),
  });
  await openDocument(document.id);
  editor.commands.focus("end");
  toast("New document created");
}

async function createAfterSaving() {
  clearTimeout(saveTimer);
  await saveQueue;
  await saveNow();
  await createDocument();
}

function scheduleReadability() {
  clearTimeout(readabilityTimer);
  const text = editor.getText();
  if (!text.trim()) {
    readabilityRunId += 1;
    $("readability-status").textContent = "Waiting for text";
    $("score-number").textContent = "—";
    $("score-band").textContent = "Add a passage";
    $("score-grades").textContent = "Readability appears here";
    $("metric-rds").textContent = "—";
    $("metric-advanced").textContent = "—";
    $("metric-sentence").textContent = "—";
    readabilityWords = [];
    readabilityCounts = {};
    selectedWordCategory = "Primary";
    visibleWordCount = 50;
    renderWordClassifications();
    return;
  }
  $("readability-status").textContent = "Analyzing…";
  readabilityTimer = setTimeout(() => runReadability(text), 650);
}

async function pollJob(path, job) {
  let current = job;
  const started = Date.now();
  while (Date.now() - started < 180_000) {
    if (current.status === "complete") return current.result;
    if (current.status === "failed") throw new Error(current.error || "Background job failed.");
    await new Promise((resolve) => setTimeout(resolve, 450));
    const data = await requestJson(`${path}/${current.id}`);
    current = data.job;
  }
  throw new Error("Background job timed out. Try again.");
}

const WORD_CLASSIFICATIONS = [
  { name: "Primary", description: "Score below 35 · typically more familiar words" },
  { name: "Intermediate", description: "Score 35 to below 70 · moderate difficulty" },
  { name: "Advanced", description: "Score 70 or higher · may benefit from context" },
];

function renderWordClassifications() {
  const categories = $("readability-categories");
  categories.replaceChildren();
  for (const category of WORD_CLASSIFICATIONS) {
    const button = document.createElement("button");
    button.type = "button";
    button.className = `word-category word-category-${category.name.toLowerCase()}`;
    button.setAttribute("aria-pressed", String(selectedWordCategory === category.name));
    button.textContent = `${category.name} (${readabilityCounts[category.name] || 0})`;
    button.addEventListener("click", () => {
      selectedWordCategory = category.name;
      visibleWordCount = 50;
      renderWordClassifications();
    });
    categories.append(button);
  }

  const container = $("readability-words");
  container.replaceChildren();
  const category = WORD_CLASSIFICATIONS.find((item) => item.name === selectedWordCategory);
  const uniqueWords = new Map();
  for (const word of readabilityWords) {
    if (word.classification !== selectedWordCategory) continue;
    const entry = uniqueWords.get(word.word);
    if (entry) entry.occurrences += 1;
    else uniqueWords.set(word.word, { ...word, occurrences: 1 });
  }

  const description = document.createElement("p");
  description.className = "word-category-description";
  description.textContent = category.description;
  container.append(description);

  const entries = [...uniqueWords.values()];
  const list = document.createElement("div");
  list.className = "word-entry-list";
  if (!entries.length) {
    const empty = document.createElement("p");
    empty.className = "word-list-empty";
    empty.textContent = "No words in this category.";
    list.append(empty);
  }
  for (const word of entries.slice(0, visibleWordCount)) {
    const item = document.createElement("article");
    item.className = "word-entry";
    const button = document.createElement("button");
    button.type = "button";
    button.className = "word-entry-toggle";
    button.setAttribute("aria-expanded", "false");
    const label = document.createElement("span");
    label.className = "word-entry-label";
    label.textContent = word.word;
    const summary = document.createElement("span");
    summary.className = "word-entry-score";
    summary.textContent = `${Number(word.RDS_w).toFixed(2)} / 100 · ${word.occurrences} ${word.occurrences === 1 ? "use" : "uses"}`;
    button.append(label, summary);

    const details = document.createElement("dl");
    details.className = "word-entry-details hidden";
    const detailValues = [
      ["Grade", word.grade],
      ["Wordlist", word.in_wordlist ? "Included" : "Estimated (not in wordlist)"],
      ["Grade factor", word.F_G],
      ["Orthographic factor", word.F_C],
      ["Akshara factor", word.F_A],
    ];
    for (const [term, value] of detailValues) {
      const wrapper = document.createElement("div");
      const title = document.createElement("dt");
      title.textContent = term;
      const detail = document.createElement("dd");
      detail.textContent = String(value);
      wrapper.append(title, detail);
      details.append(wrapper);
    }
    button.addEventListener("click", () => {
      const expanded = button.getAttribute("aria-expanded") === "true";
      button.setAttribute("aria-expanded", String(!expanded));
      details.classList.toggle("hidden", expanded);
    });
    item.append(button, details);
    list.append(item);
  }
  container.append(list);

  if (entries.length > visibleWordCount) {
    const more = document.createElement("button");
    more.type = "button";
    more.className = "outline-button full-button word-show-more";
    more.textContent = `Show ${Math.min(50, entries.length - visibleWordCount)} more (${entries.length - visibleWordCount} remaining)`;
    more.addEventListener("click", () => {
      visibleWordCount += 50;
      renderWordClassifications();
    });
    container.append(more);
  }
}

async function runReadability(text, scope = "document") {
  const analyzedText = text;
  const documentSnapshot = editor.getText();
  const runId = ++readabilityRunId;
  clearTimeout(readabilityTimer);
  $("readability-status").textContent = scope === "selection" ? "Analyzing selection…" : "Analyzing…";
  try {
    const data = await requestJson("/api/readability/jobs", {
      method: "POST",
      body: JSON.stringify({ text: analyzedText }),
    });
    const result = await pollJob("/api/readability/jobs", data.job);
    if (runId !== readabilityRunId || editor.getText() !== documentSnapshot) return;
    $("score-number").textContent = Number(result.cdrs).toFixed(1);
    $("score-band").textContent = result.band.label;
    $("score-grades").textContent = `${result.band.grades} · score range ${result.band.range}`;
    $("metric-rds").textContent = Number(result.rds_bar).toFixed(1);
    $("metric-advanced").textContent = `${result.classification_counts.Advanced} / ${result.total_words}`;
    $("metric-sentence").textContent = Number(result.asl).toFixed(1);
    readabilityWords = result.words;
    readabilityCounts = result.classification_counts;
    selectedWordCategory = "Primary";
    visibleWordCount = 50;
    renderWordClassifications();
    const scopeLabel = scope === "selection" ? "Selected text" : "Full document";
    $("readability-status").textContent = `${scopeLabel} · ${result.total_words} words`;
    $("readability-note").textContent = `${result.total_sentences} sentences · ${result.wordlist_size.toLocaleString()} grade words loaded. Word tiers are estimates, not judgments of a reader or writer.`;
  } catch (error) {
    if (runId !== readabilityRunId) return;
    $("readability-status").textContent = "Analysis unavailable";
    $("readability-note").textContent = error.message;
  }
}

function normalizeVisionText(text) {
  return String(text).normalize("NFC").replace(/\s+/gu, " ").trim();
}

function scheduleVision(force = false) {
  clearTimeout(visionTimer);
  const text = editor.getText();
  const normalizedText = normalizeVisionText(text);
  if (!normalizedText) {
    const hadVisionSuggestions = Boolean(visionResult || lastVisionText);
    const requestedDocumentId = documentId;
    visionRunId += 1;
    lastVisionText = "";
    visionResult = null;
    $("vision-results").replaceChildren();
    $("vision-status").textContent = "No images needed";
    if (requestedDocumentId && hadVisionSuggestions) {
      clearSavedVisionSuggestions(requestedDocumentId);
    }
    return;
  }
  if (!force && normalizedText === lastVisionText) return;
  if (!$("auto-vision").checked) return;
  const count = text.trim().split(/\s+/u).filter(Boolean).length;
  if (!force && count < 35 && !visionResult) return;
  visionTimer = setTimeout(() => runVision(text), 3000);
}

async function flushDocumentSave(requestedDocumentId) {
  clearTimeout(saveTimer);
  await saveQueue;
  if (documentId !== requestedDocumentId) return false;
  await saveNow();
  return documentId === requestedDocumentId;
}

async function clearSavedVisionSuggestions(requestedDocumentId) {
  try {
    if (!(await flushDocumentSave(requestedDocumentId))) return;
    if (normalizeVisionText(editor.getText())) return;
    await requestJson(
      `/api/documents/${requestedDocumentId}/vision-suggestions`,
      { method: "DELETE" },
    );
  } catch (error) {
    if (documentId === requestedDocumentId) toast(error.message);
  }
}

async function runVision(text, replaceExisting = false) {
  const normalizedText = normalizeVisionText(text);
  const requestedDocumentId = documentId;
  const runId = ++visionRunId;
  lastVisionText = normalizedText;
  $("vision-status").textContent = "Planning…";
  $("vision-results").querySelector(".vision-error")?.remove();
  try {
    if (
      requestedDocumentId &&
      !(await flushDocumentSave(requestedDocumentId))
    ) return;
    if (
      runId !== visionRunId ||
      documentId !== requestedDocumentId ||
      normalizeVisionText(editor.getText()) !== normalizedText
    ) return;
    const data = await requestJson("/api/vision/jobs", {
      method: "POST",
      body: JSON.stringify({
        text,
        grade: $("grade-level").value,
        document_id: requestedDocumentId,
        replace_existing: replaceExisting,
      }),
    });
    const result = await pollJob("/api/vision/jobs", data.job);
    if (
      runId !== visionRunId ||
      documentId !== requestedDocumentId ||
      normalizeVisionText(editor.getText()) !== normalizedText
    ) return;
    visionResult = replaceExisting ? result : mergeVisionResults(visionResult, result);
    renderVision(visionResult);
  } catch (error) {
    if (runId !== visionRunId) return;
    $("vision-status").textContent = "Unavailable";
    const message = document.createElement("p");
    message.className = "result-error vision-error";
    message.textContent = error.message;
    $("vision-results").append(message);
  }
}

function mergeVisionResults(previous, next) {
  if (!previous) return next;

  const normalizeKey = (chunk) =>
    `${normalizeVisionText(chunk.section_context)}\u0000${normalizeVisionText(chunk.raw_text)}`;
  const previousChunks = new Map();
  for (const chunk of previous.chunks) {
    const key = normalizeKey(chunk);
    const suggestions = previous.suggestions.filter((item) => item.chunk_id === chunk.chunk_id);
    const matches = previousChunks.get(key) || [];
    matches.push(suggestions);
    previousChunks.set(key, matches);
  }

  const nextSuggestions = new Map();
  for (const suggestion of next.suggestions) {
    const matches = nextSuggestions.get(suggestion.chunk_id) || [];
    matches.push(suggestion);
    nextSuggestions.set(suggestion.chunk_id, matches);
  }

  const suggestions = [];
  for (const chunk of next.chunks) {
    const key = normalizeKey(chunk);
    const previousMatches = previousChunks.get(key);
    const previousSuggestions = previousMatches?.shift();
    const chunkSuggestions = previousSuggestions?.length
      ? previousSuggestions
      : nextSuggestions.get(chunk.chunk_id) || [];
    suggestions.push(...chunkSuggestions.map((item) => ({ ...item, chunk_id: chunk.chunk_id })));
  }
  return { ...next, suggestions };
}

function renderVision(result) {
  const results = $("vision-results");
  results.replaceChildren();
  const chunksWithImages = result.chunks.filter((chunk) =>
    result.suggestions.some((suggestion) => suggestion.chunk_id === chunk.chunk_id),
  );
  if (!chunksWithImages.length) {
    $("vision-status").textContent = "No images needed";
    sortVisionPanels();
    return;
  }
  appendVisionSuggestions(results, result);
  $("vision-status").textContent = `${result.suggestions.length} suggestion${result.suggestions.length === 1 ? "" : "s"}`;
  sortVisionPanels();
}

function appendVisionSuggestions(results, result) {
  const suggestions = [...result.suggestions].sort(
    (left, right) => suggestionTimestamp(right) - suggestionTimestamp(left),
  );
  for (const suggestion of suggestions) {
    const chunk = result.chunks.find((item) => item.chunk_id === suggestion.chunk_id);
    const imageType = suggestion.prompt.image_type;
    const card = document.createElement("article");
    card.className = "suggestion-card";
    const images = suggestion.images || [];
    const factualPrompt = imageType === "FACTUAL"
      ? `<p class="suggestion-prompt"><strong>Factual prompt:</strong> ${escapeHtml(suggestion.prompt.english_query)}</p>`
      : "";
    const imageMarkup = images.slice(0, 3).map((image) => `
      <div class="suggestion-image-wrap">
        <img src="${escapeHtml(image.thumbnail || image.url)}" alt="${escapeHtml(image.title || imageType)}" loading="lazy" referrerpolicy="no-referrer">
        <button class="suggestion-image-remove" type="button" aria-label="Remove suggested image" title="Remove image" data-remove-vision-image="${escapeHtml(image.url)}">×</button>
      </div>
      <div class="suggestion-copy">
        <h3>${escapeHtml(chunk?.section_context || imageType)} · ${escapeHtml(imageType)}</h3>
        <p>${escapeHtml(image.title || suggestion.prompt.english_query)}${image.attribution ? ` · ${escapeHtml(image.attribution)}` : ""}</p>
        <div class="suggestion-actions">
          <button type="button" data-insert-image="${escapeHtml(image.url)}" data-alt="${escapeHtml(image.title || suggestion.prompt.english_query)}" data-credit="${escapeHtml(image.attribution || "")}" data-landing="${escapeHtml(image.landing_url || "")}">Insert image</button>
          ${image.source_badge === "External API" ? `<button type="button" data-cache-image="${escapeHtml(image.id)}" data-url="${escapeHtml(image.url)}" data-prompt="${escapeHtml(suggestion.prompt.english_query)}" data-title="${escapeHtml(image.title || "")}" data-credit="${escapeHtml(image.attribution || "")}" data-landing="${escapeHtml(image.landing_url || "")}">Save to cache</button>` : ""}
        </div>
      </div>`).join("");
    card.innerHTML = images.length
      ? `${factualPrompt}${imageMarkup}`
      : `<div class="suggestion-copy"><h3>${escapeHtml(imageType)} suggestion</h3>${factualPrompt}<p>${escapeHtml(suggestion.warnings?.join(" ") || "No matching image found.")}</p></div>`;
    if (suggestion.warnings?.length && images.length) {
      const warning = document.createElement("p");
      warning.className = "insight-note";
      warning.textContent = suggestion.warnings.join(" ");
      card.append(warning);
    }
    results.append(card);
  }
}

function renderSelectionVision() {
  const results = $("vision-selection-results");
  results.replaceChildren();
  const selections = [...selectionVisionResults].sort(
    (left, right) => resultTimestamp(right.result) - resultTimestamp(left.result),
  );
  for (const selection of selections) {
    const group = document.createElement("section");
    group.className = "selection-suggestion-group";
    const heading = document.createElement("div");
    heading.className = "selection-suggestion-heading";
    const text = document.createElement("p");
    text.textContent = selectionTextPreview(selection.text);
    const remove = document.createElement("button");
    remove.type = "button";
    remove.className = "selection-remove-button";
    remove.dataset.removeSelection = selection.id;
    remove.textContent = "Remove";
    heading.append(text, remove);
    group.append(heading);
    appendVisionSuggestions(group, selection.result);
    results.append(group);
  }
  sortVisionPanels();
}

function timestampValue(value) {
  const timestamp = typeof value === "number" ? value : Date.parse(value);
  return Number.isFinite(timestamp) ? timestamp : 0;
}

function suggestionTimestamp(suggestion) {
  return timestampValue(suggestion.retrieved_at);
}

function resultTimestamp(result) {
  const suggestionTimes = result.suggestions.map(suggestionTimestamp);
  if (suggestionTimes.some((timestamp) => timestamp > 0)) {
    return Math.max(...suggestionTimes);
  }
  return timestampValue(result.retrieved_at);
}

function selectionTextPreview(text) {
  const words = String(text).trim().split(/\s+/u);
  const preview = words.slice(0, 8).join(" ");
  if (preview.length > 60) return `${preview.slice(0, 57)}...`;
  return words.length > 8 ? `${preview}...` : preview;
}

function withoutSuggestedImage(result, imageUrl) {
  if (!result) return result;
  return {
    ...result,
    suggestions: result.suggestions
      .map((suggestion) => ({
        ...suggestion,
        images: (suggestion.images || []).filter((image) => image.url !== imageUrl),
      }))
      .filter((suggestion) => suggestion.images.length),
  };
}

function sortVisionPanels() {
  const automatic = $("vision-results");
  const selected = $("vision-selection-results");
  const automaticTime = visionResult ? resultTimestamp(visionResult) : 0;
  const selectedTime = Math.max(
    0,
    ...selectionVisionResults.map((item) => resultTimestamp(item.result)),
  );
  if (selectedTime > automaticTime) {
    automatic.parentElement.insertBefore(selected, automatic);
  } else {
    automatic.parentElement.insertBefore(automatic, selected);
  }
}

async function runSelectionVision(text) {
  const normalizedText = normalizeVisionText(text);
  const existing = selectionVisionResults.find(
    (item) => normalizeVisionText(item.text) === normalizedText,
  );
  const id = existing?.id || crypto.randomUUID();
  const requestedDocumentId = documentId;
  const runId = ++selectionRunId;
  selectionRunIds.set(id, runId);
  const progressArea = $("vision-progress");
  for (const previousProgress of progressArea.querySelectorAll(".vision-selection-progress")) {
    if (previousProgress.dataset.selectionProgress === id) previousProgress.remove();
  }
  const progress = document.createElement("p");
  progress.className = "insight-note vision-selection-progress";
  progress.dataset.selectionProgress = id;
  progress.textContent = "Generating suggestions for selected text…";
  progressArea.append(progress);
  try {
    if (requestedDocumentId && !(await flushDocumentSave(requestedDocumentId))) {
      progress.remove();
      return;
    }
    if (
      selectionRunIds.get(id) !== runId ||
      documentId !== requestedDocumentId
    ) return;
    const data = await requestJson("/api/vision/jobs", {
      method: "POST",
      body: JSON.stringify({
        text,
        grade: $("grade-level").value,
        document_id: requestedDocumentId,
        selection_id: id,
      }),
    });
    const result = await pollJob("/api/vision/jobs", data.job);
    if (
      selectionRunIds.get(id) !== runId ||
      documentId !== requestedDocumentId
    ) {
      progress.remove();
      return;
    }
    progress.remove();
    selectionVisionResults = selectionVisionResults.filter((item) => item.id !== id);
    selectionVisionResults.push({ id, text, result });
    renderSelectionVision();
  } catch (error) {
    if (selectionRunIds.get(id) !== runId) return;
    progress.remove();
    const message = document.createElement("p");
    message.className = "result-error";
    message.textContent = error.message;
    $("vision-selection-results").append(message);
  }
}

async function uploadImage(file) {
  const form = new FormData();
  form.append("image", file);
  const response = await fetch("/api/uploads", { method: "POST", body: form });
  const data = await response.json().catch(() => ({}));
  if (!response.ok) throw new Error(data.error || "Image upload failed.");
  editor.chain().focus().setImage({ src: data.url, alt: file.name, width: "70%", align: "center" }).run();
}

function insertSuggestedImage(image, fallbackTitle) {
  const title = image.title || fallbackTitle;
  const content = [{
    type: "image",
    attrs: { src: image.url, alt: title, width: "70%", align: "center" },
  }];
  const credit = [image.attribution, image.landing_url].filter(Boolean).join(" · ");
  if (credit) {
    content.push({
      type: "paragraph",
      content: [{ type: "text", text: `Image credit: ${credit}` }],
    });
  }
  editor.chain().focus().insertContent(content).run();
}

function attachEditorEvents() {
  editor.on("update", () => {
    wordCount();
    scheduleSave();
    scheduleReadability();
    scheduleVision();
  });
  editor.on("selectionUpdate", setImageToolState);
  editor.on("transaction", setImageToolState);
  document.querySelectorAll("[data-command]").forEach((button) => {
    button.addEventListener("click", () => {
      const chain = editor.chain().focus();
      const command = button.dataset.command;
      if (command === "undo") chain.undo().run();
      else if (command === "redo") chain.redo().run();
      else if (command === "bold") chain.toggleBold().run();
      else if (command === "italic") chain.toggleItalic().run();
      else if (command === "underline") chain.toggleUnderline().run();
      else if (command === "strike") chain.toggleStrike().run();
      else if (command === "bulletList") chain.toggleBulletList().run();
      else if (command === "orderedList") chain.toggleOrderedList().run();
      else if (command === "blockquote") chain.toggleBlockquote().run();
      else if (command === "table") chain.insertTable({ rows: 3, cols: 3, withHeaderRow: true }).run();
      else if (command === "align-left") chain.setTextAlign("left").run();
      else if (command === "align-center") chain.setTextAlign("center").run();
      else if (command === "align-right") chain.setTextAlign("right").run();
    });
  });
  $("block-format").addEventListener("change", (event) => {
    const level = { h1: 1, h2: 2, h3: 3 }[event.target.value];
    if (level) editor.chain().focus().setHeading({ level }).run();
    else editor.chain().focus().setParagraph().run();
  });
  $("upload-image").addEventListener("click", () => $("image-file").click());
  $("image-file").addEventListener("change", async (event) => {
    const file = event.target.files?.[0];
    if (!file) return;
    try { await uploadImage(file); } catch (error) { toast(error.message); }
    event.target.value = "";
  });
  $("image-width").addEventListener("input", (event) => {
    const width = `${event.target.value}%`;
    $("image-width-value").value = width;
    if (editor.isActive("image")) editor.chain().focus().updateAttributes("image", { width }).run();
  });
  document.querySelectorAll("[data-image-align]").forEach((button) => {
    button.addEventListener("click", () => {
      if (editor.isActive("image")) editor.chain().focus().updateAttributes("image", { align: button.dataset.imageAlign }).run();
    });
  });
  $("document-title").addEventListener("input", () => {
    $("page-title").textContent = $("document-title").value || "Untitled document";
    scheduleSave();
  });
  $("new-document").addEventListener("click", () => createAfterSaving().catch((error) => toast(error.message)));
  $("document-list").addEventListener("change", async (event) => {
    const nextDocumentId = event.target.value;
    try {
      await saveQueue;
      clearTimeout(saveTimer);
      await saveNow();
      await openDocument(nextDocumentId);
    } catch (error) { toast(error.message); }
  });
  $("rename-document").addEventListener("click", () => {
    $("document-title").focus();
    $("document-title").select();
  });
  $("delete-document").addEventListener("click", async () => {
    if (!documentId || !window.confirm("Delete this document permanently?")) return;
    try {
      clearTimeout(saveTimer);
      await saveQueue;
      await saveNow();
      await requestJson(`/api/documents/${documentId}`, { method: "DELETE" });
      documentId = null;
      updatedAt = null;
      const { documents } = await requestJson("/api/documents");
      if (documents.length) await openDocument(documents[0].id);
      else await createDocument();
      toast("Document deleted");
    } catch (error) { toast(error.message); }
  });
  $("export-button").addEventListener("click", () => $("export-options").classList.toggle("hidden"));
  $("export-html").addEventListener("click", async (event) => {
    event.preventDefault();
    try {
      clearTimeout(saveTimer);
      await saveQueue;
      await saveNow();
      window.location.assign(`/api/documents/${documentId}/export?format=html`);
    } catch (error) { toast(error.message); }
  });
  $("export-text").addEventListener("click", async (event) => {
    event.preventDefault();
    try {
      clearTimeout(saveTimer);
      await saveQueue;
      await saveNow();
      window.location.assign(`/api/documents/${documentId}/export?format=txt`);
    } catch (error) { toast(error.message); }
  });
  $("print-document").addEventListener("click", async () => {
    try {
      clearTimeout(saveTimer);
      await saveQueue;
      await saveNow();
      window.print();
    } catch (error) { toast(error.message); }
  });
  document.addEventListener("click", (event) => {
    if (!event.target.closest(".export-menu")) $("export-options").classList.add("hidden");
  });
  $("analyze-now").addEventListener("click", () => runReadability(editor.getText()));
  $("analyze-selection").addEventListener("mousedown", (event) => event.preventDefault());
  $("analyze-selection").addEventListener("click", () => {
    const { selection, doc } = editor.state;
    if (selection.empty) {
      $("readability-status").textContent = "Select text in the editor first";
      $("readability-note").textContent = "Highlight a passage in the document, then analyze the selection.";
      return;
    }
    const selectedText = doc.textBetween(selection.from, selection.to, "\n");
    if (!selectedText.trim()) {
      $("readability-status").textContent = "Select text in the editor first";
      $("readability-note").textContent = "The selected area does not contain any text to analyze.";
      return;
    }
    runReadability(selectedText, "selection");
  });
  $("suggest-now").addEventListener("click", () => {
    clearTimeout(visionTimer);
    runVision(editor.getText(), true);
  });
  $("suggest-selection").addEventListener("mousedown", (event) => event.preventDefault());
  $("suggest-selection").addEventListener("click", () => {
    const { selection, doc } = editor.state;
    const selectedText = doc.textBetween(selection.from, selection.to, "\n");
    if (selection.empty || !selectedText.trim()) {
      toast("Select text in the editor first");
      return;
    }
    runSelectionVision(selectedText);
  });
  $("auto-vision").addEventListener("change", () => {
    $("vision-status").textContent = $("auto-vision").checked ? "Auto on" : "Manual";
    if ($("auto-vision").checked) scheduleVision();
  });
  $("grade-level").addEventListener("change", () => scheduleVision(true));
  $("vision-panel").addEventListener("click", async (event) => {
    const removeImage = event.target.closest("[data-remove-vision-image]");
    if (removeImage) {
      const requestedDocumentId = documentId;
      const imageUrl = removeImage.dataset.removeVisionImage;
      const previousVisionResult = visionResult;
      const previousSelectionResults = selectionVisionResults;
      visionResult = withoutSuggestedImage(visionResult, imageUrl);
      selectionVisionResults = selectionVisionResults.map((selection) => ({
        ...selection,
        result: withoutSuggestedImage(selection.result, imageUrl),
      }));
      renderVision(visionResult || { chunks: [], suggestions: [] });
      renderSelectionVision();
      try {
        if (!(await flushDocumentSave(requestedDocumentId))) return;
        await requestJson(`/api/documents/${requestedDocumentId}/vision-images`, {
          method: "DELETE",
          body: JSON.stringify({ url: imageUrl }),
        });
      } catch (error) {
        if (documentId === requestedDocumentId) {
          visionResult = previousVisionResult;
          selectionVisionResults = previousSelectionResults;
          renderVision(visionResult || { chunks: [], suggestions: [] });
          renderSelectionVision();
        }
        toast(error.message);
      }
      return;
    }
    const removeSelection = event.target.closest("[data-remove-selection]");
    if (removeSelection) {
      removeSelection.disabled = true;
      try {
        if (!(await flushDocumentSave(documentId))) return;
        await requestJson(
          `/api/documents/${documentId}/vision-selection-suggestions/${encodeURIComponent(removeSelection.dataset.removeSelection)}`,
          { method: "DELETE" },
        );
        selectionVisionResults = selectionVisionResults.filter(
          (item) => item.id !== removeSelection.dataset.removeSelection,
        );
        renderSelectionVision();
      } catch (error) {
        removeSelection.disabled = false;
        toast(error.message);
      }
      return;
    }
    const insert = event.target.closest("[data-insert-image]");
    if (insert) {
      insertSuggestedImage({
        url: insert.dataset.insertImage,
        title: insert.dataset.alt,
        attribution: insert.dataset.credit,
        landing_url: insert.dataset.landing,
      }, insert.dataset.alt);
      toast("Image added to document");
    }
    const cache = event.target.closest("[data-cache-image]");
    if (cache) {
      cache.disabled = true;
      try {
        await requestJson("/api/vision/cache", {
          method: "POST",
          body: JSON.stringify({
            id: cache.dataset.cacheImage, url: cache.dataset.url, prompt: cache.dataset.prompt,
            title: cache.dataset.title, attribution: cache.dataset.credit, landing_url: cache.dataset.landing,
          }),
        });
        cache.textContent = "Saved";
      } catch (error) { cache.disabled = false; toast(error.message); }
    }
  });
  document.querySelectorAll(".side-tab").forEach((tab) => tab.addEventListener("click", () => {
    document.querySelectorAll(".side-tab").forEach((item) => item.classList.toggle("active", item === tab));
    document.querySelectorAll(".side-panel").forEach((panel) => panel.classList.toggle("hidden", panel.id !== tab.dataset.panel));
  }));
  const insights = $("insights-panel");
  const toggle = $("insights-toggle");
  const close = $("insights-close");
  const setInsightsOpen = (open) => {
    insights.classList.toggle("open", open);
    toggle.setAttribute("aria-expanded", String(open));
  };
  toggle.addEventListener("click", () => setInsightsOpen(!insights.classList.contains("open")));
  close.addEventListener("click", () => {
    setInsightsOpen(false);
    toggle.focus();
  });
  window.matchMedia("(max-width: 900px)").addEventListener("change", (event) => {
    if (!event.matches) setInsightsOpen(false);
  });
  document.addEventListener("keydown", (event) => {
    if (event.key === "Escape" && insights.classList.contains("open")) {
      setInsightsOpen(false);
      toggle.focus();
    }
  });
}

export async function initializeWorkspace() {
  editor = new Editor({
    element: $("editor"),
    extensions: [
      StarterKit,
      Underline,
      createImageExtension(Image),
      Table.configure({ resizable: true }),
      TableRow,
      TableHeader,
      TableCell,
      TextAlign.configure({ types: ["heading", "paragraph"] }),
    ],
    content: "<p></p>",
    editorProps: { attributes: { class: "ProseMirror", lang: "ne", spellcheck: "true" } },
  });
  attachEditorEvents();
  initializeAssistant({
    editor,
    requestJson,
    pollJob,
    toast,
    getDocumentText: () => editor.getText(),
  });
  try {
    const { documents } = await requestJson("/api/documents");
    const requestedDocumentId = document.body.dataset.documentId;
    if (requestedDocumentId) await openDocument(requestedDocumentId);
    else if (documents.length) await openDocument(documents[0].id);
    else await createDocument();
    await refreshDocuments();
    if (new URLSearchParams(window.location.search).get("print") === "1") {
      window.print();
    }
  } catch (error) {
    toast(error.message);
    throw error;
  }
}
