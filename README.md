# Twiggy Genie

Twiggy Genie is an AI food-ordering assistant built with **FastAPI**, **Google GenAI (`gemini-3.8-flash`)**, **Model Context Protocol (MCP)**, and SQLite across 6 Indian cities. It enforces user diet, allergen, and budget constraints in code, previews orders before placement, streams tool and cart events over Server-Sent Events (SSE), and exposes both a REST/SSE API and an MCP endpoint.

## Key Features

- **Profile-Aware Guardrails:** Validates dishes against user diet (`veg` / `jain` / `eggetarian` / `nonveg`), allergens, and budget limits in code before and after cart updates.
- **Tool-Calling Ordering Agent (`app/agent.py`):** Uses Gemini function calling across restaurant search, menu inspection, cart management, order preview/confirmation, order tracking, and cancellation.
- **Order Confirmation Safeguards:** Previews orders (`confirmation_id`, itemized cart, total, ETA) prior to placement and requires explicit confirmation (plus secondary confirmation above `₹2,000`).
- **SSE Streaming & MCP Server (`main.py`, `app/mcp_server.py`):** Streams real-time `tool_call`, `tool_result`, `cart`, and `done` events on `/api/agent/chat/stream` while mounting MCP at `/mcp`.
- **End-to-End Evaluation Suite (`evals/run_evals.py`):** Benchmarks task success rate, constraint violations, average tool calls, latency, and estimated cost across intents in `intents.json`.

## Project Structure

```text
twiggy-genie/
├── app/
│   ├── agent.py         # Gemini tool-calling loop and SSE event stream
│   ├── auth.py          # User signup, login, bearer auth, and eval user creation
│   ├── commerce.py      # Restaurant search, menu, cart, preview, order, track, cancel
│   ├── db.py            # SQLite schema and dataset seeding
│   ├── mcp_server.py    # FastMCP server builder and tool registration
│   └── policy.py        # Diet, allergen, and budget validation rules
├── evals/
│   └── run_evals.py     # End-to-end evaluation runner and metrics reporter
├── frontend/
│   └── index.html       # Web UI served at /
├── main.py              # FastAPI application, lifespan, REST/SSE routes, and /mcp mount
├── README.md
└── ARCHITECTURE.md
```

## Local Setup

1. Install dependencies:
   ```bash
   pip install -r requirements.txt
   ```

2. Set environment variables:
   ```bash
   export GEMINI_API_KEY="your_gemini_api_key"
   export GEMINI_MODEL="gemini-3.8-flash"
   ```
   *(On Windows PowerShell, use `$env:GEMINI_API_KEY="..."` and `$env:GEMINI_MODEL="gemini-3.8-flash"`.)*

3. Run the API and MCP server:
   ```bash
   uvicorn main:app --host 0.0.0.0 --port 8000
   ```
   - Health check: `GET /health`
   - API docs: `GET /docs`
   - SSE chat endpoint: `POST /api/agent/chat/stream`
   - MCP endpoint: `/mcp`

## Getting a Test Token (MCP Auth)

Create an isolated user and obtain a bearer token via `POST /api/eval/token`:

```bash
curl -X POST http://localhost:8000/api/eval/token \
  -H "Content-Type: application/json" \
  -d '{"diet": "veg", "allergens": ["peanut"], "city": "Hyderabad", "budget": 500}'
```

Response:

```json
{
  "token": "<bearer_token>"
}
```

Pass `Authorization: Bearer <bearer_token>` when connecting to `/mcp`.

## Evaluation Results

Running `python -m evals.run_evals --limit 25 --db-path eval_twiggy.db`:

| Metric | Value |
| --- | --- |
| Intents Evaluated | 25 |
| Initial Task Success Rate | 88.0% (22/25; 25/25 after re-running transient `503`/`429` intents `5`, `11`, `25`) |
| Constraint Violations | 0 |
| Avg Tool Calls / Intent | 3.6 |
| Avg Latency | 15040.2 ms |
| Estimated Cost | $0.00625 |

## Deploying on Render

1. Push the repository to a public GitHub repo.
2. Create a new Web Service on Render connected to your GitHub repo:
   - Build Command: `pip install -r requirements.txt`
   - Start Command: `uvicorn main:app --host 0.0.0.0 --port $PORT`
3. Add environment variables in Render's dashboard:
   - `GEMINI_API_KEY`
   - `GEMINI_MODEL` (default: `gemini-3.8-flash`)
4. Deploy and verify `GET /health` returns `{"status": "ok"}`. *(Note: Render's ephemeral filesystem resets local SQLite files across restarts/deploys unless backed by a persistent disk or external database.)*


## Feature Status

- **Web UI & Streaming Chat:** Working (`/`, `POST /api/agent/chat/stream` with SSE events).
- **MCP Server & Auth:** Working (`/mcp` via Streamable HTTP with Bearer tokens from `/api/eval/token` or `/api/auth/login`).
- **Policy Guardrails & Order Flow:** Working (diet, allergen, and budget checks; cart, preview with `confirmation_id`, placement, tracking, and cancellation).
- **Evaluation Harness:** Working (`evals/run_evals.py` on `eval_twiggy.db`).

## AI Usage Log

- Used AI assistance during development and deployment to help structure documentation, debug Render/MCP setup issues (pinning `mcp<2` and configuring transport host settings), and verify MCP tool flows.