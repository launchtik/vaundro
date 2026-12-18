# Legal drafts

> **DRAFT — not legal advice, needs lawyer review.** None of these documents is published or in
> force, except the waitlist privacy notice (`site/privacy.html`), finalized 15 Dec 2026. Fill in every `[PLACEHOLDER]` and resolve every **OPEN** item first.

Drafted 11 Dec 2026 from the PIPA checklist made the same day.

| File | What it is | Needed by |
|---|---|---|
| `../../site/privacy.html` | Short waitlist privacy notice (English only; Korean text in `waitlist-korean-text.md`). Finalized 15 Dec 2026 at the maintainer's request: no draft banner, no business details, effective 15 Dec 2026 | Live with the waitlist |
| `../../site/index.html` | Required consent box under the waitlist form | Waitlist goes live |
| `privacy-policy.en.md` | Full privacy policy (개인정보 처리방침) for the hosted service, English only (the Korean draft was removed 18 Dec 2026 at the maintainer's request) | Hosted plan takes money (by 15 Feb) |
| `terms-of-service.md` | Terms of service for hosted workspaces | Hosted plan |
| `data-processing-agreement.md` | DPA: Vaundro as processor of Customer Content, sub-processor list | Hosted plan |

## Publishing the terms

Once the terms and privacy policy are final and published, set `TERMS_URL`, `TERMS_VERSION` and
`PRIVACY_URL` on the server. Sign-up then asks people to tick a box agreeing to the terms, and keeps
the version each account agreed to. Change `TERMS_VERSION` whenever the terms change.

## Placeholders to fill in

Business name, business registration number, business address, owner's full name, contact /
privacy / security / support emails, phone (optional), effective dates (the waitlist
service is Kit, Inc., filled in 13 Dec 2026 from kit.com/privacy), hosting provider and region, Polar's legal entity and
URLs, retention numbers in brackets.

## Open points for the lawyer

1. Whether a customer-chosen AI provider on the customer's own key (e.g. Anthropic) is the
   customer's own recipient or our sub-processor, and how to word it. Drafts name it in both the
   policy and the DPA annex.
2. Whether interview participants count toward the 10,000 / 50,000-person thresholds, and whether
   health-related interviews make the system "sensitive" (2-year logs). Terms currently forbid
   sensitive data unless agreed.
3. Whether PIPA's transfer-abroad rules reach non-Korean customers' data stored abroad.
4. GDPR: EU representative (Art. 27), EU section of the policy.
5. 통신판매업 report when Polar is merchant of record; refund wording vs 전자상거래법.
6. Polar: controller or processor; where it belongs in the policy.
7. How processor and controller breach notices split after the 11 Sept 2026 amendment.
8. Liability cap enforceability (약관규제법) and data protection carve-out; court choice.
9. Whether a Korean version of the terms or the privacy policy is needed. The site and the policy
   are English only for now (maintainer's request, 18 Dec 2026).
10. Verify helpline numbers and URLs (KISA 118, kopico, police, prosecutors) and sub-processor
    contact details. KISA (privacy.kisa.or.kr, 118) and kopico (www.kopico.go.kr) checked
    15 Dec 2026 against pipc.go.kr and easylaw.go.kr.
11. Privacy officer and operator details. The maintainer asked (13 Dec 2026) to show the operator as
    "Vaundro" with contact hello@vaundro.com until the 개인사업자 is registered. PIPA asks for the
    privacy officer's name (or a responsible department) and contact; confirm what must be shown,
    and whether a trade name alone is enough before registration. On 15 Dec 2026 the maintainer
    asked to remove business details from the waitlist notice entirely; it now names "Vaundro"
    and hello@vaundro.com only, with no named privacy officer, department or phone number.
12. Korean on the waitlist page. The site is English only since 13 Dec 2026 (the maintainer's request);
    the Korean consent sentence and notice summary are kept in `waitlist-korean-text.md`. Do
    Korean visitors need the consent and the privacy notice in Korean (or a Korean version
    of the page)?

## Product gaps the drafts depend on

The documents describe these as "to be completed"; build them or change the text:

- Records of admin server/database access (≥1 year). Railway's workspace audit log records
  dashboard access to the server and database (container access) and deployment and setting
  changes, but keeps entries only 48 hours on Trial/Hobby and 30 days on Pro. Since 12 Dec 2026
  the app copies them every 6 hours into `railway_audit_events` (append-only, ≥1 year;
  `app/railway_audit.py`, needs `RAILWAY_AUDIT_TOKEN`). Still open: the copies share the main
  database's backups, and direct Postgres connections with the password are not in Railway's log.
- Encrypted backups with a set roll-off period. Railway's Trial and Hobby plans make no backups (the service is on Hobby today);
  scheduled backups come on by default on Pro, and Railway's docs don't say they are encrypted.

Done on 12 Dec 2026: the hosted service runs on Railway in the United States (US East region)
over HTTPS, so the drafts name Railway and the United States as host and country.

Built on 11 Dec 2026 and now described as in place: self-service account and workspace deletion,
workspace export, idle sign-out (2 hours without activity, `SESSION_IDLE_MINUTES`; 30 days after
sign-in at most), and the transcript access log (who opened which transcript, kept ≥1 year).
`vaundro prune-logs` deletes log entries once they are past a year.
