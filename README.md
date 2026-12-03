# Repository Intelligence MCP

A local MCP server for reading and analyzing code and text files in a configured repository. It exposes file discovery, bounded file reads, text search, symbol lookup, import/dependency analysis, and change impact analysis. JavaScript and TypeScript receive Tree-sitter symbol and import parsing; additional common source, markup, configuration, and text extensions are available for listing, reading, and search.

## Start here: the browser UI

Chat with Qwen and add documents to the knowledge base from one page:

```powershell
uv sync --extra rag --extra ui
uv run --extra rag --extra ui repo-intelligence-ui
```

Open http://127.0.0.1:8765. The top bar shows whether Ollama, the Cumulus permit server and the index are reachable.

- **Chat with Qwen** uses the same tools as the terminal client. Each answer lists the tools it used.
- **Knowledge base** has two sections. Drop acts into **Acts**: they are split at each "§" heading and take their in-force dates from the form. Drop court decisions into **Court rulings**: they are split into passages and take a court name, case number and decision date. Each file is embedded with the same model as the existing index and stored in the Chroma collection, so Qwen can use it straight away. Uploading the same file under the same name again replaces its passages instead of adding copies. Originals are kept under `Data/uploads/`.
- Scanned PDFs have no text layer. Run OCR on them first.

The page listens on 127.0.0.1 only and has no login, so keep it on your own computer. Set `REPO_INTELLIGENCE_UI_PORT` to change the port.

## Permits from the Cumulus server

The local server reads felling notices from the hosted Cumulus permit server, `https://cumulus-mcp.fly.dev/mcp` (built from `mcp/` in the eko-guard repository). No setup is needed. The first call after a quiet period can take a few seconds while the hosted server wakes up; the client retries once.

To use a Cumulus server running on your own computer instead (for example `npm start` in `mcp/`, port 8787):

```powershell
$env:CUMULUS_MCP_URL = 'http://localhost:8787/mcp'
```

Five tools call it. `cumulus_permit_legal_context` is the one to use for a notice number: it returns the notice's facts together with the acts and court decisions in the local legal index that bear on it, grouped separately, with the approval date used to pick the act version. The other four are `cumulus_get_permit`, `cumulus_assess_permit`, `cumulus_search_notices` and `cumulus_scan_recent_notices`. The two search tools take the same filters as the Cumulus map: place (area, village, or coordinates with a radius), approval dates, felling types (LR, HR, AR, UR), size per stand, archive on or off, and sort order. The scan tool covers the last N days in an area or place. Invalid filters are refused locally before anything is sent.

In the browser chat, a question that contains a notice number (8 to 12 digits) gets a fixed report, built without the model: the permit's details, the text of each act its reason cites (read from the index by act and section), other matches, and court rulings that contain the permit number as a whole number (each with its source file). If the permit is not in the Cumulus register, the report says so and stops there. The reason is the first 400 characters Cumulus returns, so a citation later in a long reason can be missed. Their results come from the public register, not from the legal corpus. The look-first rank is a work-list order, not a finding that a notice is unlawful. Notice numbers and place or area names are sent to the Cumulus server. If it cannot be reached after one retry, a tool returns `"status": "not checked"` with an error. It never returns an empty result in that case.

## Choose the local repository

The default repository is the included `demo-repository`. To use another local folder, set `REPO_INTELLIGENCE_ROOT` to its absolute path before starting the server.

PowerShell example:

```powershell
$env:REPO_INTELLIGENCE_ROOT = 'C:\path\to\your\repository'
uv run repo-intelligence-mcp
```

The server uses stdio transport for MCP clients. Start it from the project environment or configure your MCP client to launch the `repo-intelligence-mcp` command with the project environment available.

All file tools are confined to the configured repository root. Common credential files and private-key folders are blocked, and reads are limited to UTF-8 text files no larger than 1 MB. The scanner skips common generated/dependency directories.

## Optional AI provider

`ask_ai` uses an OpenAI-compatible chat-completions endpoint. Configure these environment variables before starting the server:

```powershell
$env:AI_API_KEY = 'your-provider-key'
$env:AI_MODEL = 'your-model-name'
# Optional; defaults to https://api.openai.com/v1
$env:AI_BASE_URL = 'https://api.openai.com/v1'
```

You may point `AI_BASE_URL` at another provider that implements `/chat/completions`, including a compatible local endpoint. Without a key and model, AI calls return a setup message and make no network request. `ask_ai` sends only the prompt and any file paths explicitly supplied to that call; selected file contents are sent to the configured endpoint. Context is limited to 10 files and 60,000 characters per call. Do not attach sensitive material unless you intend to share it with that provider.

## Current analysis limits

Repository-wide symbol definitions, reference candidates, and dependency graphs are built when the server starts. Call `refresh_repository_index` after changing files to rebuild the symbol and dependency indexes without restarting the server. Semantic reference resolution is not implemented; reference results are syntax-based candidates. Tree-sitter analysis and local import resolution currently cover JavaScript and TypeScript, while broader-language support is limited to file discovery, reading, and text search.

## External data and local retrieval adapters

Set `REPO_INTELLIGENCE_DATA_SOURCES` to a JSON object of named source settings
to enable multiple online connectors. Each source supports its own URL, headers,
timeout, retry count, and optional page/page-size query parameter names. For
example:

