# AI providers

Vaundro's AI (themes, interview summaries, answers with quotes) runs on a model you choose:

| Provider setting | What it talks to | Key |
|---|---|---|
| `anthropic` (default) | Claude, through Anthropic's API | Required |
| `openai` | Any server with an OpenAI-compatible chat completions API: Ollama, vLLM, LM Studio, llama.cpp's `llama-server`, LocalAI, LiteLLM, and hosted ones such as OpenAI, OpenRouter, Groq, Mistral, DeepSeek or Gemini's OpenAI-compatible endpoint | Optional (local servers usually need none) |
| `azure` | Azure OpenAI (Azure AI Foundry) | Required |

With transcription on your own server ([transcription.md](transcription.md)) and a model on
your own machine, **no interview text leaves your network**.

You can set AI up in two places:

- **Per workspace**: the workspace page, **AI settings** (owners only). Choose the provider,
  enter the server's address, the model, and a key if the server needs one.
- **Server-wide**: environment variables (below). Every workspace without its own settings uses them.

Nothing is sent until someone clicks an AI button. Results are saved, so reading them again
costs nothing.

## Ollama on the same machine

1. Install [Ollama](https://ollama.com) and pull a model:

   ```sh
   ollama pull qwen3:8b
   ```

2. Point Vaundro at it. Server-wide, in `.env`:

   ```sh
   AI_PROVIDER=openai
   AI_BASE_URL=http://localhost:11434/v1
   AI_MODEL=qwen3:8b
   ```

   Or per workspace: **AI settings** → provider **OpenAI-compatible server**, base URL
   `http://localhost:11434/v1`, model `qwen3:8b`, key empty.

**Vaundro in Docker, Ollama on the host:** inside the container, `localhost` is the container
itself. Use `http://host.docker.internal:11434/v1` and add this to the `api` service in
`docker-compose.yml` (needed on Linux; Docker Desktop has it already):

```yaml
    extra_hosts:
      - "host.docker.internal:host-gateway"
```

Ollama listens only on 127.0.0.1 by default. If Vaundro can't reach it from a container, start
Ollama with `OLLAMA_HOST=0.0.0.0` and keep port 11434 closed to the internet (Ollama has no
password).

**Ollama in the same Compose project:** add a service and use its name as the host:

```yaml
  ollama:
    image: ollama/ollama
    volumes:
      - ollama:/root/.ollama
# and under volumes:  ollama:
```

```sh
AI_BASE_URL=http://ollama:11434/v1
docker compose exec ollama ollama pull qwen3:8b
```

## Other servers

| Server | Base URL | Model |
|---|---|---|
| vLLM (`vllm serve MODEL`) | `http://HOST:8000/v1` | The name it serves, e.g. `Qwen/Qwen3-8B` |
| LM Studio (Developer → Start server) | `http://HOST:1234/v1` | The model's identifier in LM Studio |
| llama.cpp `llama-server` | `http://HOST:8080/v1` | Any name (it serves one model) |
| OpenAI | `https://api.openai.com/v1` (the default when the base URL is empty server-wide) | e.g. `gpt-5-mini` |
| OpenRouter | `https://openrouter.ai/api/v1` | e.g. `meta-llama/llama-3.3-70b-instruct` |

A base URL usually ends in `/v1`. If you paste one that ends in `/chat/completions`, Vaundro trims it.

## Azure OpenAI

You need the resource endpoint and a **deployment** (Azure AI Foundry → Deployments). The
deployment name is what Vaundro calls the model.

- **Endpoint**: `https://NAME.openai.azure.com` (or `…cognitiveservices.azure.com`,
  `…services.ai.azure.com`, or a gateway such as API Management in front of them). You can
  also paste the whole target URL Azure shows; Vaundro takes the endpoint, the deployment name
  and the API version from it.
- **Deployment name**: e.g. `gpt-4o-research`.
- **API version**: leave empty to use Azure's v1 API (`/openai/v1/chat/completions`). If your
  resource doesn't have it yet, enter a version such as `2024-10-21`, and Vaundro uses the
  older `/openai/deployments/NAME/chat/completions?api-version=…` address. Structured output
  needs `2024-08-01-preview` or later; with older versions Vaundro falls back to plain JSON.
- **Key**: one of the resource's keys (sent in the `api-key` header). Signing in with Microsoft
  Entra ID instead of a key is not supported yet.

Server-wide:

```sh
AI_PROVIDER=azure
AI_BASE_URL=https://NAME.openai.azure.com
AI_MODEL=gpt-4o-research          # the deployment name
AI_API_KEY=...                    # or AZURE_OPENAI_API_KEY
# AI_API_VERSION=2024-10-21       # only for the older deployment URLs
```

## AWS Bedrock, Google Vertex AI and other APIs: through LiteLLM

Bedrock and Vertex AI don't speak the OpenAI API. Run the [LiteLLM proxy](https://docs.litellm.ai/docs/simple_proxy)
next to Vaundro: it accepts OpenAI-style requests and forwards them to more than 100 providers,
with the cloud's own credentials.

`litellm.yaml`:

```yaml
model_list:
  - model_name: research-model            # the name Vaundro will use
    litellm_params:
      model: bedrock/YOUR-BEDROCK-MODEL-ID   # a model id enabled in your account, from the Bedrock console
      aws_region_name: eu-central-1
general_settings:
  master_key: sk-choose-a-long-random-value   # Vaundro sends this as its key
```

```sh
docker run -d --name litellm -p 4000:4000 \
  -v $PWD/litellm.yaml:/app/config.yaml \
  -e AWS_ACCESS_KEY_ID -e AWS_SECRET_ACCESS_KEY \
  ghcr.io/berriai/litellm:main-stable --config /app/config.yaml
```

Then in Vaundro: provider `openai`, base URL `http://HOST:4000/v1`, model `research-model`, key
the `master_key`. Use an IAM role or user that may only call `bedrock:InvokeModel` on the models
you listed. For Vertex AI use `model: vertex_ai/...` with `vertex_project` and `vertex_location`;
LiteLLM's documentation lists every provider.

Check the model ids and the LiteLLM image tag against LiteLLM's and your cloud's current
documentation; both change often.

## Which model?

Vaundro asks for JSON in a fixed shape and quotes copied word for word. Larger models do this
well. Small ones (under about 7B parameters) more often answer in the wrong shape or bend quotes.

What Vaundro does about it:

- Every answer is checked against the expected shape. A wrong shape is an error ("answered in
  the wrong format"), and nothing is saved. Try again, or use a larger model.
- Every quote is looked up in the transcript. A quote that isn't there is shown with a warning
  and can't be saved as a highlight; answers and summaries say how many quotes weren't found.
  A real quote under the wrong passage number is still found.
- A theme that points at none of the project's highlights is left out (and the page says so).
- Reasoning models' `<think>…</think>` text and code fences around the JSON are ignored.

Two more practical points:

- **Context window**: the Q&A step sends whole interviews, up to `AI_MAX_INPUT_CHARS` (400,000
  characters by default, roughly 100,000 tokens). Many local setups default to a much smaller
  window (Ollama: 4,096 tokens on older versions), which cuts the interviews off. Raise the
  model's context (`OLLAMA_CONTEXT_LENGTH=32768`, or `num_ctx` in a Modelfile) and lower
  `AI_MAX_INPUT_CHARS` to match, roughly 3 characters per token.
- **Speed**: a local model on a CPU can take minutes per answer. `AI_TIMEOUT_SECONDS`
  (default 600) is how long Vaundro waits.

## Settings

| Variable | Default | Meaning |
|---|---|---|
| `AI_PROVIDER` | `anthropic` | `anthropic`, `openai`, `azure`, or `fake` for offline demos and tests |
| `AI_BASE_URL` | none | `openai`: the server, e.g. `http://localhost:11434/v1` (empty = `https://api.openai.com/v1`). `azure`: the resource endpoint |
| `AI_MODEL` | `claude-opus-5-5` for `anthropic` | Model name; for `azure` the deployment name. Required for `openai` and `azure` |
| `AI_API_KEY` | none | Server-wide key. Falls back to `ANTHROPIC_API_KEY`, `OPENAI_API_KEY` or `AZURE_OPENAI_API_KEY` |
| `AI_API_VERSION` | none | `azure` only: set for the older deployment URLs |
| `AI_TIMEOUT_SECONDS` | `600` | How long to wait for one answer (`openai`, `azure`) |
| `AI_ALLOW_PRIVATE_URLS` | yes when self-hosted, no when `HOSTED=true` | Whether a workspace may point AI at a private or local address |

## Keys and addresses

- Keys are encrypted at rest with `SECRET_KEY`, never shown again (only the last four
  characters), never logged, and never written to the activity log. The log records the
  provider, model and server address of each change.
- A key stays with the server it was given for. Changing a workspace's provider or server
  address removes its saved key unless a new one is entered with the change, and the server-wide
  key is never sent to a server that a workspace chose.
- Vaundro doesn't follow redirects from an AI server, so a request (and its key) can't be
  sent on somewhere else. Use the final address as the base URL.
- On a shared, hosted instance (`HOSTED=true`), workspaces can't point AI at private, loopback or
  link-local addresses, so the AI setting can't be used to reach the server's own network. The
  check runs when the setting is saved and before every request. The server-wide `AI_BASE_URL`
  is the operator's choice and isn't checked.
- A hosted Vaundro can't reach a model on your laptop or office network. For local AI, self-host.
