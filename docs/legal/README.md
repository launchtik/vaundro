# Legal texts

The terms of service, privacy policy and DPA are final and published on vaundro.com, effective
20 December 2026, when paid plans opened (moved from 7 January 2027 on 19 Dec 2026, maintainer). The maintainer's lawyer approved them on 18 Dec 2026, and the
maintainer asked for every recommendation in the drafts to be followed. The Markdown files here are
the source: after changing one, run `python3 scripts/build_legal_pages.py` (needs `pip install
markdown`), commit the pages it writes, and change `TERMS_VERSION` if the terms changed.

Drafted 11 Dec 2026 from the PIPA checklist made the same day; updated 18 Dec 2026 from the
maintainer's legal and tax review of that date (kept with the project's files, outside this
repository). The review's Korean business-registration and tax items (commencement date, business
code, VAT and zero-rating, 통신판매업 report) are covered in that review file and are deliberately
left out of this repository.

**Decisions on 18 Dec 2026 (maintainer):** the privacy officer is named as "Donghwa Shin,
proprietor of Vaundro (Republic of Korea)", with privacy@vaundro.com and a business telephone; Korean versions of the terms and the privacy policy are kept, with the English
versions first and more prominent wherever both are listed or linked; and the promise to serve
yearly customers for their full term is replaced by the wind-down clause (notice, export,
prorated refund of an undelivered prepaid period, subject to law).

| File | Published at | What it is |
|---|---|---|
| `terms-of-service.md` | https://vaundro.com/terms | Terms of service for hosted workspaces. Governing version |
| `privacy-policy.en.md` | https://vaundro.com/privacy-policy | Privacy policy (개인정보 처리방침) for the hosted service. Governing version |
| `data-processing-agreement.md` | https://vaundro.com/dpa | Standard DPA for every hosted customer, with the sub-processor list. English only |
| `terms-of-service.ko.md` | https://vaundro.com/ko/terms | Korean translation of the terms, linked after the English one |
| `privacy-policy.ko.md` | https://vaundro.com/ko/privacy-policy | Korean translation of the privacy policy, linked after the English one |
| `../../site/privacy.html` | https://vaundro.com/privacy | Waitlist privacy notice (Korean text in `waitlist-korean-text.md`) |

If the English and Korean versions differ, the English version prevails, except where Korean law
requires otherwise; the terms also read any unclear term in the customer's favor.

## Publishing the terms

Set `TERMS_URL=https://vaundro.com/terms`, `TERMS_VERSION=2026-12-20` and
`PRIVACY_URL=https://vaundro.com/privacy-policy` on the hosted server (the English versions). Sign-up then asks people to tick a box agreeing to the terms, and keeps
the version each account agreed to. Change `TERMS_VERSION` whenever the terms change.

## Still to fill in

Once the business is registered: the business registration number and business address, in the
terms' contact section (English and Korean). Until then the terms name the operator as Donghwa Shin,
sole proprietor, Republic of Korea, with the phone number and emails.

## Placeholders filled in

On 18 Dec 2026: effective dates (7 January 2027), security, support and contact emails, the
business telephone (+82 10-8686-1969), the privacy email (privacy@vaundro.com, which forwards to
the maintainer), Polar's legal entity and URLs, sub-processor names, contacts and countries (each
checked that day on the provider's own privacy or legal page), and retention numbers. The
waitlist service is Kit Inc.

## Points the lawyer review settled

Kept as the record of what was asked; each is now settled in the published texts as recommended.

1. Whether a customer-chosen AI provider on the customer's own key (e.g. Anthropic) is the
   customer's own recipient or our sub-processor, and how to word it. Drafts name it in both the
   policy and the DPA annex. Answered in part by 18 Dec review, approved by the lawyer 18 Dec 2026: it
   depends on who engages the provider; the review's facilitation wording is now in all three
   documents, and nothing promises that no data leaves the server when external AI is on.
2. Whether interview participants count toward the 10,000 / 50,000-person thresholds, and whether
   health-related interviews make the system "sensitive" (2-year logs). Terms currently forbid
   sensitive data unless agreed. Answered by 18 Dec review, approved by the lawyer 18 Dec 2026: count
   identifiable people, participants included, against each rule's own criteria; the thresholds
   are not general limits. Identifiable health information is sensitive; the terms now forbid
   clinical patient records, regulated health datasets and national IDs unless agreed.
3. Whether PIPA's transfer-abroad rules reach non-Korean customers' data stored abroad.
   Answered by 18 Dec review, approved by the lawyer 18 Dec 2026: yes, PIPA has no nationality test. The
   policy now uses the contract basis only for people who contract with us, leaves interview
   participants' basis to the customer, adds Cloudflare R2, and marks every unverified country
   and retention period `[verify]`.
4. GDPR: EU representative (Art. 27), EU section of the policy. Answered in part by 18 Dec
   review, approved by the lawyer 18 Dec 2026 (see the policy, §13).
5. 통신판매업 report when Polar is merchant of record; refund wording vs 전자상거래법. Refund
   wording answered by 18 Dec review, approved by the lawyer 18 Dec 2026 (statutory withdrawal rights kept);
   the report question is in the review file.
