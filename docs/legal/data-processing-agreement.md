# Vaundro Data Processing Agreement (개인정보 처리위탁 계약)

> **DRAFT — not legal advice, needs lawyer review.** Fill in every `[PLACEHOLDER]` and resolve
> every item marked **OPEN** before publishing. Written to cover PIPA Art. 26 and its Enforcement
> Decree Art. 28 and, for EU customers, GDPR Art. 28.

This Data Processing Agreement ("DPA") forms part of the Vaundro Terms of Service between the
Customer (the **controller**, 위탁자) and [BUSINESS NAME] (the **processor**, 수탁자, "we").
If the DPA and the Terms conflict on personal information, the DPA prevails.

## 1. Subject, nature and purpose

We process personal information contained in Customer Content only to provide the hosted Vaundro
service to the Customer: storing, indexing, searching, displaying, backing up and, when the
Customer's users request it, sending selected text to the Customer's chosen AI provider. Details
are in Annex 1.

## 2. Instructions

- We process Customer personal information only on the Customer's documented instructions. The
  Terms, this DPA and the Customer's use of the service's features are those instructions.
- We will not use it for our own purposes, sell it, use it to train AI models, or combine it with
  other customers' data.
- If we believe an instruction breaks the law, we will tell the Customer and may suspend that
  processing.

## 3. Customer's responsibilities

The Customer is responsible for: having a lawful basis (including any consent and notice) to
collect interview participants' information and to upload and analyze it; deciding what to
upload; choosing and contracting with its AI provider; and answering participants' requests,
with our help under §8.

## 4. Confidentiality

Only people who need access to provide the service may access Customer personal information.
Today that is the owner of [BUSINESS NAME] alone. Anyone given access will be bound to
confidentiality, and access is reviewed when it changes.

## 5. Security

We maintain the technical and managerial measures in Annex 2, meeting at least the PIPC standard
on measures to ensure the safety of personal information (개인정보의 안전성 확보조치 기준). We may
improve them but will not reduce their overall level.

## 6. Sub-processors (재위탁)

- The Customer gives general consent to the sub-processors in Annex 3 (PIPA Art. 26(6)).
- We will give at least 30 days' notice before adding or replacing a sub-processor, by email to
  workspace owners and on [SUB-PROCESSOR LIST URL]. The Customer may object on reasonable data
  protection grounds; if we cannot resolve the objection, the Customer may end the affected
  service and receive a pro-rata refund.
- We bind each sub-processor by written contract to protections no weaker than this DPA and
  remain responsible for its performance.

**Customer-chosen AI provider.** AI features send data only to the provider whose API key the
Customer adds, under the Customer's own agreement with that provider, and only when a Customer
user runs an AI action. We treat that provider as the Customer's own recipient, not as our
sub-processor, but list it in Annex 3 for transparency. **OPEN (lawyer):** confirm this
characterization under PIPA and GDPR, and whether a different text is needed.

## 7. Transfers abroad

Our hosting is located in the United States (Railway, US East region; Annex 3). The Customer
consents to processing there. Where PIPA Art. 28-8 or GDPR Chapter V requires a transfer basis or
disclosure, we will provide the information the Customer needs for its own privacy notice.
**OPEN:** decide whether EU customers need an EU region, and confirm whether they need any further
transfer terms (Korea holds an EU adequacy decision).

## 8. Help with requests and duties

Taking into account the nature of the processing, we will help the Customer:

- answer data subject requests (access, correction, deletion, suspension). The service lets the
  Customer find, edit, export and delete transcripts and highlights itself, and delete a whole
  workspace; if we receive a request
  directly, we forward it to the Customer within [5] business days and do not answer it
  ourselves unless instructed;
- carry out impact assessments and consult authorities where required; and
- meet its breach notification duties (§9).

## 9. Personal information breaches

- We will notify the Customer **without undue delay, and within 24 hours** of becoming aware of a
  breach (or a suspected breach showing signs of unauthorized access) affecting Customer personal
  information, so that the Customer can meet the 72-hour notice deadlines that apply to it.
- The notice will include, as far as known: what happened and when; categories and approximate
  number of people and records affected; likely consequences; what we have done and will do; what
  the Customer or affected people can do; and a contact. We will add information as we learn it.
- We will take reasonable steps to contain the breach and preserve evidence, including the audit
  log.
- Where the law places a notice or reporting duty on us as processor directly (PIPA Art. 26(8)
  with Art. 34), we will coordinate the content and timing with the Customer before notifying,
  unless delay would breach the law. **OPEN (lawyer):** how processor and controller notices
  should be split after the September 2026 amendment.

## 10. Audits and oversight

We will make available the information reasonably needed to show compliance with this DPA,
including this DPA's annexes, our security description and relevant audit log entries for the
Customer's workspace (owners can already read their workspace audit log in the app). The Customer
may inspect or audit once a year on 30 days' notice, at its own cost, or more often after a
breach or at an authority's request. We may meet an audit request with independent reports where
available.

