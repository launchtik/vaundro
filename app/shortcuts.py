"""Keyboard shortcuts (master plan step 46, all plans): the list the help sheet and the Help page show.

`app/static/shortcuts.js` does what each key says; tests/test_shortcuts.py checks the two agree. Rules for a new
shortcut: a single key or a "g" then a key, never with Ctrl, Alt or Cmd (those belong to the browser and to
screen readers); it does nothing while focus is in a field, a menu or a dialog; and it has to work as a button
or link too, because people can turn the single-key shortcuts off (WCAG 2.1.4).
"""

from dataclasses import dataclass


@dataclass(frozen=True)
class Shortcut:
    keys: tuple[str, ...]   # pressed one after the other: ("g", "i") is g, then i
    action: str
    editors_only: bool = False


GROUPS: list[tuple[str, list[Shortcut]]] = [
    ("Anywhere", [
        Shortcut(("/",), "Search"),
        Shortcut(("?",), "Show these shortcuts"),
        Shortcut(("g", "i"), "Go to your inbox"),
        Shortcut(("g", "w"), "Go to the workspace's projects"),
        Shortcut(("g", "h"), "Go to all highlights in the workspace"),
        Shortcut(("g", "p"), "Go to this project"),
    ]),
    ("Lists of interviews, highlights and search results", [
        Shortcut(("j",), "Next item"),
        Shortcut(("k",), "Previous item"),
        Shortcut(("o",), "Open the item"),
    ]),
    ("In an interview", [
        Shortcut(("h",), "New highlight: type words from the transcript", editors_only=True),
        Shortcut(("t",), "Tag the chosen highlight", editors_only=True),
        Shortcut(("n",), "Next interview"),
        Shortcut(("p",), "Previous interview"),
    ]),
]


def all_shortcuts() -> list[Shortcut]:
    return [s for _, items in GROUPS for s in items]
