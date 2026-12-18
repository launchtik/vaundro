# Keyboard shortcuts

On every plan, and in self-hosted servers. Press `?` on any page when you're signed in to see them, or open
**Keyboard shortcuts** in the sidebar. The same list is on the Help page (`/help#shortcuts`).

| Keys | What they do | Where |
|---|---|---|
| `/` | Search (the box in the top bar) | Anywhere with a search box |
| `?` | Show the shortcuts | Anywhere |
| `g` then `i` | Go to your inbox | Anywhere |
| `g` then `w` | Go to the workspace's projects | Inside a workspace |
| `g` then `h` | Go to all highlights in the workspace | Inside a workspace |
| `g` then `p` | Go to this project | Inside a project |
| `j` / `k` | Next / previous item | Highlights on an interview, the interview list on a project, highlight pages, search results |
| `o` | Open the item (on an interview: show the highlight's passage in the transcript) | The same lists |
| `h` | New highlight: opens "Highlight by typing the words" | An interview, editors and owners |
| `t` | Tag the highlight chosen with `j` / `k` | An interview, editors and owners |
| `n` / `p` | Next / previous interview, in the order of the project's list | An interview |

To highlight with the mouse or Shift and the arrow keys, select the words in the transcript as before; the
highlight box opens by itself.

## How they stay out of the way

- No shortcut uses Ctrl, Alt, Option or Cmd, so the browser's own keys and screen-reader keys keep working.
- Nothing happens while you type in a field, while a menu, a date picker or the highlight box is open, or while a
  dialog is open.
- A screen reader in browse mode takes single letters for its own moves before the page sees them, so they keep
  doing what the screen reader says.
- They can be turned off: untick **Use single-key shortcuts** in the sheet or on the Help page. The browser
  remembers it (WCAG 2.1.4, character key shortcuts). Turned off, `?` does nothing too; the sheet still opens
  from **Keyboard shortcuts** in the sidebar, where they can be turned back on.
- Every shortcut has a button or link that does the same thing, so nothing needs the keyboard.

## Adding one

The list is `app/shortcuts.py` and the keys are handled in `app/static/shortcuts.js`.
`tests/test_shortcuts.py` fails when the two disagree; `tests/browser/test_browser_shortcuts.py` presses them in
Chromium.
