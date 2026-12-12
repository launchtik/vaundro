# Vaundro Personal Information Breach Response Plan (internal)

> **DRAFT — not legal advice, needs lawyer review.** Internal document; do not publish. Check the
> notice and reporting rules against the current law and PIPC guidance before relying on them,
> especially the September 11, 2026 amendment.

Owner and incident lead: [OWNER FULL NAME] (owner and privacy officer), [PHONE], [PRIVACY OFFICER EMAIL].
Backup contact if the owner is unavailable: [NAME / NONE YET].
Last reviewed: [DATE]. Review after every incident and at least once a year.

## 1. What counts as a breach

Any loss, theft, leak, unauthorized access, alteration or destruction of personal information we
hold, whether in our role as controller (accounts, billing contacts, waitlist, logs) or as
processor (Customer Content). Since September 11, 2026, a **suspected** leak with signs of
unauthorized access also starts the clock. When unsure, treat it as a breach and start this plan.

Examples: a stolen admin password or SSH key; a database dump or backup exposed; a bug that shows
one workspace's transcripts to another; a leaked API token used by someone else; a sub-processor
reporting an incident; a laptop with data lost.

## 2. Where signals come from

- **Audit log** (`audit_events`, kept at least 1 year, append-only). Warning signs:
  - many `login.failed` or `login.blocked` rows for one account or IP;
  - `login.success` from an unfamiliar IP or at odd hours for an owner;
  - unexpected `member.added`, `member.role_changed`, `invite.created`, `token.created`;
  - unexpected `ai_key.saved` / `ai_key.removed` (someone redirecting AI calls to their key);
  - bursts of `project.deleted`, `transcript.deleted`, `highlight.deleted`.
- Hosting provider alerts and abuse notices; database and server logs.
- AI provider or Polar notices; GitHub security alerts on dependencies.
- Reports from customers, participants or security researchers to [SECURITY EMAIL].

## 3. Timeline at a glance

| When | What |
|---|---|
| Hour 0 | You become aware of a possible breach. Write down the time; every deadline counts from it. |
| Within 1 hour | Contain (§4 step 1). Start the incident log. |
| Within 24 hours | Assess scope (§4 step 2). Notify affected **customers** if Customer Content is involved (DPA §9). |
| Within 72 hours | Notify affected **people** (§5). Report to **PIPC or KISA** if a reporting trigger applies (§6). If not everything is known, send what you know and follow up. |
| Within 30 days | Post-incident review (§8). |

## 4. Steps

**Step 1: Contain.** Stop the leak without destroying evidence.
- Revoke exposed credentials: rotate `SECRET_KEY` only if keys or sessions may be exposed
  (rotating it invalidates stored AI keys, which customers must re-enter); end sessions
  (`account.sessions_ended`), revoke API tokens, reset affected passwords with
  `vaundro reset-password`.
- Rotate server, database and hosting provider credentials; check SSH keys.
- Take the affected feature or the whole service offline if needed.
- Snapshot the database and logs before changing anything else.

**Step 2: Assess.** Answer, as far as possible:
- What data, whose, how many people (count unique people, not rows), which workspaces?
- Controller data, processor data (Customer Content), or both?
- Any sensitive data or unique identifiers? Was it caused by hacking or other unauthorized access?
- When did it start and end? Is it still happening?

Useful audit log queries (read only):

```bash
# Server-wide, newest first
vaundro audit --limit 500
# One workspace
vaundro audit --workspace <slug> --limit 500
```

```sql
-- Events in a window, grouped by action and IP
SELECT action, ip, actor_email, count(*)
FROM audit_events
WHERE created_at BETWEEN '<start>' AND '<end>'
GROUP BY action, ip, actor_email
ORDER BY count(*) DESC;
```

Workspace owners can see their own workspace's log at `/w/{slug}/audit` or
`GET /api/v1/workspaces/{id}/audit`; share relevant entries with affected customers.

Who **opened** which transcript is in `transcript_views` (owners: `/w/{slug}/access` or
`GET /api/v1/workspaces/{id}/access-log`). To see everything one account read:

```sql
SELECT created_at, workspace_id, transcript_title, via, ip
FROM transcript_views WHERE actor_email = '[EMAIL]' AND created_at > now() - interval '30 days'
ORDER BY id;
```

Watch for one account opening many transcripts quickly, unusual `via` values, and
`workspace.exported` events in the audit log.

