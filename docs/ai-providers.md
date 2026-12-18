# AI providers

Vaundro's AI (themes, interview summaries, answers with quotes) runs on a model you choose:

| Provider setting | What it talks to | Key |
|---|---|---|
| `anthropic` (default) | Claude, through Anthropic's API | Required |
| `openai` | Any server with an OpenAI-compatible chat completions API: Ollama, vLLM, LM Studio, llama.cpp's `llama-server`, LocalAI, LiteLLM, and hosted ones such as OpenAI, OpenRouter, Groq, Mistral, DeepSeek or Gemini's OpenAI-compatible endpoint | Optional (local servers usually need none) |
| `azure` | Azure OpenAI (Azure AI Foundry) | Required |

With transcription on your own server ([transcription.md](transcription.md)) and a model on
your own machine ([local-ai.md](local-ai.md)), **no interview text leaves your network**.

You can set AI up in two places:

- **Per workspace**: the workspace page, **AI settings** (owners only). Choose the provider,
  enter the server's address, the model, and a key if the server needs one.
- **Server-wide**: environment variables in `.env` ([configuration.md](configuration.md#ai)). Every workspace without its own settings uses them.

Nothing is sent until someone clicks an AI button, unless an owner turns on suggested tags for new
interviews ([tag-suggestions.md](tag-suggestions.md)). Results are saved, so reading them again
costs nothing.

## Anthropic

The default. Create a key in Anthropic's console and either paste it in a workspace's
**AI settings** or set it for the whole server in `.env`:

```sh
AI_API_KEY=sk-ant-...             # or ANTHROPIC_API_KEY
# AI_MODEL=claude-opus-5-5        # the default
# AI_EFFORT=medium                # low, medium, high, xhigh or max
```

## Hosted OpenAI-compatible APIs

| Service | Base URL | Model |
|---|---|---|
| OpenAI | `https://api.openai.com/v1` (the default when the base URL is empty server-wide) | e.g. `gpt-5-mini` |
| OpenRouter | `https://openrouter.ai/api/v1` | e.g. `meta-llama/llama-3.3-70b-instruct` |

A base URL usually ends in `/v1`. If you paste one that ends in `/chat/completions`, Vaundro trims it.

For a model on your own machine (Ollama, vLLM, LM Studio, llama.cpp), see
[local-ai.md](local-ai.md).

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
## Settings

Every AI setting (`AI_PROVIDER`, `AI_API_KEY`, `AI_MODEL`, `AI_BASE_URL`, `AI_API_VERSION`,
`AI_TIMEOUT_SECONDS`, `AI_ALLOW_PRIVATE_URLS`, `AI_EFFORT`, `AI_MAX_INPUT_CHARS`) is in
[configuration.md](configuration.md#ai). Which model to choose, and context windows, are in
[local-ai.md](local-ai.md#which-model).

## What is sent

Nothing goes to a provider until someone presses an AI button, or an owner has turned on suggested
tags for new interviews. Then Vaundro sends the interview text that the request needs: a project's
highlights for themes, one transcript for a summary, one transcript with the project's tag names and
descriptions and its highlights for suggested tags, whole transcripts for a question, and the highlights and transcripts of the chosen
projects for a question across projects or an evidence check (only projects the person asking can see). The [data page](https://vaundro.com/data#external-ai)
lists exactly what is in each request.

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
