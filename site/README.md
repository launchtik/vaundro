# Waitlist page

A static page for the hosted Vaundro waitlist: `index.html` and `style.css`,
no build step and no external scripts, fonts or trackers.

Not deployed and not connected to anything yet.

Before publishing:

1. Pick a form or email service and replace both `action` and `data-endpoint`
   on the form in `index.html` (search for `REPLACE_WITH_FORM_ENDPOINT`). The
   script posts the form as `FormData` with `Accept: application/json`; adjust
   it if the service expects something else. Until the placeholder is replaced,
   the form shows "The waitlist isn't open yet" and sends nothing.
2. Confirm the hosted plan names and what each one includes (marked as drafts
   in the HTML comment above the plans).
3. Fill in the placeholders in `privacy.html` (draft waitlist privacy notice) and get the
   notice and the consent box under the form reviewed. See `docs/legal/`.
4. Add the demo GIF where the `DEMO GIF` comment is.

Preview locally with `python -m http.server -d site 8080` and open
http://localhost:8080.
