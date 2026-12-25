/*
 * The Edit pipeline form (/pipelines/<name>/edit, templates/pipeline_edit.html):
 * New pipeline's flow and fields for a pipeline that exists. It says what the
 * form still needs, or that a change is not saved yet.
 */

import { PipelineForm, onPage } from "/static/pipeline_form.js";
import { TickList } from "/static/tick_list.js";

class EditPipeline extends PipelineForm {
  constructor(root) {
    super(root, document.getElementById("edit-pipeline-form"));
    const list = document.getElementById("tables-list");
    this.tables = list && new TickList(list);
    this.note = this.form.querySelector("[data-tables-note]");
    this.syncStarts();
    this.atFirst = this.values();
    this.render();
  }

  values() {
    return JSON.stringify([...this.form.elements].filter((el) => el.name)
      .map((el) => [el.name, el.matches("[type=radio], [type=checkbox]") ? el.checked : el.value]));
  }

  missing() {
    const spec = this.spec();
    return this.collect((add) => {
      this.needName(add);
      if (spec.tables_mode === "explicit" && this.value("tables_open") !== "1" && !this.value("tables")) {
        add("Tables", "Name the tables, or choose them at run time.", "#tables-block");
      }
      this.needSide(add, "input");
      this.needSide(add, "output");
      this.needStart(add);
      if (spec.tables_mode === "all" && this.value("tables_mode") === "pick" && this.tables && !this.tables.values().length) {
        add("Tables", "Pick at least one table.", "#tables-row");
      }
      if (spec.uses_transformations && !this.value("transformations")) add("Stages", "Keep at least one stage.", "#stages-block");
    });
  }

  /* The page opens with nothing to do: say when that changes. After a refused
   * save it comes back with what was typed (static/form_page.js). */
  done() {
    if (!this.atFirst) return "";
    const same = this.values() === this.atFirst && !("unsaved" in this.form.dataset);
    return same ? "" : "Not saved yet";
  }

  render() {
    if (this.tables && this.note) {
      this.note.textContent = this.tables.values().length + " of " + this.tables.boxes().length + " tables picked.";
    }
    super.render();
  }
}

onPage("pipeline-edit", (root) => new EditPipeline(root));