6. Polar: controller or processor; where it belongs in the policy. Answered by 18 Dec review,
   approved by the lawyer 18 Dec 2026: independent controller, listed under independent recipients (§4).
7. How processor and controller breach notices split after the 11 Sept 2026 amendment.
   Answered by 18 Dec review, approved by the lawyer 18 Dec 2026: we notify the customer without undue
   delay and meet our own duties; neither side waits for the other's approval (DPA §9).
8. Liability cap enforceability (약관규제법) and data protection carve-out; court choice.
   Answered in part by 18 Dec review, approved by the lawyer 18 Dec 2026: the cap now excludes fraud,
   deliberate misconduct, gross negligence and non-waivable liability, and the court clause
   keeps mandatory consumer rights. Still open: a separate, higher cap for privacy and security
   claims.
9. Whether a Korean version of the terms or the privacy policy is needed. Answered by 18 Dec
   review, approved by the lawyer 18 Dec 2026: keep a Korean version of the terms, and of the privacy policy
   for Korean users. Added as `terms-of-service.ko.md` and `privacy-policy.ko.md`; English stays
   first and more prominent (maintainer, 18 Dec 2026), and the rest of the site stays English.
   Settled: the English version prevails, except where Korean law requires otherwise.
10. Verify helpline numbers and URLs (KISA 118, kopico, police, prosecutors) and sub-processor
    contact details. KISA (privacy.kisa.or.kr, 118) and kopico (www.kopico.go.kr) checked
    15 Dec 2026 against pipc.go.kr and easylaw.go.kr.
11. Privacy officer and operator details. The maintainer asked (13 Dec 2026) to show the operator as
    "Vaundro" with contact hello@vaundro.com until the 개인사업자 is registered. PIPA asks for the
    privacy officer's name (or a responsible department) and contact; confirm what must be shown,
    and whether a trade name alone is enough before registration. On 15 Dec 2026 the maintainer
    asked to remove business details from the waitlist notice entirely; it now names "Vaundro"
    and hello@vaundro.com only, with no named privacy officer, department or phone number.
    Answered by 18 Dec review, approved by the lawyer 18 Dec 2026: name the proprietor with a privacy email
    and a business telephone. On 18 Dec 2026 the maintainer agreed: the drafts and the waitlist
    notice now name "Donghwa Shin, proprietor of Vaundro"; the waitlist notice gives no phone yet.
12. Korean on the waitlist page. The site is English only since 13 Dec 2026 (the maintainer's request);
    the Korean consent sentence and notice summary are kept in `waitlist-korean-text.md`. Do
    Korean visitors need the consent and the privacy notice in Korean (or a Korean version
    of the page)? Answered in part by 18 Dec review: a Korean accessible version for Korean
    users; the stored text is updated, the site stays English for now.
13. Waitlist consent and marketing. The 18 Dec review asks for the launch notice to be kept
    separate from consent to ongoing marketing email (정보통신망법 Art. 50). The notice and
    consent text now say the consent covers launch news only. If ongoing marketing emails are
    ever wanted, the form needs a second, optional checkbox; none was added.
    19 Dec 2026 (not seen by the lawyer): the waitlist closed and the form was removed; no launch
    notice is sent. `site/privacy.html` and the privacy policy (English and Korean) now say so and
    give 6 Feb 2027 as the latest deletion date (the old promise was 30 days after the launch
    email, and hosted plans open 7 Jan 2027). The maintainer deletes the Kit list.
14. Promotional pricing. Introductory prices are described as limited-time and withdrawable for
    new subscriptions; the internal cap on founding customers is not advertised. Confirm checkout
    shows the introductory amount, its period and the renewal price.

## Product gaps the texts depend on

The documents describe these as "to be completed"; build them or change the text:

- Records of admin server/database access (≥1 year). Railway's workspace audit log records
  dashboard access to the server and database (container access) and deployment and setting
  changes, but keeps entries only 48 hours on Trial/Hobby and 30 days on Pro. Since 12 Dec 2026
  the app copies them every 6 hours into `railway_audit_events` (append-only, ≥1 year;
  `app/railway_audit.py`, needs `RAILWAY_AUDIT_TOKEN`). Still open: the copies share the main
  database's backups, and direct Postgres connections with the password are not in Railway's log.
- Backups: nightly copies are encrypted on the server and stored in Cloudflare R2, deleted after
  30 days (`docs/backups.md`). Still open: keeping recordings that wait for transcription out of
  long-term backups, as the 18 Dec review prefers; the drafts disclose that backups can hold them.

Done on 12 Dec 2026: the hosted service runs on Railway in the United States (US East region)
over HTTPS, so the drafts name Railway and the United States as host and country.

Built on 11 Dec 2026 and now described as in place: self-service account and workspace deletion,
workspace export, idle sign-out (2 hours without activity, `SESSION_IDLE_MINUTES`; 30 days after
sign-in at most), and the transcript access log (who opened which transcript, kept ≥1 year).
`vaundro prune-logs` deletes log entries once they are past a year.
