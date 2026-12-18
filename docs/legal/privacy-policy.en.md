# Vaundro Privacy Policy (개인정보 처리방침)

> **DRAFT — not legal advice, needs lawyer review.** Fill in every `[PLACEHOLDER]` and resolve
> every item marked **OPEN** before publishing. English only: the Korean draft was removed on
> 18 Dec 2026 at the maintainer's request (see open point 9 in `README.md`).

Effective date: [EFFECTIVE DATE]
Last updated: [DATE]

Vaundro ("we", "us") runs the hosted Vaundro service at https://app.vaundro.com and the
Vaundro website at https://vaundro.com. This policy explains what personal information we process, why, for how long,
who helps us, where it is stored, and what rights you have, as required by the Personal
Information Protection Act of Korea (PIPA) Art. 30 and its Enforcement Decree Art. 31.

## 1. Two roles: what this policy covers

| Data | Our role | Who to contact |
|---|---|---|
| Your account, billing contact, support emails, waitlist emails, security logs | **Controller** (개인정보처리자). This policy applies. | Us |
| Interview transcripts, recordings uploaded for transcription, notes, highlights and other content that customers upload, including the personal information of interview participants ("Customer Content") | **Processor** (수탁자) acting on the customer's instructions under our Data Processing Agreement | The customer (the team that ran the interview). We pass requests on to them. |

If you took part in an interview that a Vaundro customer stored in Vaundro, that customer
decides how your information is used. Please contact them; if you contact us, we will forward
your request to the customer and help them answer it.

**Self-hosted Vaundro.** The open-source software can be run by anyone on their own servers.
We never receive data from self-hosted copies, and the software sends us no telemetry. Whoever
runs a self-hosted copy is responsible for its data.

## 2. What we collect and why

| Category | Items | Purpose | Legal basis |
|---|---|---|---|
| Account | Email address, name (optional), password (stored only as an Argon2id one-way hash) | Creating and securing your account, signing you in, contacting you about the service | Necessary to perform our contract with you (PIPA Art. 15(1)(4)) |
| Workspace membership | Which workspaces you belong to and your role (owner, editor, viewer); invite links | Access control | Contract |
| Sessions and API tokens | Session and token identifiers (stored only as SHA-256 hashes), browser user agent, created/last-seen/expiry times | Keeping you signed in; letting you revoke sessions and tokens | Contract |
| Security and audit log | Time, account email, action (e.g. sign-in, failed sign-in, role change, export, deletion), target, IP address | Detecting and investigating misuse, meeting the record-keeping duty under the PIPC security measures standard | Legal obligation (PIPA Art. 29) and contract |
| Transcript access log | Time, account email, which transcript was opened, how (web, API, MCP server, export), IP address | Showing workspace owners who viewed Customer Content; the access-record duty under the PIPC security measures standard | Legal obligation (PIPA Art. 29) and contract |
| Workspace progress | For each workspace, the time it first reached each getting-started step (first project, first interview of its own, first highlight, first AI answer, sample project opened) and when its plan was first paid. Times only: no names, no file names, no interview content | Seeing where new teams get stuck and how many trials become paid plans, counted across all workspaces | Contract |
| AI settings | The customer's AI provider API key (encrypted at rest; only the last four characters are shown) and model choice | Running AI analysis the customer requests on its own provider account | Contract |
| Billing | Name, email, billing address, payment details, tax ID, invoices | Taking payment for hosted plans. Collected and processed by **Polar** as merchant of record (see §5); we receive the customer's name, email, plan and payment status, and for each payment the amount, currency, date and invoice number, not card numbers or billing addresses | Contract |
| Support | Emails you send us and our replies | Answering your questions | Contract / your request |
| Waitlist | Email address; optional team size and current tool | Sending news about the hosted launch | Consent (PIPA Art. 15(1)(1)); 정보통신망법 Art. 50 for promotional email |

We do not collect resident registration numbers or other unique identifiers, and we do not
knowingly collect information from children under 14. Hosted Vaundro is offered to businesses
and professionals.

## 3. How long we keep it, and how we destroy it

