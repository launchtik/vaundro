# Accessibility review

**Status: reviewed against WCAG 2.2 AA with automated checks and keyboard testing. Not a formal audit, and
no claim of WCAG conformance is made.** No screen reader (NVDA, JAWS, VoiceOver, TalkBack) has been run on the
app yet; that check is still open.

Last review: 14 December 2026, the web app (app.vaundro.com and the demo), on main plus the changes in the
pull request that added this file. The marketing site (`site/`) was not part of this review.

## How it was checked

- **Automated:** axe-core 4.14 with the WCAG 2.0, 2.1 and 2.2 A/AA rules and axe's best-practice rules, on
  sign-in, first-run setup, the not-found page, the workspace, a project, a transcript, highlights, search, AI analysis, members,
  activity log, transcript access, workspace settings and account. Colour contrast is part of these rules.
- **Keyboard:** tabbing through each of those pages in Chromium, checking every stop shows a focus outline,
  the order follows the page, and the main tasks can be done without a mouse.
- **Reflow and zoom:** the same pages at 640 px wide (a 1280 px screen at 200% zoom) and at 320 px, checking
  that nothing needs sideways scrolling.
- **Reduced motion:** the stylesheets and scripts were read for animation.

## Results

| Area | Result |
|---|---|
| Automated rules (axe) | Pass on every page listed, after the fixes below. Before: link told apart by colour only in the demo notice, the demo notice outside any page region, two navigation regions with no names, empty table header cells on Members |
| Visible focus | Pass: every tab stop shows an outline |
| Tab order | Pass: header, then the page, in reading order |
| Skipping repeated links | **Added:** a "Skip to content" link, the first tab stop on every page |
| Page titles and headings | Pass: one main heading per page, sections under it |
| Names of links, buttons and fields | Pass in axe; the new-highlight popover's tag field now says the tags are comma separated |
| Adding a highlight without a mouse | **Added.** Before: highlights could only be made by selecting text with a mouse or touch; keyboard selection in the transcript needs the browser's caret browsing mode, which few people know. Now "Highlight by typing the words" above the transcript finds the words and opens the same popover |
| New-highlight popover | **Fixed:** it is announced as a dialog, existing tags are buttons that work from the keyboard and say whether they are on (before: plain text you could only click), Escape closes it and focus goes back to where it was |
| Sidebar (workspace menu) | **Added.** A `nav` landmark with the current page marked (`aria-current`). The fold button says whether the sidebar is open (`aria-expanded`). On narrow screens it opens as a dialog from the Menu button: focus goes to the current page's link, the rest of the page is inert, and Escape, ✕ or a tap outside closes it and puts focus back on Menu |
| Menus and popovers closing with Escape | Pass for the highlight popover. The app's other folding sections are native details elements |
| Screen-reader announcements | Errors and confirmations use alert and status roles. **Added:** a recording being transcribed announces each new stage, not every percent |
| Keyboard shortcuts (WCAG 2.1.4) | **Added** (master plan step 46, [keyboard-shortcuts.md](keyboard-shortcuts.md)): single keys only, never with Ctrl, Alt or Cmd; they do nothing in fields, menus or open dialogs, and can be turned off in the sheet that `?` opens or on the Help page. Every action also has a button or link |
| Colour contrast | Pass in axe, including link and muted text. Text over the grid background can't be measured by axe; it was read by eye in screenshots |
| 200% zoom / reflow | Pass at 640 px and 320 px (the search page's filter box, 34 px too wide at 320 px, was fixed by the phone layout change merged just before) |
| Reduced motion | Pass: the only animations (folding sections, scrolling to a highlight) already stop when reduced motion is asked for. **Added:** a rule that turns off every transition and animation then |

## Still open

- A pass with real screen readers: NVDA or JAWS on Windows, VoiceOver on Mac and iPhone, TalkBack on Android.
- People who use speech input or switch devices have not been asked.
- Highlights are still made from a text match: if the words appear more than once, "Highlight by typing" picks
  the first and says how many it found, so more words are needed to pick a later one.
- The new-highlight popover does not keep focus inside it; tabbing past its buttons moves on to the page.
- The marketing site needs its own review.
