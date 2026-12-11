# Legal drafts

> **DRAFT — not legal advice, needs lawyer review.** None of these documents is published or in
> force. Fill in every `[PLACEHOLDER]` and resolve every **OPEN** item first.

Drafted 11 Dec 2026 from the PIPA checklist made the same day.

| File | What it is | Needed by |
|---|---|---|
| `../../site/privacy.html` | Short waitlist privacy notice (EN + KO summary) | Waitlist goes live (early Jan) |
| `../../site/index.html` | Required consent box under the waitlist form | Waitlist goes live |
| `privacy-policy.en.md` / `privacy-policy.ko.md` | Full privacy policy (개인정보 처리방침) for the hosted service | Hosted plan takes money (by 15 Feb) |
| `terms-of-service.md` | Terms of service for hosted workspaces | Hosted plan |
| `data-processing-agreement.md` | DPA: Vaundro as processor of Customer Content, sub-processor list | Hosted plan |
| `breach-response-plan.md` | Internal breach plan using the audit log (do not publish) | Hosted plan |

## Placeholders to fill in

Business name, business registration number, business address, owner's full name, contact /
privacy / security / support emails, phone (optional), effective dates, service URL, waitlist form
service (name, country, privacy contact), hosting provider and region, Polar's legal entity and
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
9. Whether a Korean version of the terms is needed.
10. Verify helpline numbers and URLs (KISA 118, kopico, police, prosecutors) and sub-processor
    contact details.

## Product gaps the drafts depend on

The documents describe these as "to be completed"; build them or change the text:

- HTTPS on the hosted deployment.
- Records of admin server/database access (≥1 year).
- Encrypted backups with a set roll-off period.

Built on 11 Dec 2026 and now described as in place: self-service account and workspace deletion,
workspace export, idle sign-out (2 hours without activity, `SESSION_IDLE_MINUTES`; 30 days after
sign-in at most), and the transcript access log (who opened which transcript, kept ≥1 year).
`vaundro prune-logs` deletes log entries once they are past a year.
