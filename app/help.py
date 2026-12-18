"""In-app help for the errors people can fix themselves (master plan step 37): AI connection errors on a
workspace's own key, and recordings that couldn't be transcribed.

Each topic has a short title, what it means in plain words, and the fixes to try in order. The same topics
show in two places: next to the error where it happens (the notice after an AI request, a failed recording on
the project page) and on the help page, /help, where each topic has its own anchor (/help#ai-bad-key).

AI errors carry their topic (``AIError.help``, set where the provider's answer is read). Transcription errors
are stored on the job as text, so ``for_transcription`` matches the messages app/transcription/ writes; a test
checks that every one of them finds a topic.
"""
from __future__ import annotations

from dataclasses import dataclass


@dataclass(frozen=True)
class Topic:
    key: str
    group: str            # "ai" or "transcription"
    title: str
    means: str
    fixes: tuple[str, ...]
    owner_only: bool = False  # the fixes need a workspace owner (AI settings)


AI_SETTINGS = "An owner changes this in the workspace's AI settings, on the workspace page."

TOPICS: dict[str, Topic] = {t.key: t for t in (
    # --- AI on your own key -----------------------------------------------------------------------------
    Topic("ai-not-set-up", "ai", "AI isn't set up yet",
          "Vaundro uses your team's own AI key. This workspace has none, and the server has no key of its own.",
          ("Add an API key from Anthropic, OpenAI, Azure OpenAI or another OpenAI-compatible server in the "
           "workspace's AI settings.",
           "On a self-hosted server, the person who runs it can instead set AI_API_KEY for every workspace."),
          owner_only=True),
    Topic("ai-bad-key", "ai", "The API key was rejected",
          "The AI provider didn't accept the key. It may have a typo, have been deleted or rotated, or belong to "
          "another provider than the one chosen.",
          ("Copy the key again from the provider's dashboard and paste it in again, with no spaces around it.",
           "Check that the provider chosen in AI settings is the one the key comes from. An Anthropic key starts "
           "with sk-ant-.",
           "If the key was deleted or rotated, make a new one and save it."),
          owner_only=True),
    Topic("ai-no-access", "ai", "The key can't use this model",
          "The key works, but the provider doesn't let it use the chosen model. Some models need a higher usage "
          "tier, or an organization setting that allows them.",
          ("Choose a model the key can use in AI settings, or leave the model empty for the default.",
           "Check the key's permissions or project limits in the provider's dashboard."),
          owner_only=True),
    Topic("ai-no-credit", "ai", "The key's account has no credit",
          "The provider refused the request because the account behind the key has run out of credit, or has no "
          "payment method. Vaundro doesn't charge for AI: the provider bills your team directly.",
          ("Add credit or a payment method in the provider's billing settings, then try again.",
           "Check the account's monthly spending limit: when it's reached, requests stop until next month.",
           "Or save a key from another account in AI settings."),
          owner_only=True),
    Topic("ai-rate-limit", "ai", "Too many requests at once",
          "The provider limits how many requests a key can make each minute. Large projects send long requests, "
          "which count more.",
          ("Wait a minute and try again.",
           "If it keeps happening, ask for a higher limit in the provider's dashboard, or run AI on a smaller "
           "project or one interview at a time.")),
    Topic("ai-model-not-found", "ai", "The model wasn't found",
          "The provider has no model with the name in AI settings. Model names change when providers retire old "
          "ones.",
          ("Check the model name in AI settings against the provider's list of models, or leave it empty for "
           "the default.",
           "For Ollama, LM Studio or vLLM: check the model is downloaded on that server, and that the base URL "
           "ends in /v1."),
          owner_only=True),
    Topic("ai-provider-down", "ai", "The AI provider couldn't be reached",
          "The request didn't get an answer: the provider may be busy or down, or the server's connection to it "
          "failed. Your key and settings are probably fine.",
          ("Try again in a few minutes.",
           "Check the provider's status page.",
           "For your own AI server (Ollama, vLLM, Azure): check that it's running and reachable from Vaundro's "
           "server at the base URL in AI settings.")),
    Topic("ai-bad-request", "ai", "The AI server refused the request",
          "The server answered that something in the request was wrong. Its own words follow the error, when it "
          "gave any.",
          ("Read what the server said. It often names a setting, such as a model that doesn't accept JSON "
           "answers.",
           "Try a different model in AI settings.",
           "If the request is very large, run AI on a smaller project or one interview at a time.")),
    Topic("ai-declined", "ai", "The model declined",
          "The model chose not to answer this request. That's rare for research questions, and usually comes "
          "from wording that reads like something else.",
          ("Rephrase the question and try again.",
           "Try another model in AI settings.")),
    Topic("ai-too-long", "ai", "The answer got cut off",
          "The answer was longer than the model is allowed to write in one go, so nothing was saved.",
          ("Ask a narrower question, or run themes on a smaller project.",
           "With a local model, choose one with a larger context window.")),
    Topic("ai-bad-answer", "ai", "The answer came back in the wrong shape",
          "Vaundro asks for answers in a set format so every quote can be checked. This answer wasn't in that "
          "format, so nothing was saved rather than guessing.",
          ("Try again: it's often a one-off.",
           "Smaller local models do this more often. A larger model usually fixes it.")),
    # --- transcription ----------------------------------------------------------------------------------
    Topic("tx-not-audio", "transcription", "The file isn't a recording",
          "Vaundro couldn't open the file as audio or video. It may be a different kind of file, damaged, or a "
          "format the server can't read.",
          ("Export the recording again as MP3, M4A, WAV or MP4 and upload that.",
           "If it's a transcript rather than a recording (VTT, SRT, TXT, DOCX), upload it as a transcript "
           "instead.")),
    Topic("tx-no-sound", "transcription", "The file has no sound",
          "The file opened, but has no sound track: a screen recording without audio, for example.",
          ("Check the recording plays with sound on your computer.",
           "Export it again with audio turned on, then upload it again.")),
    Topic("tx-too-long", "transcription", "The recording is too long for this server",
          "This server sets a limit on how long one recording can be.",
          ("Split the recording into parts and upload each one.",
           "On a self-hosted server, whoever runs it can raise TRANSCRIBE_MAX_MINUTES.")),
    Topic("tx-unreadable", "transcription", "The sound couldn't be read",
          "The file has a sound track, but it couldn't be decoded. The file may be damaged or cut short.",
          ("Play the file to check it's complete.",
           "Export or convert it again, for example to MP3 or WAV, and upload that.")),
    Topic("tx-silent", "transcription", "No speech was found",
          "The recording is very short, silent, or the voices are too quiet to pick up.",
          ("Check the recording plays and you can hear the people speaking.",
           "If the microphone was muted or the wrong input was recorded, use another copy of the recording.")),
    Topic("tx-stopped", "transcription", "The transcription stopped before finishing",
          "The transcription was interrupted twice, usually because the server ran out of memory on a long "
          "recording.",
          ("Try a shorter recording, or split this one into parts.",
           "If short recordings fail too, open a support request.")),
    Topic("tx-upload", "transcription", "The upload didn't finish",
          "The connection dropped or the server restarted while the file was being uploaded.",
          ("Upload the recording again.",
           "On a slow connection, try a smaller file: MP3 or M4A rather than video.")),
    Topic("tx-model", "transcription", "The speech model isn't ready",
          "The server couldn't download or check its speech model, so nothing could be transcribed. Your "
          "recording is fine.",
          ("Try again later.",
           "If it keeps failing, open a support request: whoever runs the server needs to look at its log.")),
    Topic("tx-other", "transcription", "Something went wrong while transcribing",
          "An unexpected error stopped the transcription. The details are in the server's log.",
          ("Upload the recording again: it may work the second time.",
           "If it fails again, open a support request and say which recording it was.")),
)}

