---
title: Pressing page controls
summary: Agent Ovid can press the view controls of the page you are on — collapse, expand, tabs, overlays, Test buttons — and move around the Data Space; never Save, Run or Delete.
audience: [user, admin, developer]
---

**Agent Ovid** can press the buttons on your page that only change what you
*see*. Ask in plain words, typed or in [voice mode](voice.md):

```text
"collapse all the workflows"         ─► navigator: collapse all
"show the heat overlay"              ─► navigator: overlays › heat on
"turn off running on top"            ─► navigator: running on top off
"open the demo_blob account"         ─► Data Space: the account opens in the tree
"show me the DEMOGRAPHIC sample"     ─► Data Space: the table opens on Sample data
"test the lake storage account"      ─► Storage: that card's Test button
```

Each press shows in the chat with an **Undo** button.

## What Ovid can press

- **View controls.** Collapse and expand, tabs, menus, overlays, layer
  toggles, sort and filter choices, zoom, and "Advanced" sections.
- **Test buttons.** The Test and Test all buttons on Storage, Locations,
  Engines and LLMs, and Refresh / Count rows in the Data Space. They read,
  and change nothing.

Ovid sees each control's name, label and state (on, off, open, closed). He
does not see what the page shows inside tables.

## What stays yours

**Save**, **Run**, **Delete**, **Cancel**, **Approve**, **Export** and every
button that changes data or settings are never offered to Ovid. He can open
the page and [fill a form](edit-pages.md), but only you press those. Pages
for secrets, users, installation, approvals and sign-in offer him nothing.

## The Data Space

Ovid can take you to any place in the [Data Space](../03-web-panel/dataspace.md): an
account, a folder or schema, or a table on its **Fields**, **Sample data** or
**Definition** tab. On the Data Space page the tree moves in place, and Undo
takes you back.

- **Sample rows stay on your screen.** When Ovid opens the Sample data tab,
  your own browser reads the rows and only you see them. Ovid never receives
  row values. If you ask him to *read* rows himself, that still needs an
  [approval](approvals.md).
- **Schemas.** To explain a table, Ovid reads its fields and types (metadata
  only) and can open the Fields or Definition tab for you.
- **Spoken names.** Names heard in voice mode are matched to the accounts
  and folders the page lists, so "demo blob east" finds `demo_blob-east_us2`.

## For developers

A control is offered only when its markup says
`data-assistant-control="<name>"`; `="off"` keeps it out. Repeated controls
share a name and add `data-assistant-item`. The contract test
`test_assistant_control_coverage.py` fails the build when a new button,
summary or view toggle has no marker, or when a Save / Run / Delete control
is not `off`.