```powershell
$env:REPO_INTELLIGENCE_DATA_SOURCES = '{"catalog":{"url":"https://data.example/api/records","timeout":10,"retries":2,"page_param":"page","page_size_param":"limit","max_pages":5},"archive":{"url":"https://archive.example/items","headers":{"Authorization":"Bearer your-token"}}}'
```

Call `fetch_external_records` with `source="catalog"` or `source="archive"`.
The legacy `REPO_INTELLIGENCE_DATA_URL` and `REPO_INTELLIGENCE_DATA_HEADERS`
variables remain supported as the default `configured-source`. The connector
accepts JSON arrays, common `results`/`data`
wrappers, single JSON objects, and GeoJSON Features or FeatureCollections. Each
record is returned in a stable envelope with `id`, `source`, `retrieved_at`,
`attributes`, optional `geometry`, and `source_url`; original source fields are
preserved under `attributes`. Responses are limited to 2 MB and 1,000 records.
For a single authenticated endpoint, set `REPO_INTELLIGENCE_DATA_HEADERS` to a JSON
object of HTTP header names and values. Keep credentials in environment
variables or a secret manager rather than repository files:

```powershell
$env:REPO_INTELLIGENCE_DATA_HEADERS = '{"Authorization":"Bearer your-token"}'
```

To connect a local vector/RAG corpus, set `REPO_INTELLIGENCE_RETRIEVER` to a
Python factory in `module:factory` form. The factory returns an object with
`search(query, limit=...)`, which returns passages containing `text` and
`source`, with optional `score` and `metadata`. The MCP exposes this through
`search_local_knowledge`. `answer_with_local_knowledge` retrieves bounded
passages, asks the configured AI provider to answer from that evidence, and
returns the cited source passages with the answer so claims can be checked. It
requires both a retriever and the optional AI provider configuration above; the
vector store and corpus remain local and are implemented by the configured
adapter, not by an external MCP server.

### ChromaDB adapter

The optional built-in Chroma adapter can query a collection indexed by your own
ingestion script. Install its dependencies with `uv sync --extra rag`, then set
the database folder, collection name, and the same embedding model used during
ingestion. For example, in PowerShell:

```powershell
$env:REPO_INTELLIGENCE_RETRIEVER = 'app.knowledge.chroma_adapter:create_retriever'
$env:REPO_INTELLIGENCE_CHROMA_PATH = 'C:\path\to\RAG\Data\chroma_db'
$env:REPO_INTELLIGENCE_CHROMA_COLLECTION = 'documents'
$env:REPO_INTELLIGENCE_EMBEDDING_MODEL = 'sentence-transformers/paraphrase-multilingual-MiniLM-L12-v2'
$env:AI_API_KEY = 'ollama'
$env:AI_MODEL = 'qwen2.5'
$env:AI_BASE_URL = 'http://localhost:11434/v1'
uv run repo-intelligence-mcp
```

The adapter embeds each search query with the configured SentenceTransformer
model, matching the model used by the ingestion scripts. `AI_MODEL` must match a
model installed in Ollama. The MCP tools only read the collection. Files are added
through the browser UI, which writes to the same collection.

The default collection is `estonian_forestry_laws_v2`, built by `RAG/ingest.py`
with in-force dates for each act. The older `estonian_forestry_laws` collection
still exists but has no dates, so date filters return nothing from it.

`search_local_knowledge` takes two optional filters:

- `act`: returns only passages whose `act` metadata matches exactly, such as `Metsaseadus`.
- `in_force_on`: a `YYYY-MM-DD` date. Keeps acts whose `effective_from` and `effective_to` cover that date. Records with no `effective_from` are dropped, so an index built before those fields existed returns nothing for this filter. Supreme Court decisions have no in-force dates in the source and are never date-filtered.

The date check runs after the vector search, so a date-filtered query fetches up to 10 times the limit (at least 50 candidates) and may return fewer passages than requested. The response echoes the filters it applied.

### Chat directly with Qwen using MCP tools

To have Qwen choose and call MCP tools during a conversation, start the
interactive client instead of launching the MCP server directly. By default,
the client uses `~/OneDrive/Desktop/Projects/RAG/Data/chroma_db`, the
`estonian_forestry_laws_v2` collection, and the embedding model above. Override
these with the `REPO_INTELLIGENCE_CHROMA_*` and
`REPO_INTELLIGENCE_EMBEDDING_MODEL` environment variables if your paths differ.
The browser UI (above) uses the same settings and offers the same chat.

```powershell
ollama pull qwen3:8b
uv sync --extra rag
uv run --extra rag repo-intelligence-qwen
```

The client connects to Ollama and starts the MCP server as a child process using
the same Python environment and inherited configuration. Type questions at the
`You:` prompt; Qwen can call the advertised tools, inspect their results, and
reply in the same conversation. Enter `/clear` to reset chat history or `/exit`
to quit. Ollama must be running locally. The first retrieval may also download
the configured SentenceTransformer embedding model if it is not cached yet.

Example configuration:

```powershell
$env:REPO_INTELLIGENCE_DATA_URL = 'https://data.example/api/records'
$env:REPO_INTELLIGENCE_RETRIEVER = 'my_rag_adapter:create_retriever'
uv run repo-intelligence-mcp
```

Pagination uses bounded page-number query parameters configured per source; at
most 100 pages and 1,000 records are fetched per call. Network errors, HTTP 429,
and server errors are retried with a capped delay; numeric `Retry-After` values
are honored up to 30 seconds. Each response remains limited to 2 MB.