GROUPS = (("ai", "AI on your own key"), ("transcription", "Recordings and transcription"))

# The words each transcription message starts with or contains (app/transcription/engine.py and jobs.py).
_TRANSCRIPTION = (
    ("isn't an audio or video recording", "tx-not-audio"),
    ("has no sound track", "tx-no-sound"),
    ("the limit on this server", "tx-too-long"),
    ("longer than the limit on this server", "tx-too-long"),
    ("couldn't be read", "tx-unreadable"),
    ("too short or silent", "tx-silent"),
    ("No speech was found", "tx-silent"),
    ("stopped twice before finishing", "tx-stopped"),
    ("upload didn't finish", "tx-upload"),
    ("speech model on this server", "tx-model"),
    ("Something went wrong while transcribing", "tx-other"),
)


def topic(key: str | None) -> Topic | None:
    return TOPICS.get(key or "")


def for_transcription(error: str | None) -> Topic | None:
    """The help topic for a failed recording's stored error message, or None (a held recording, say)."""
    if not error:
        return None
    for words, key in _TRANSCRIPTION:
        if words in error:
            return TOPICS[key]
    return None


def by_group() -> list[tuple[str, str, list[Topic]]]:
    return [(g, label, [t for t in TOPICS.values() if t.group == g]) for g, label in GROUPS]


def url(t: Topic) -> str:
    return f"/help#{t.key}"


# The support form's categories, in order. A category with topics shows them as things to try first.
CATEGORIES = (
    ("ai", "AI analysis"),
    ("transcription", "Recordings and transcription"),
    ("billing", "Plans and billing"),
    ("account", "Signing in and my account"),
    ("other", "Something else"),
)
CATEGORY_LABELS = dict(CATEGORIES)


def suggestions(category: str) -> list[Topic]:
    return [t for t in TOPICS.values() if t.group == category]