Administrator access to the server or database through Railway's dashboard, plus deployments and
setting changes: Railway's workspace audit log (Settings, Audit Logs) keeps these only 48 hours on
Trial and Hobby and 30 days on Pro, so the app copies them every 6 hours (`vaundro railway-audit
list`, kept at least a year; `/healthz/railway-audit` shows whether copying works). Limits
(**OPEN**): direct database connections with the password are not in Railway's log, and the copies
are lost with the database if it is lost.

**Step 3: Decide who must be told** (§5–§7) and record the reasoning, including any decision not
to notify.

**Step 4: Notify** using the templates below.

**Step 5: Recover and fix** the cause; watch the audit log closely for 30 days.

## 5. Notice to affected people (PIPA Art. 34)

- For data where we are the **controller**: notify each affected person within **72 hours** of
  becoming aware, by email (or in the app, or by another way that reaches them).
- For **Customer Content**: notify the customer within 24 hours (DPA §9). The customer, as
  controller, normally notifies its participants; we help. As processor we also carry duties
  under Art. 26(8); agree with the customer who sends what before sending. **OPEN (lawyer).**
- Notice must include: what personal information leaked; when and how; what people can do to
  reduce harm; what we are doing about it; and a contact to report damage or ask questions.
- If contact details are missing for some people, post the notice on the website for at least
  30 days. **OPEN: confirm the current requirement.**
- Notice may be delayed only to contain the breach or preserve evidence where that is unavoidable,
  and then must follow as soon as that reason ends.

## 6. Report to PIPC or KISA

Report within **72 hours** of becoming aware if **any** of these apply:

- 1,000 or more people affected;
- sensitive information or unique identifiers involved;
- caused by hacking or other unauthorized external access (any number of people).

Report through the PIPC or KISA online channel ([REPORTING URL, verify]; KISA hotline 118,
verify). Include the same items as the people's notice plus what we have done to contain it.
If facts are incomplete, report what is known and update later.

## 7. Others to notify

- **EU/UK customers:** they may have 72 hours to notify their supervisory authority under GDPR
  Art. 33, so the 24-hour customer notice matters.
- **Sub-processors / AI provider / Polar:** tell them if their systems or keys are involved.
- **Police:** consider reporting crimes (ecrm.police.go.kr, 182, verify).

## 8. Records and review

Keep an incident log for every incident, including ones that didn't need notice: timeline, data
and people affected, decisions and reasons, notices sent (copies and times), fixes. Keep it for at
least [3] years. Within 30 days, write down the cause and what changes prevent a repeat, and
update this plan.

## Templates

### Email to affected people (English)

> Subject: Security incident affecting your Vaundro information
>
> On [DATE], we learned that [WHAT HAPPENED, in plain words]. The information involved was
> [ITEMS]. It happened [WHEN AND HOW, as far as known].
>
> What we've done: [CONTAINMENT AND FIXES].
>
> What you can do: [e.g. change your password, revoke API tokens, watch for phishing emails].
>
> If you have questions or think you've been harmed, contact [OWNER FULL NAME], privacy officer,
> at [PRIVACY OFFICER EMAIL]. You can also contact the Personal Information Infringement Report
> Center (privacy.kisa.or.kr, 118).
>
> [BUSINESS NAME]

### 정보주체 통지 메일 (한국어)

> 제목: Vaundro 개인정보 유출 사실 안내
>
> [날짜]에 [발생 내용]을 확인하였습니다. 유출된 항목은 [항목]이며, [시점과 경위]에 발생하였습니다.
>
> 회사의 조치: [대응 및 개선 조치]
>
> 피해 최소화를 위해 하실 수 있는 일: [비밀번호 변경, API 토큰 폐기, 피싱 메일 주의 등]
>
> 문의 및 피해 신고: 개인정보 보호책임자 [대표자 성명], [개인정보 보호책임자 이메일].
> 개인정보침해신고센터(privacy.kisa.or.kr, 118)에도 도움을 요청하실 수 있습니다.
>
> [상호]

### Notice to a customer (processor to controller)

> Subject: Security incident affecting your Vaundro workspace [WORKSPACE]
>
> We are writing under §9 of our Data Processing Agreement. On [DATE/TIME, KST] we became aware
> of [WHAT HAPPENED]. Affected: [DATA CATEGORIES], about [NUMBER] people / [NUMBER] records in
> workspace [WORKSPACE]. Likely consequences: [...]. Actions taken: [...]. Relevant audit log
> entries are attached / visible at /w/[slug]/audit. Next update by [TIME]. Contact: [OWNER FULL
> NAME], [PRIVACY OFFICER EMAIL], [PHONE].
