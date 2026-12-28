**To show a folder in Finder, use `open_folder`** (with `--helper`):
`{"action": "open_folder", "params": {"path": "/abs/path"}}` — no selector.
Finder shows the folder without coming to the front (no keys, no sheet).
Only an existing plain folder; packages and apps are refused. Verify with a
postcondition on the window, e.g. `{"field": {"role": "Window", "title":
"<folder name>"}, "attribute": "Title", "equals": "<folder name>"}`, then
read `statusBarText` with `"in_focused_window": true` for the item count.
Prefer this over Go > Go to Folder…: that menu brings Finder to the front
(Haejo reports the app observed in front and stops sending after that step).

For Finder, use `Return` with `--helper` in the Go to Folder sheet's path field
(`"identifier": "PathTextField"` inside the `GoToWindow` sheet), to confirm a
path you put there with `set_value`. The step must say
`"is_submit": true`, carry the same binding, and verify with an exact
`equals` (e.g. the Finder window's `Title` is the folder's name) — a
postcondition already true before the press is refused. Other bound submits
require their advertised capability, declared meaning and observed result.

For Safari address editing and loaded-page evidence, read [Safari](safari.md).

**Use `menu` for commands that live in the menu bar** — save, copy, open a
folder, new window. It takes a title path and **no selector at all** — a menu
step that carries one is refused. Write the selector fields you know; a selector that carries just a
role — "click a Button" — matches nothing specific. Each level
may list the names of the same command in different languages. Never list two
different commands: an unsaved document shows `Save…` and `Save As…` together,
and a level that matches both is refused as ambiguous.

```jsonc
{ "action": "menu",
  "params": { "path": [["File", "파일"], ["Save As…", "별도 저장…"]] },
  "postcondition": { "contains": "save-panel" } }
```

Menu items are not in the ordinary observation tree (an app's menu bar can be
large), so they are addressed by title. Neither backend raises the app to the
user's foreground. A disabled responder command may require explicit observed
window preparation and fresh menu-state verification; its effect is confirmed
by observation, since a successful dispatch alone proves delivery only.

A disabled command in a background app's main window gets one temporary
window preparation inside the same `menu` step, undone before it returns.
When the command opens an inline name editor (Finder New Folder), give the
name in the same step with `text` — a separate later step finds the editor
already closed. Verify the name on disk, not the reply:

```jsonc
{ "action": "menu",
  "params": { "path": [["File", "파일"], ["New Folder", "새로운 폴더"]], "text": "Reports" } }
```

`text` is refused unless that preparation ran; a failure after the press is
`effect: unknown`: the press may have taken effect, so check the screen first.
