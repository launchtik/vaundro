# Questions people ask

Short answers, with a link to the page that says more.

## The product

**What is Vaundro?**
A place to keep customer interviews and what you learn from them: transcripts, highlights,
tags, search, reports and decision notes, with AI that quotes your interviews. It is open
source (AGPL-3.0) and does what a research repository such as Dovetail does, on your own server
or on the hosted service.

**Is it really free to self-host?**
Yes, with every feature, no member limits and no licence key. You pay for your own server and,
if you use AI, your AI provider. The hosted plans are for teams that don't want to run a server.

**What's the difference between self-hosted and hosted?**
The code is the same. Hosted adds plans with limits (editors, transcription hours, API
requests), billing, and a few features only on Team and Business
([hosted-guide.md](hosted-guide.md#plans-and-limits)). Self-hosted has no plans: everything is
on, and you run the backups, updates and security yourself.

**When did the hosted plans open?**
20 December 2026. The [roadmap](https://vaundro.com/roadmap) has the current state.

**Can I try it without installing anything?**
Yes, at https://demo.vaundro.com: a sample workspace with made-up interviews and prepared AI
answers. Uploads are off there, and each demo copy is deleted after 24 hours.

## AI

**Does Vaundro charge for AI?**
No. Vaundro has no AI credits. You add your own key (Anthropic, OpenAI, Azure OpenAI or any
OpenAI-compatible service) and your provider bills you directly
([ai-providers.md](ai-providers.md)).

**Can AI run without my interviews leaving my network?**
When you self-host, yes: point Vaundro at a local model (Ollama, vLLM, LM Studio, llama.cpp)
and turn on transcription on the same server ([local-ai.md](local-ai.md)). The hosted service
can't reach a model on your own network.

**Can I trust the quotes in AI answers?**
Every quote is checked against your transcripts. Quotes that aren't found are counted and
shown, and themes that point at no highlight are left out. Smaller local models get more of
these; the answer tells you when they do.

**Does Vaundro use my interviews to train a model?**
No. Vaundro has no model of its own. What your AI provider does with text you send it depends
on that provider's terms.

## Transcription

**Can it turn recordings into transcripts?**
Yes, on the server's own processor, no GPU, with speakers told apart. The recording is deleted
once the transcript is made ([transcription.md](transcription.md)).

**How long does it take?**
On a 2-vCPU server with the default model, an hour of audio took about 28 minutes in our tests
in December 2026. It is faster on a bigger machine.

**Which languages?**
The default model (`whisper-turbo`) handles 99 languages. Our accuracy checks are on English
only; other languages work but we haven't measured how well.

**What files?**
Most audio and video: `.mp3`, `.m4a`, `.wav`, `.mp4`, `.mov`, `.webm` and others. On the hosted
service, up to 100 MB and 2 hours per file: upload the audio rather than the video where you
can.

## Moving in and out

**Can I bring my Dovetail data?**
Transcripts (as `.vtt` files) and highlights with their tags (Dovetail's highlights CSV). The
highlights import hasn't been tried on a real Dovetail export yet, so check the preview before
importing. Dovetail's notes, docs, insights and video can't be exported from Dovetail
([imports.md](imports.md#from-dovetail)).

**Does it connect to Zoom, Teams or my note-taker?**
Not directly. Download or copy the transcript and upload or paste it; Vaundro reads the
formats of Zoom, Teams, Meet, Otter, Fireflies, Grain and others
([recorder-formats.md](recorder-formats.md)).

**Can I leave, and take everything with me?**
Yes. Owners export a whole workspace as a zip on every plan, also after a plan has ended. The
zip imports into another Vaundro, hosted or self-hosted ([export-import.md](export-import.md)).

**What happens if I stop paying?**
The workspace becomes read-only. Nothing is deleted: everyone can still read and search, and
owners can export or delete it ([hosted-guide.md](hosted-guide.md#when-a-plan-ends-or-gets-smaller)).

## Security and privacy

**Where is hosted data stored?**
On Railway, in the United States (US East). Railway encrypts stored data, including the
database's disk, with AES-256. The [data page](https://vaundro.com/data) has the details.

**Who at Vaundro can read my interviews?**
The operator's dashboard shows numbers (customers, usage, server health) and no interview
content, and a support request carries only what you write in it. Whoever runs a hosted
database can technically read it, as with any hosted service. If that rules hosted out for
you, self-host: then nobody but you has the data.

**Is there single sign-on?**
Not yet. It is planned for the Business plan. Today there is email and password with optional
two-factor sign-in, which owners on Team and Business can require.

**Is there SOC 2 or a similar report?**
No.

**Does self-hosted Vaundro phone home?**
No telemetry, analytics or update checks. It contacts outside services only when you set them
up: your AI provider, the speech model download, email, error reports (Sentry, off by default),
backups and billing.

## Claude and other assistants

**Can Claude read my interviews?**
Yes, through Vaundro's read-only MCP server, with an API token you create. Claude sees what
your account sees and can't change anything ([mcp.md](mcp.md)).

**Is there an API?**
Yes, a JSON API under `/api/v1` with read or write tokens ([api.md](api.md)).

## Something else

See [troubleshooting.md](troubleshooting.md) for error messages, or write to hello@vaundro.com.