## 11. Return and deletion

- While the subscription is active, workspace owners can export the whole workspace (a zip of
  transcripts, highlights, tags and AI results) and delete Customer Content, or the whole
  workspace, themselves in the app.
- When the agreement ends, the Customer has [30] days to export. We then delete Customer personal
  information within [30] days, and backups are overwritten within [N] days. On request we will
  confirm deletion in writing.
- We may keep information only where the law requires, isolated and used only for that purpose.
- Audit log and transcript access log entries naming Customer users are kept for at least 1 year
  from each event, as the security standard requires, and then deleted. They survive deletion of
  the workspace for that period.

## 12. Liability

Each party is liable for damage caused by its own breach of this DPA or of data protection law.
The limitation of liability in the Terms applies, except where the law does not allow it.
**OPEN (lawyer):** whether to carve data protection breaches out of the cap.

## 13. Term

This DPA lasts as long as we process Customer personal information.

---

## Annex 1: Details of processing

| | |
|---|---|
| Data subjects | Customer's interview participants; people mentioned in interviews; Customer's users |
| Personal information | Whatever appears in transcripts, notes, highlights and tags the Customer uploads: typically names, job titles, company names, contact details, opinions and quotes, voice-derived text. Audio and video recordings the Customer uploads for transcription, including participants' voices, kept only until the transcript is made (or the transcription fails or is cancelled) and then deleted. Customer users' names and emails as authors |
| Sensitive data | Not intended. The Customer should not upload special categories (health, beliefs, ID numbers, etc.) unless agreed in writing |
| Operations | Storage, indexing and full-text search, display, editing, deletion, backup, and transmission to the Customer's AI provider on request. Uploaded transcript files and CSVs are read and discarded; only the text, file name and highlights taken from them are stored. Speech-to-text of uploaded recordings on the Processor's own servers, where enabled; voice fingerprints used to tell speakers apart are computed in memory and not stored |
| Duration | The subscription, plus the export and deletion periods in §11 |

## Annex 2: Security measures

Measures in place in the current software (verify before publishing):

- Passwords hashed with Argon2id; browser sessions and API tokens stored only as SHA-256 hashes;
  session cookies HTTP-only, SameSite=Lax and Secure over HTTPS.
- Workspace roles (owner, editor, viewer) checked on every request; non-members cannot see that a
  workspace or project exists; read-only API tokens cannot write.
- Requests from browsers must come from the service's own origin.
- Sign-in lockout after 10 failed attempts in 15 minutes per email or IP address.
- Browser sessions end after 2 hours without activity and 30 days after sign-in at the latest.
- AI provider keys encrypted at rest; only the last four characters are ever shown.
- Append-only audit log of sign-ins (including failed and blocked attempts) and administrative
  actions (accounts, tokens, invites, role changes, member removal, AI key changes, deletions),
  with IP address; the database refuses changes, and deletion before one year.
- Append-only record of who opened each transcript's full text (web, API, MCP server, export),
  with IP address, under the same rules; workspace owners can read it in the app.
- Self-service workspace export and deletion, and account deletion.
- HTTPS on all traffic (Railway, since 12 Dec 2026); the app sets Secure cookies and HSTS because
  `BASE_URL` is https and the proxy is trusted.
- Single administrator with named personal accounts; strong second factor for server access.

To be completed before the hosted plan opens (**OPEN**):

- Records of administrator database/server access, kept at least 1 year (2 years if the
  thresholds apply). Dashboard access, deployments and setting changes from Railway's workspace
  audit log are copied every 6 hours and kept at least 1 year; direct database connections with
  the password are not yet recorded. Customer users' views of transcripts are already recorded
  (above).
- Encrypted backups with a tested restore, and a set backup roll-off period.
- Login lockout is held in memory per process; move it to the database if more than one worker runs.

## Annex 3: Sub-processors and recipients

| Name | Role | Location | Data |
|---|---|---|---|
| Railway Corporation ([LEGAL NAME and contact, verify]) | Hosting, database, backups | United States (US East region) | All Customer Content and account data |
| Resend ([LEGAL NAME and contact, verify]) | Account and billing emails | [United States, verify] | Users' email addresses, workspace names in billing notices |
| Functional Software, Inc. d/b/a Sentry ([LEGAL NAME and contact, verify]) | Error reports from the app and transcription worker | EU (Germany) data storage; US company [verify] | Error type, code location, route pattern, version; personal data and Customer Content removed or never sent |
| Customer-chosen AI provider, e.g. Anthropic PBC (listed for transparency; see §6) | AI analysis on the Customer's key | United States | Text the Customer's users choose to analyze |

Polar (merchant of record) processes billing data, not Customer Content, and is therefore not
listed here.
