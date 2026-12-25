/*
 * "Run" on a saved pipeline (templates/_run_window.html): a
 * [data-run-pipeline] button opens the one window of the page, which asks
 * for what the pipeline leaves open (data-run-asks: input, output, tables).
 * Its form goes to where the button's own form goes, POST
 * /pipelines/<name>/run. The sides are chosen with static/location_picker.js.
 */

const dialog = document.getElementById("run-pipeline");
const form = dialog && dialog.querySelector("form");
const tables = form && form.elements.tables;
const asks = new Map(form ? [...form.querySelectorAll("[data-run-ask]")].map((node) => [node.dataset.runAsk, node]) : []);

/* What the window still needs of this part, or not. */
function answered(what) {
  if (asks.get(what).hidden) return true;
  if (what === "tables") return !!tables.value.trim() || tables.dataset.empty === "all";
  return !!(form.elements[what + "_address"].value || form.elements[what + "_connection"].value);
}

function explain(what, wrong) {
  const node = asks.get(what);
  node.classList.toggle("is-invalid", wrong);
  node.querySelector("[data-run-error]").hidden = !wrong;
}

function open(button) {
  const wanted = button.dataset.runAsks.split(" ");
  const canListTables = "runAllTables" in button.dataset;
  form.action = button.form.action;
  dialog.querySelector("[data-run-name]").textContent = button.dataset.runPipeline;
  const row = button.closest(".pg-row");
  if (row) dialog.querySelector("[data-run-flow]").replaceChildren(row.querySelector(".pg-flowline").cloneNode(true));
  for (const [what, node] of asks) {
    node.hidden = !wanted.includes(what);
    explain(what, false);
    const picker = node.querySelector("[data-location-picker]");
    if (picker && picker.ovid2Picker) picker.ovid2Picker.reset();
  }
  tables.disabled = asks.get("tables").hidden;
  tables.value = tables.disabled ? "" : button.dataset.runTables;
  tables.dataset.empty = canListTables ? "all" : "";
  tables.placeholder = canListTables ? "All tables" : "patient visit";
  window.Ovid2Dialog.open(dialog.id);
}

if (form) {
  document.addEventListener("click", (ev) => {
    const button = ev.target.closest("[data-run-pipeline]");
    if (!button) return;
    ev.preventDefault();
    open(button);
  });
  form.addEventListener("submit", (ev) => {
    const missing = [...asks.keys()].filter((what) => !answered(what));
    for (const what of asks.keys()) explain(what, missing.includes(what));
    if (!missing.length) return;
    ev.preventDefault();
    asks.get(missing[0]).scrollIntoView({ block: "nearest" });
  });
  const settle = () => { for (const what of asks.keys()) if (answered(what)) explain(what, false); };
  form.addEventListener("input", settle);
  document.addEventListener("ovid2:slot-change", settle);
}
