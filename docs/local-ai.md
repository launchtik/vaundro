# Local AI

Vaundro's AI can run on a model on your own machine or network, such as Ollama, vLLM,
LM Studio or llama.cpp. With a local model and [transcription on your own
server](transcription.md), **no interview text leaves your network**: the app, the
database, the model and the speech models all run on machines you control. See
[the data page](https://vaundro.com/data#local-ai) for what stays where.

Vaundro talks to local servers through their OpenAI-compatible API, as provider `openai`
with the server's address. Hosted APIs (Anthropic, OpenAI, Azure and others) are in
[ai-providers.md](ai-providers.md); every setting is in [configuration.md](configuration.md#ai).

We have tested this against a stand-in server that answers like these servers' API, not yet
against a real local model. Tell us how it goes at hello@vaundro.com.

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
itself. Use `http://host.docker.internal:11434/v1`. The `docker-compose.yml` in this
repository already maps that name to the host, on Linux too.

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
## Other local servers

| Server | Base URL | Model |
|---|---|---|
| vLLM (`vllm serve MODEL`) | `http://HOST:8000/v1` | The name it serves, e.g. `Qwen/Qwen3-8B` |
| LM Studio (Developer → Start server) | `http://HOST:1234/v1` | The model's identifier in LM Studio |
| llama.cpp `llama-server` | `http://HOST:8080/v1` | Any name (it serves one model) |

A base URL usually ends in `/v1`. If you paste one that ends in `/chat/completions`, Vaundro trims it.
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
