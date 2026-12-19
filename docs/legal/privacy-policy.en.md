# Vaundro Privacy Policy (개인정보 처리방침)

This English text is the governing version. A Korean translation is available for Korean users
([개인정보 처리방침](https://vaundro.com/ko/privacy-policy)). If the two differ, the English version
prevails, except where Korean law requires otherwise.

Effective date: 20 December 2026
Last updated: 19 December 2026

Vaundro is run by Donghwa Shin, a sole proprietor in the Republic of Korea trading as Vaundro
("we", "us"). Vaundro is not a company or corporation. We run the hosted Vaundro service at
https://app.vaundro.com and the Vaundro website at https://vaundro.com. This policy explains what
personal information we process, why, for how long, who helps us, where it goes, and what rights
you have, as required by the Personal Information Protection Act of Korea (PIPA) Art. 30 and its
Enforcement Decree Art. 31. PIPA applies to the people whose information we process whatever their
nationality; other laws (for example the GDPR, §13) may apply alongside it.

## 1. Two roles: what this policy covers

| Data | Our role | Who to contact |
|---|---|---|
| Your account, billing contact, support emails, waitlist emails, security logs | **Controller** (개인정보처리자). This policy applies. | Us |
| Interview transcripts, recordings uploaded for transcription, notes, highlights and other content that customers upload, including the personal information of interview participants ("Customer Content") | **Processor** (수탁자) acting on the customer's documented instructions under our Data Processing Agreement | The customer (the team that ran the interview). We pass requests on to them. |

If you took part in an interview that a Vaundro customer stored in Vaundro, that customer
decides how your information is used and is responsible for having a lawful basis, and any
notice or consent needed, for it, including for its transfer abroad. Please contact them; if you
contact us, we will forward your request to the customer and help them answer it.

If a customer invited you to one of its client portals, the email address and name it gave us,
your comments and the record of each time you opened a report are processed for that customer as
Customer Content and kept as §3 sets out for Customer Content (the sign-in cookie is in §9).
Please contact that customer; if you contact us, we will forward your request.

**Self-hosted Vaundro.** The open-source software can be run by anyone on their own servers.
Content in a self-hosted copy never reaches us, and the software sends us no telemetry. Whoever
runs a self-hosted copy is responsible for its data. If someone who self-hosts contacts us for
support, or buys something from us, the account, support and billing information they give us is
covered by this policy.

## 2. What we collect and why

| Category | Items | Purpose | Legal basis |
|---|---|---|---|
| Account | Email address, name (optional), password (stored only as an Argon2id one-way hash) | Creating and securing your account, signing you in, contacting you about the service | Necessary to perform our contract with you (PIPA Art. 15(1)(4)) |
| Workspace membership | Which workspaces you belong to and your role (owner, editor, viewer); invite links | Access control | Contract |
| Sessions and API tokens | Session and token identifiers (stored only as SHA-256 hashes), browser user agent, created/last-seen/expiry times | Keeping you signed in; letting you revoke sessions and tokens | Contract |
| Security and audit log | Time, account email, action (e.g. sign-in, failed sign-in, role change, export, deletion), target, IP address | Detecting and investigating misuse, meeting the record-keeping duty under the PIPC security measures standard | Legal obligation (PIPA Art. 29) and contract |
| Transcript access log | Time, account email, which transcript was opened, how (web, API, MCP server, export), IP address | Showing workspace owners who viewed Customer Content; the access-record duty under the PIPC security measures standard | Legal obligation (PIPA Art. 29) and contract |
| Workspace progress | For each workspace, and only these fields: the time it first got a project, its first interview, its first interview of its own (not the sample project's), its first highlight, its first answered AI question, when it first opened the sample project, and when a payment for its plan first went through. Times only: no names, no file names, no interview text, quotations, participant names, API keys or recordings | Setting up and supporting new workspaces, seeing where new teams get stuck, and improving the product, counted across all workspaces | Contract |
| AI settings | The customer's AI provider API key (encrypted at rest; only the last four characters are shown) and model choice | Running AI analysis the customer requests on its own provider account (§7) | Contract |
| Billing | Name, email, plan, payment status, and for each payment the amount, currency, date and invoice number | Giving access to the plan the customer bought, support and our accounts. Checkout itself is run by **Polar** under its own privacy policy (§4): we don't receive card numbers or billing addresses | Contract; legal obligation for tax records |
| Support | Emails you send us and our replies | Answering your questions | Contract / your request |
| Waitlist (closed 19 December 2026) | Email address; optional team size and current tool | Collected to send one launch notice for hosted Vaundro. The waitlist is closed and no launch notice will be sent. This was not consent to ongoing marketing email | Consent (PIPA Art. 15(1)(1)); 정보통신망법 Art. 50 for any promotional email |

If you sign in with Google, Apple or GitHub, we receive from that provider your account ID there, your email address and whether it is verified, and your name if you share it; we use them only to sign you in, and you can unlink the provider on your account page.

We do not collect resident registration numbers or other unique identifiers, and we do not
knowingly collect information from children under 14. Hosted Vaundro is offered to businesses
and professionals.

No interview text, quotations, participant names, API keys or recording content are sent to our
analytics or error-monitoring tools.

## 3. How long we keep it, and how we destroy it

| Data | Kept until |
|---|---|
| Account and membership | The account is deleted. Workspace owners can remove members at any time. |
| Sessions | Sign-out, 2 hours without activity, or 30 days after sign-in, whichever comes first |
| API tokens | Revoked by the user, or the account is deleted |
| Security and audit log, transcript access log | At least 1 year from the event (the database refuses deletion before then), then deleted. If the number of people whose information we hold reaches a level at which the law requires 2 years, we keep them 2 years. |
| AI key | Removed by the workspace owner, or the workspace is deleted |
| Workspace progress | The workspace is deleted (it goes with the workspace) |
| Customer Content | Deleted by the customer, or within 30 days after the workspace or subscription ends, as set out in the DPA. On the Business plan, workspace owners can also set a retention rule that archives or deletes interviews older than a number of months they choose; it is off unless an owner turns it on, owners get an email 7 days before any interview is deleted, and deleted interviews go to the recycle bin first |
| Uploaded transcript files and import CSVs | Not kept. The file is read while it is uploaded (a file over 1 MB passes through a temporary file that is removed when the upload ends), its text, file name and highlights become Customer Content, and the file itself is discarded |
| Recordings uploaded for transcription (part of Customer Content) | Kept temporarily for transcription: until the transcript is made, or the transcription fails or is cancelled, then deleted from the database. Restricted recovery backups may contain a recording until the backup deletion cycle below completes. Backup copies are not used for ordinary processing |
| Backups | Encrypted nightly copies of the database, deleted by the storage's deletion rule after 30 days |
| Billing records we keep | 5 years for tax purposes (Framework Act on National Taxes Art. 85-3). Polar keeps its own records under its policy |
| Support emails | 3 years after the last message |
| Waitlist | Unsubscribe or a deletion request, or 6 February 2027, whichever comes first |

When the retention period ends or the purpose is achieved, we delete electronic data so that it
cannot be recovered in ordinary use, and shred any paper records. Deleted data can remain in
backups until they are deleted as above; if we ever restore a backup, we delete again anything
that had been deleted since it was taken. Where another law requires us to keep data longer, we
store it separately and use it only for that purpose.

You can delete your own account in the app (Account page, with your password). Workspaces where
you are the only member are deleted with it; if you are the only owner of a workspace that other
people use, make someone else owner or delete the workspace first. A workspace owner can download a
full export of the workspace and delete the workspace and everything in it (workspace Settings
page). Deletion takes effect immediately in the live database; copies in backups are deleted as
set out above. You can also ask us to delete data at privacy@vaundro.com; we act within 10 days.

## 4. Independent recipients

We do not sell personal information and do not provide it to third parties, except where you
direct us to (for example the customer's own AI provider, §7), where the law requires it, or
in an emergency affecting someone's life or safety (PIPA Art. 17–18).

**Polar** (Polar Software, Inc., United States) is our merchant of record. Polar processes checkout,
billing, taxes, fraud prevention and related transaction information under its own privacy policy
(https://polar.sh/legal/privacy), as an independent controller, not as our processor. Vaundro receives the
subscription information needed to provide and administer the purchased services (§2, Billing).
Polar does not receive Customer Content.

## 5. Processors we use (처리위탁)

| Processor | Task | Data |
|---|---|---|
| Railway Corporation | Servers and database for the hosted application | All data in §2 and Customer Content |
| Cloudflare, Inc. | R2 object storage for encrypted database backups | Encrypted copies of all data in §2 and Customer Content |
| Kit Inc. | Waitlist storage until it is deleted | Waitlist data |
| Plus Five Five, Inc. (Resend) | Account and billing emails: password reset links, sign-up address checks, invitations a workspace owner chooses to email, trial and failed-payment notices | Email address, message content |
| Functional Software, Inc. d/b/a Sentry | Error reports from the app and the transcription worker | Error type, place in Vaundro's code, route pattern, app version and time. Email addresses, IP addresses, quoted text, long numbers and keys are removed before sending; no Customer Content, cookies, sign-in headers or form contents are sent |

We bind our processors by contract to use data only for our purposes and to protect it, and we
check how they handle it. We keep this list up to date and will update it before adding or
changing a processor.

## 6. Transfer abroad (국외 이전)

Our servers and some providers are outside Korea. For people who have a contract with us (account
holders and customers), we transfer personal information abroad because outsourcing its
processing and storage there is necessary to perform that contract (PIPA Art. 28-8(1)(3)), and we
disclose the following. For waitlist members, the transfer is covered by the consent given on the
form. For interview participants, the customer that uploaded the interview establishes the basis
(§1); we follow its documented instructions.

| Recipient (contact) | Country | Data | When and how | Purpose and retention |
|---|---|---|---|---|
| Railway Corporation (privacy@railway.com) | United States (the service is deployed in Railway's US East region) | All data in §2, Customer Content | Continuously while you use the service, over encrypted connections | Hosting; retention as in §3 |
| Cloudflare, Inc. (privacyquestions@cloudflare.com) | A Cloudflare storage region chosen by Cloudflare; Cloudflare stores data mainly in the United States and the European Economic Area | Encrypted database backups | Nightly, encrypted before they leave the server | Backups; deleted after 30 days |
| Kit Inc. (legal@kit.com) | United States (and other countries, per Kit's privacy policy) | Waitlist data | On sign-up | Storing the list; as in §3 |
| Plus Five Five, Inc. (Resend; support@resend.com) | United States | Account email address, message content | When an account or billing email is sent, over encrypted connections | Sending account and billing emails; kept under Resend's retention terms |
| Functional Software, Inc. d/b/a Sentry (compliance@sentry.io) | Error reports stored in Germany (Frankfurt); Sentry account and project settings in the United States | Error details as in §5, with personal information removed before sending | When the app or worker hits an error, over HTTPS | Finding and fixing errors; kept under Sentry's retention terms |
| Polar Software, Inc., independent controller (privacy@polar.sh) | United States, and other countries under Polar's privacy policy | Checkout and billing data | At checkout, over HTTPS | Payment and tax; under Polar's policy (§4) |
| Customer's chosen AI provider, if the customer turns AI on (e.g. Anthropic PBC, privacy@anthropic.com) | Depends on the provider and its configuration | Selected transcript text and prompts (§7) | Only when a workspace member runs an AI action, over HTTPS | AI analysis under the provider agreement (§7) |

**How to refuse and what happens:** you can refuse the transfer by not signing up or by deleting
your account. Because the service runs on these servers, it cannot be provided without the
transfer. For the AI provider, a workspace can simply not configure an AI key; all other features
still work.

## 7. AI features on the customer's own key

AI analysis (themes, summaries, answers) is opt-in: it stays off until a workspace owner adds an
API key for an AI provider of the customer's choosing. When a customer enables a third-party AI
integration using its own API credentials, selected content may be transmitted to the selected
provider to fulfil the customer's request: Vaundro's server sends the selected transcript text,
highlights and the question or instructions for that action, using the customer's key. No member
names, email addresses or account details are sent. Processing by that provider is governed by
the applicable provider agreement, and the provider bills the customer directly. Vaundro acts only
to facilitate the authorized integration. The stored key is encrypted at rest and only its last
four characters are shown.

With a self-hosted or local model on the customer's own network, nothing goes to an outside
provider. With an external provider, the selected content does leave our servers for that
provider. We do not use Customer Content to train any model.

We name the customer's chosen provider here and in the DPA so that customers and participants are
informed of where the content goes.

## 8. Your rights and how to use them

You can ask us to let you see your personal information, correct or delete it, stop processing
it, or withdraw consent (PIPA Art. 35–37), and you can refuse or ask for an explanation of
automated decisions (Art. 37-2; we make none). Email privacy@vaundro.com or use the account settings
page. We answer within 10 days. A legal representative or someone you authorize can make a
request for you with proof of authority. We may refuse or limit a request where the law allows,
and will tell you why.

Interview participants: see §1 — please contact the customer.

## 9. Cookies

Hosted Vaundro sets only strictly necessary cookies, each HTTP-only and Secure on HTTPS:

- `vaundro_session` keeps you signed in. The session ends after 2 hours without activity and 30
  days after sign-in at the latest.
- `vaundro_2fa` holds the two-factor step of a sign-in, for 10 minutes.
- `vaundro_once` carries a just-made API token or invite link to the next page, for 2 minutes.
- `vaundro_share_…` remembers that you entered the password of a shared report link, for 12 hours
  and only for that link.
- `vaundro_portal` keeps someone a customer invited to a client portal signed in to that portal, for
  12 hours.
- `vaundro_gdrive` and `vaundro_gdrive_state` are set only when you import from Google Drive: the
  sign-in check for 10 minutes and the encrypted Google access for 50 minutes.

We use no advertising or analytics cookies and no third-party trackers. You can block cookies in
your browser, but then you cannot sign in.

## 10. Security measures

- Managerial: one person (the proprietor) holds administrative access; access is reviewed when it
  changes; this policy and the internal breach plan are kept up to date.
- Technical: passwords stored with Argon2id; session and API tokens stored only as hashes; AI
  keys encrypted at rest; HTTPS for all traffic; sign-in lockout after repeated failures;
  automatic sign-out after 2 hours without activity; role-based access per workspace; an
  append-only audit log of sign-ins and administrative actions, and an append-only log of who
  opened each transcript, both kept at least 1 year; encrypted backups; prompt security updates;
  strong second-factor authentication for server access.
- Physical: servers are in our hosting provider's data centers, which control physical access.

HTTPS is in place on the hosted deployment (Railway, since 12 Dec 2026).

Administrator access to the server and database through our hosting provider's dashboard (database
views, shells, SSH), and deployment and setting changes, are recorded in Railway's workspace audit
log. Railway keeps those entries only 48 hours to 30 days, so the service copies them every 6 hours
into its own database, where they are kept at least 1 year and cannot be changed or deleted before
then.

Direct connections to the database with its password are possible only for the administrator and
are not recorded in that log.

## 11. Privacy officer (개인정보 보호책임자)

| | |
|---|---|
| Privacy officer | Donghwa Shin, proprietor of Vaundro (Republic of Korea) |
| Email | privacy@vaundro.com |
| Business telephone | +82 10-8686-1969 |

You can contact the privacy officer about any privacy question, complaint or request.

## 12. Help from outside

If you need help beyond us, you can contact:

- Personal Information Dispute Mediation Committee: www.kopico.go.kr, 1833-6972
- Personal Information Infringement Report Center (KISA): privacy.kisa.or.kr, 118
- Supreme Prosecutors' Office cyber crime: www.spo.go.kr, 1301
- Korean National Police Agency cyber bureau: ecrm.police.go.kr, 182

## 13. Users in the EU and UK

Hosted Vaundro is not currently directed at people in the European Union or the United Kingdom.
If the EU or UK GDPR applies to your information anyway, you have the rights it gives you,
including access, correction, deletion, restriction, objection and data portability, and the
right to complain to your data protection supervisory authority. Contact the privacy officer
(§11) to use them. Transfers from the EU or UK to Korea rely on the adequacy decisions for Korea;
onward transfers to the United States rely on each provider's own safeguards (for example the
EU-US Data Privacy Framework or standard contractual clauses).

## 14. Changes to this policy

We will post any change here with its effective date, and announce material changes by email or
in the app at least 7 days before they take effect (30 days for changes that reduce your rights).
Previous versions: https://github.com/launchtik/vaundro/commits/main/docs/legal/privacy-policy.en.md