| Data | Kept until |
|---|---|
| Account and membership | The account is deleted. Workspace owners can remove members at any time. |
| Sessions | Sign-out, 2 hours without activity, or 30 days after sign-in, whichever comes first |
| API tokens | Revoked by the user, or the account is deleted |
| Security and audit log, transcript access log | At least 1 year from the event (the database refuses deletion before then), then deleted. **OPEN:** 2 years if the 50,000-person or sensitive-data threshold applies |
| AI key | Removed by the workspace owner, or the workspace is deleted |
| Workspace progress | The workspace is deleted (it goes with the workspace) |
| Customer Content | Deleted by the customer, or within [30] days after the workspace or subscription ends, as set out in the DPA |
| Uploaded transcript files and import CSVs | Not kept. The file is read while it is uploaded (a file over 1 MB passes through a temporary file that is removed when the upload ends), its text, file name and highlights become Customer Content, and the file itself is discarded |
| Recordings uploaded for transcription (part of Customer Content) | Until the transcript is made, or the transcription fails or is cancelled, then deleted from the database. Only the transcript is kept. **OPEN:** whether backups can hold a recording that was waiting when they were taken |
| Backups | Overwritten on a rolling cycle of [N] days |
| Billing records (held by Polar) | As Polar's own policy and tax law require. Records we keep for tax purposes: 5 years (Framework Act on National Taxes Art. 85-3) **OPEN: confirm** |
| Support emails | [3] years after the last message |
| Waitlist | Unsubscribe, or 30 days after the launch email |

When the retention period ends or the purpose is achieved, we delete electronic data so that it
cannot be recovered, and shred any paper records. Where another law requires us to keep data
longer, we store it separately and use it only for that purpose.

You can delete your own account in the app (Account page, with your password). Workspaces where
you are the only member are deleted with it; if you are the only owner of a workspace that other
people use, make someone else owner or delete the workspace first. A workspace owner can download a
full export of the workspace and delete the workspace and everything in it (workspace Settings
page). Deletion takes effect immediately in the live database; copies in backups are overwritten as
set out above. You can also ask us to delete data at hello@vaundro.com; we act within [N] days.

## 4. Providing data to third parties

