# Nepali Content Authoring Workspace

A local Flask workspace for writing and managing Nepali documents. It reuses the existing Nepali readability scorer and textbook image-planning workflow while keeping both source directories unchanged.

## Run locally

1. Use Python 3.10 or newer and install core packages:

   ```powershell
   cd Content_Authoring_Workspace
   python -m venv .venv
   .\.venv\Scripts\Activate.ps1
   python -m pip install -r requirements.txt
   ```

2. Set `GEMINI_API_KEY` and `IMAGE_API_TOKEN` in `.env` to enable writing assistance, vision planning, and conceptual image generation. Values are optional; the UI reports when a feature is not configured. Do not copy credentials from the original pipeline `.env`.
3. Start the server:

   ```powershell
   python app.py
   ```

4. Open `http://127.0.0.1:5000`.

The homepage at `/` lists documents by last-modified time, with actions to create, open, save as PDF, and delete them. “Save as PDF” opens the editor’s print dialog; choose “Save as PDF” in the browser. Documents open in the editor at `/editor/<document-id>`. Documents are stored in `data/workspace.sqlite3`. Uploaded and generated images are local under `static/uploads/` and `static/generated/`. Autosave and readability analysis work without API credentials.

## Optional local image index

Factual suggestions search Openverse and Wikimedia Commons even if no local image index exists. To use the workspace-local ChromaDB cache, install:

```powershell
python -m pip install chromadb sentence-transformers
```

The CLIP embedding model is loaded only when a local index is searched or an external image is explicitly cached. Any existing indexed image files must be placed under `data/chroma_store/extracted_images`; source directories remain read-only.

## Features

- TipTap editor with Nepali typography, headings, lists, tables, undo/redo, image upload, sizing, alignment, and drag repositioning.
- Background readability scoring using the copied grade vocabulary and orthographic/akshara scoring algorithm. Words are grouped into Primary, Intermediate, and Advanced tiers in the Readability panel without marking text in the editor; users can expand word details or analyze a selected passage independently.
- Debounced background image planning and parallel factual/conceptual acquisition. The latest suggestions and metadata are saved with their document and restored when it is reopened; active jobs remain scoped to the document that started them.
- Optional Gemini assistance for grammar, simplification, expansion, rewriting, and heading suggestions. Applying suggestions is a separate user action.
- SQLite document management and HTML, plain-text, and browser print/PDF exports.

The pinned TipTap modules are bundled locally in `static/js/editor.bundle.js`, so the editor itself does not fetch JavaScript modules from a CDN. Optional Nepali web fonts load from Google Fonts; local system font fallbacks are used when offline.

## Configuration

See `.env.example` for supported settings. Keep the local `.env` private and never commit it; `.gitignore` excludes it. `DATABASE_PATH` may be absolute or relative to this application directory.

Run the focused checks from the workspace directory:

```powershell
python -m unittest discover -s tests -v
```

To rebuild the bundled editor after changing its JavaScript sources, install Node.js and run:

```powershell
npm ci
npm run build
```
