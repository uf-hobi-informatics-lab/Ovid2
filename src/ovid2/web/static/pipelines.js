// Pipelines list page: the filters and the count.
//
// The server renders every row, so with JavaScript disabled the page is
// fully usable. This module hides and shows rows (``.pipeline-row``) and
// writes "2 of 6 shown" over the server's count while a filter is on.

const bar = document.querySelector("[data-pipeline-filters]");
if (bar) {
  const inputs = Array.from(bar.querySelectorAll("[data-filter]"));
  const rows = Array.from(document.querySelectorAll(".pipeline-row"));
  const counter = bar.querySelector("[data-list-count]");
  const allText = counter ? counter.textContent : "";
  const noMatches = document.getElementById("pf-no-matches");

  const criteria = () => {
    const c = {};
    for (const el of inputs) {
      c[el.dataset.filter] = el.value.trim().toLowerCase();
    }
    return c;
  };

  const rowMatches = (row, c) => {
    if (c.name && !row.dataset.name.includes(c.name)) return false;
    if (c.kind && row.dataset.kind !== c.kind) return false;
    if (c.trigger && row.dataset.trigger !== c.trigger) return false;
    if (c.enabled && row.dataset.enabled !== c.enabled) return false;
    if (c.cdm && !row.dataset.cdm.includes(c.cdm)) return false;
    if (c.input_cdm && (row.dataset.inputCdm || "") !== c.input_cdm) return false;
    return true;
  };

  const apply = () => {
    const c = criteria();
    let visibleTotal = 0;
    for (const row of rows) {
      const show = rowMatches(row, c);
      row.hidden = !show;
      if (show) visibleTotal += 1;
    }
    if (counter) {
      counter.textContent =
        visibleTotal === rows.length ? allText : `${visibleTotal} of ${rows.length} shown`;
    }
    if (noMatches) noMatches.hidden = visibleTotal !== 0;
  };

  for (const el of inputs) {
    const evt = el.tagName === "SELECT" ? "change" : "input";
    el.addEventListener(evt, apply);
  }
  apply();
}