We do not sell personal information and do not provide it to third parties, except where you
direct us to (for example the customer's own AI provider, §7), where the law requires it, or
in an emergency affecting someone's life or safety (PIPA Art. 17–18).

## 5. Processors we use (처리위탁)

| Processor | Task | Data |
|---|---|---|
| Railway Corporation ([LEGAL NAME, verify]) | Servers, database and backups | All data in §2 and Customer Content |
| Kit, Inc. | Waitlist storage and launch emails | Waitlist data |
| Resend ([LEGAL NAME, verify]) | Account and billing emails: password reset links, sign-up address checks, invitations a workspace owner chooses to email, trial and failed-payment notices | Email address, message content |
| Functional Software, Inc. d/b/a Sentry ([LEGAL NAME, verify]) | Error reports from the app and the transcription worker | Error type, place in Vaundro's code, route pattern, app version and time. Email addresses, IP addresses, quoted text, long numbers and keys are removed before sending; no Customer Content, cookies, sign-in headers or form contents are sent |

**Polar** ([POLAR LEGAL NAME, verify]) is the merchant of record for hosted plans: it is the legal
seller, collects payment, handles tax, invoices and refunds, and processes billing details under
its own privacy policy ([POLAR PRIVACY URL]). **OPEN:** Polar's policy does not say clearly
whether it acts as controller or processor; confirm and move it to §4 or keep it here.

We bind our processors by contract to use data only for our purposes and to protect it, and we
check how they handle it. We will update this list before adding or changing a processor.

## 6. Transfer abroad (국외 이전)

Our servers and some processors are outside Korea. We transfer personal information abroad
because storing it there is necessary to provide the service under our contract with you
(PIPA Art. 28-8(1)(3)), and we disclose the following:

| Recipient (contact) | Country | Data | When and how | Purpose and retention |
|---|---|---|---|---|
| Railway Corporation ([PRIVACY CONTACT, verify]) | United States (Railway's US East region) | All data in §2, Customer Content | Continuously while you use the service, over encrypted connections | Hosting; retention as in §3 |
| Polar ([CONTACT, verify]) | [United States, verify] | Billing data in §2 | At checkout, over HTTPS | Payment and tax; per Polar's policy |
| Kit, Inc. (legal@kit.com) | United States (and other countries, per Kit's privacy policy) | Waitlist or email data | On sign-up or when an email is sent | Sending email; as in §3 |
| Resend ([CONTACT, verify]) | [United States, verify] | Account email address, message content | When an account or billing email is sent, over encrypted connections | Sending account and billing emails; per Resend's retention, [verify] |
| Functional Software, Inc. d/b/a Sentry ([CONTACT, verify]) | Stored in the EU (Germany); Sentry is a US company and its staff may access it [verify] | Error details as in §5, with personal information removed before sending | When the app or worker hits an error, over HTTPS | Finding and fixing errors; per Sentry's retention for the plan, [verify] |
| Customer's chosen AI provider, e.g. Anthropic PBC (privacy@anthropic.com, verify) | United States | Transcript text and prompts the customer chooses to analyze | Only when a workspace member runs an AI action, over HTTPS | AI analysis under the customer's own agreement with the provider (§7) |

**How to refuse and what happens:** you can refuse the transfer by not signing up or by deleting
your account. Because the service runs on these servers, it cannot be provided without the
transfer. For the AI provider, a workspace can simply not configure an AI key; all other features
still work.

**OPEN:** the hosted service has run in Railway's US East region since 12 Dec 2026; decide
whether EU customers need an EU region, and confirm whether PIPA's transfer rules reach
non-Korean customers' data.

## 7. AI features on the customer's own key

AI analysis (themes, summaries, answers) is off until a workspace owner adds an API key for an AI
provider of the customer's choosing. When a member runs an AI action, Vaundro's server sends the
selected transcript text and highlights to that provider, using the customer's key and under the
customer's own agreement with the provider. The provider bills the customer directly. We do not
use Customer Content to train any model, and we do not send any data to an AI provider unless a
workspace has configured its key.

**OPEN (lawyer):** whether a provider chosen and paid by the customer is the customer's own
recipient or our sub-processor, and how to word this section and the DPA. Both documents
currently name it in both places so customers are informed either way.

## 8. Your rights and how to use them

You can ask us to let you see your personal information, correct or delete it, stop processing
it, or withdraw consent (PIPA Art. 35–37), and you can refuse or ask for an explanation of
automated decisions (Art. 37-2; we make none). Email hello@vaundro.com or use the account settings
page. We answer within 10 days. A legal representative or someone you authorize can make a
request for you with proof of authority. We may refuse or limit a request where the law allows,
and will tell you why.

Interview participants: see §1 — please contact the customer.

## 9. Cookies

Hosted Vaundro sets one strictly necessary cookie, `vaundro_session`, to keep you signed in
(HTTP-only, Secure on HTTPS, SameSite=Lax). The session ends after 2 hours without activity and 30
days after sign-in at the latest. We use no advertising or
analytics cookies and no third-party trackers. You can block cookies in your browser, but then
you cannot sign in.

## 10. Security measures

- Managerial: one person (the owner) holds administrative access; access is reviewed when it
  changes; this policy and the internal breach plan are kept up to date.
- Technical: passwords stored with Argon2id; session and API tokens stored only as hashes; AI
  keys encrypted at rest; HTTPS for all traffic; sign-in lockout after repeated failures;
  automatic sign-out after 2 hours without activity; role-based access per workspace; an
  append-only audit log of sign-ins and administrative actions, and an append-only log of who
  opened each transcript, both kept at least 1 year; prompt security updates; strong
  second-factor authentication for server access.
- Physical: servers are in our hosting provider's data centers, which control physical access.

HTTPS is in place on the hosted deployment (Railway, since 12 Dec 2026).

Administrator access to the server and database through our hosting provider's dashboard (database
views, shells, SSH), and deployment and setting changes, are recorded in Railway's workspace audit
log. Railway keeps those entries only 48 hours to 30 days, so the service copies them every 6 hours
into its own database, where they are kept at least 1 year and cannot be changed or deleted before
then.

**OPEN:** (1) the copies sit in the same database as the service, so they share its backups (none yet
on Railway's Trial and Hobby plans); (2) direct database connections with the database password, outside the
dashboard, are not in Railway's audit log; restrict or log them (e.g. Postgres connection logging)
before the hosted plan opens, or adjust this section.

## 11. Privacy officer (개인정보 보호책임자)

| | |
|---|---|
| Name and title | [PRIVACY OFFICER: name and title, to confirm in lawyer review; Vaundro for now] |
| Email | hello@vaundro.com |
| Phone | [PHONE, optional] |

You can contact the privacy officer about any privacy question, complaint or request.

## 12. Help from outside

If you need help beyond us, you can contact (**verify before publishing**):

- Personal Information Dispute Mediation Committee: www.kopico.go.kr, 1833-6972
- Personal Information Infringement Report Center (KISA): privacy.kisa.or.kr, 118
- Supreme Prosecutors' Office cyber crime: www.spo.go.kr, 1301
- Korean National Police Agency cyber bureau: ecrm.police.go.kr, 182

## 13. Users in the EU and UK

**OPEN (lawyer):** if hosted Vaundro is offered to EU/UK teams, add the GDPR items here (legal
bases, the right to complain to a supervisory authority, data portability, any EU
representative under GDPR Art. 27). Korea has an EU adequacy decision (December 2021).

## 14. Changes to this policy

We will post any change here with its effective date, and announce material changes by email or
in the app at least 7 days before they take effect (30 days for changes that reduce your rights).
Previous versions: [LINK TO VERSION HISTORY].
