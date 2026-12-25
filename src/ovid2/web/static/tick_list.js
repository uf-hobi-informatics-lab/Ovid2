/*
 * A long list to tick some of: the tables or the checks of a run.
 *
 *   <div class="pg-ticks" aria-label="Tables">
 *     <label><input type="checkbox" name="tables_pick" value="visit"> visit</label> …
 *   </div>
 *
 * (``pg-choices`` instead of ``pg-ticks``: one per line, for longer texts.)
 *
 * Adds one line above the list: "All" ticks or clears what the list shows,
 * and a long list gets a field that narrows it. The page's script may draw
 * the list (``draw``) and reads what is ticked (``values``). A change of
 * "All" fires a ``change`` event on the list, like a single tick does.
 * Without JavaScript the list works box by box.
 */

const LONG = 12;

export class TickList {
  constructor(list) {
    this.list = list;
    this.head = document.createElement("div");
    this.head.className = "pg-ticks-head";
    const label = document.createElement("label");
    this.all = document.createElement("input");
    this.all.type = "checkbox";
    this.all.dataset.assistantControl = "off";
    label.append(this.all, " All");
    this.search = document.createElement("input");
    this.search.type = "search";
    this.search.placeholder = "Find…";
    this.search.setAttribute("aria-label", "Find in: " + (list.getAttribute("aria-label") || "the list"));
    this.search.autocomplete = "off";
    this.head.append(label, this.search);
    list.before(this.head);

    // A click sends both events; the page's own listeners must see neither before the list has changed.
    this.all.addEventListener("input", (ev) => ev.stopPropagation());
    this.all.addEventListener("change", (ev) => {
      ev.stopPropagation();
      for (const box of this.shown()) box.checked = this.all.checked;
      list.dispatchEvent(new Event("change", { bubbles: true }));
    });
    this.search.addEventListener("input", (ev) => { ev.stopPropagation(); this.narrow(); });
    this.search.addEventListener("keydown", (ev) => { if (ev.key === "Enter") ev.preventDefault(); });
    list.addEventListener("change", () => this.sync());
    this.sync();
  }

  boxes() { return [...this.list.querySelectorAll('input[type="checkbox"]')]; }
  shown() { return this.boxes().filter((box) => !box.closest("label").hidden); }
  values() { return this.boxes().filter((box) => box.checked).map((box) => box.value); }

  /* ``items``: {value, text, note, on}, in the order to show them. */
  draw(items, name) {
    for (const box of this.boxes()) box.closest("label").remove();
    for (const item of items) {
      const label = document.createElement("label");
      const box = document.createElement("input");
      box.type = "checkbox";
      box.name = name;
      box.value = item.value;
      box.checked = !!item.on;
      label.append(box, " " + item.text);
      if (item.note) {
        const note = document.createElement("span");
        note.className = "pg-quiet";
        note.textContent = item.note;
        label.append(" ", note);
      }
      this.list.append(label);
    }
    this.search.value = "";
    this.sync();
  }

  tick(values) {
    const on = new Set(values);
    for (const box of this.boxes()) box.checked = on.has(box.value);
    this.sync();
  }

  narrow() {
    const wanted = this.search.value.trim().toLowerCase();
    for (const box of this.boxes()) {
      const label = box.closest("label");
      label.hidden = !!wanted && !label.textContent.toLowerCase().includes(wanted);
    }
    this.sync();
  }

  /* Put the list away, or bring it back. */
  show(on) { this.list.hidden = !on; this.sync(); }

  sync() {
    const boxes = this.boxes();
    const shown = this.shown();
    const on = shown.filter((box) => box.checked).length;
    this.head.hidden = this.list.hidden || boxes.length < 2;
    this.search.hidden = boxes.length < LONG;
    this.all.checked = on > 0 && on === shown.length;
    this.all.indeterminate = on > 0 && on < shown.length;
  }
}
