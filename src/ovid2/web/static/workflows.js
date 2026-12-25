/*
 * Workflows — the filters of the list (templates/workflows.html). Every row
 * shows without this script.
 */
const bar = document.querySelector("[data-wf-filters]");
if (bar) {
  const rows = Array.from(document.querySelectorAll("[data-wf-row]"));
  const count = bar.querySelector("[data-list-count]");
  const all = count.textContent;
  const none = document.querySelector("[data-wf-no-match]");
  const apply = () => {
    const f = {};
    bar.querySelectorAll("[data-wf-filter]").forEach((el) => { f[el.dataset.wfFilter] = (el.value || "").trim().toLowerCase(); });
    let shown = 0;
    for (const row of rows) {
      const ok = (!f.name || row.dataset.name.includes(f.name)) &&
        (!f.trigger || row.dataset.trigger === f.trigger) &&
        (!f.enabled || row.dataset.enabled === f.enabled);
      row.hidden = !ok;
      if (ok) shown++;
    }
    count.textContent = shown === rows.length ? all : `${shown} of ${rows.length} shown`;
    if (none) none.hidden = shown !== 0;
  };
  bar.addEventListener("input", apply);
  bar.addEventListener("change", apply);
  apply();  // ?q= (url_filter.js) may have filled the search box
}
