/*
 * Schema form — draw an editable form from a JSON schema.
 *
 *   const form = mountSchemaForm(container, schema, doc, {
 *     labelFor: (key) => "Time zone",            // a stored name as words
 *     choicesFor: (path) => [["disc", "Filesystem"], "b"] | null, // closed lists (UI rule U2)
 *     skip: ["name"],                            // keys of the document it leaves alone
 *     onChange: (doc) => {},
 *   });
 *   form.getValue(); form.setValue(doc);
 *
 * ``container`` is a form's field grid (_form.html ``fields``); every field
 * and group in it looks like the ones the templates draw. Objects with
 * listed properties become groups that fold, maps (objects with
 * `additionalProperties`) become named groups you can add and remove, enums /
 * booleans / closed lists become selects and tick boxes, and every
 * description sits under a "?" tip (UI rule U3). An empty field removes its
 * key, so a document only ever holds what was filled in.
 */

const tip = (text) => (window.Ovid2HelpTip ? window.Ovid2HelpTip.tip(text) : document.createTextNode(""));

function el(tag, attrs, ...children) {
  const node = document.createElement(tag);
  for (const [key, value] of Object.entries(attrs || {})) {
    if (value === false || value == null) continue;
    if (key === "class") node.className = value;
    else if (key === "text") node.textContent = value;
    else node.setAttribute(key, value === true ? "" : value);
  }
  for (const child of children) if (child) node.append(child);
  return node;
}

function resolve(schema, root) {
  let node = schema || {};
  for (let guard = 0; guard < 20; guard += 1) {
    if (node.$ref) {
      node = node.$ref.replace(/^#\//, "").split("/").reduce((acc, key) => (acc || {})[key], root) || {};
    } else if (Array.isArray(node.anyOf)) {
      const real = node.anyOf.filter((option) => option.type !== "null");
      node = { ...node, ...(real[0] || {}), anyOf: undefined };
    } else if (Array.isArray(node.allOf) && node.allOf.length === 1) {
      node = { ...node, ...node.allOf[0], allOf: undefined };
    } else {
      break;
    }
  }
  return node;
}

function typeOf(schema) {
  const type = Array.isArray(schema.type) ? schema.type.find((t) => t !== "null") : schema.type;
  if (type) return type;
  if (schema.enum || "const" in schema) return "string";
  return schema.properties || schema.additionalProperties ? "object" : "string";
}

const isGroup = (schema) => typeOf(schema) === "object"
  && (schema.properties || typeof schema.additionalProperties === "object");

function describe(schema) {
  const parts = [schema.description || ""];
  if (schema["x-ovid2-env"]) parts.push("Environment variable: " + schema["x-ovid2-env"] + ".");
  if ((schema["x-ovid2-restart"] || []).length) parts.push("Restart: " + schema["x-ovid2-restart"].join(", ") + ".");
  if (schema["x-ovid2-status"] === "inert") parts.push("Stored, but no service reads this setting yet.");
  return parts.filter(Boolean).join(" ");
}

/* A choice is its value, or a value with the text to show. */
const pairs = (values) => values.map((value) => (Array.isArray(value) ? [String(value[0]), value[1]] : [String(value), String(value)]));

let counter = 0;

export function mountSchemaForm(container, rootSchema, initial, options = {}) {
  let doc = structuredClone(initial || {});
  const choicesFor = options.choicesFor || (() => null);
  const labelFor = options.labelFor || ((key) => key.replace(/_/g, " "));
  const skipped = new Set(options.skip || []);
  const changed = () => options.onChange && options.onChange(pruned(doc));

  function label(text, schema, forId) {
    const node = el("div", { class: "pg-field-label" }, el("label", { for: forId, text }));
    const more = describe(schema);
    if (more) node.append(" ", tip(more));
    if (schema["x-ovid2-status"] === "inert") node.append(" ", el("span", { class: "badge is-off", text: "Not in use yet" }));
    return node;
  }

  function select(values, current, onPick) {
    const node = el("select", {}, el("option", { value: "", text: "Not set" }));
    const listed = pairs(values);
    for (const [value, text] of listed) node.append(el("option", { value, text }));
    if (current != null && current !== "" && !listed.some(([value]) => value === String(current))) {
      node.append(el("option", { value: String(current), text: current + " (not in the list)" }));
    }
    node.value = current == null ? "" : String(current);
    node.addEventListener("change", () => onPick(node.value === "" ? undefined : node.value));
    return node;
  }

  function scalar(schema, path, current, onSet) {
    const type = typeOf(schema);
    const listed = choicesFor(path);
    if (schema.enum || listed) {
      const values = listed || schema.enum.filter((value) => value !== null).map((value) => [value, labelFor(String(value))]);
      const cast = type === "integer" || type === "number" ? Number : (value) => value;
      return select(values, current, (value) => onSet(value === undefined ? undefined : cast(value)));
    }
    if (type === "boolean") {
      return select([["true", "Yes"], ["false", "No"]], current == null ? "" : String(current),
        (value) => onSet(value === undefined ? undefined : value === "true"));
    }
    const numeric = type === "integer" || type === "number";
    const input = el("input", {
      type: numeric ? "number" : "text",
      step: type === "number" ? "any" : null,
      min: schema.minimum, max: schema.maximum,
      value: current == null ? "" : String(current),
      autocomplete: "off",
    });
    input.addEventListener("input", () => {
      if (input.value === "") onSet(undefined);
      else onSet(numeric ? Number(input.value) : input.value);
    });
    return input;
  }

  function list(schema, path, current, onSet) {
    const items = resolve(schema.items, rootSchema);
    const listed = choicesFor(path) || items.enum;
    const chosen = new Set((current || []).map(String));
    if (listed) {
      const box = el("div", { class: "pg-checks" });
      const all = pairs(listed);
      for (const value of chosen) if (!all.some(([known]) => known === value)) all.push([value, value]);
      for (const [value, text] of all) {
        const check = el("input", { type: "checkbox", checked: chosen.has(value) });
        check.addEventListener("change", () => {
          if (check.checked) chosen.add(value); else chosen.delete(value);
          onSet(all.map(([known]) => known).filter((known) => chosen.has(known)));
        });
        box.append(el("label", {}, check, document.createTextNode(text)));
      }
      if (!all.length) box.append(el("span", { class: "pg-quiet", text: "Nothing to choose from." }));
      return box;
    }
    const area = el("textarea", { rows: "3", spellcheck: "false", placeholder: "One per line" });
    area.value = (current || []).join("\n");
    area.addEventListener("input", () => {
      const lines = area.value.split("\n").map((line) => line.trim()).filter(Boolean);
      onSet(lines.length ? lines : undefined);
    });
    return area;
  }

  function freeform(current, onSet, row) {
    const area = el("textarea", { rows: "4", class: "mono", spellcheck: "false" });
    const wrong = el("p", { class: "pg-field-error", hidden: true, text: "This is not valid JSON." });
    area.value = current && Object.keys(current).length ? JSON.stringify(current, null, 2) : "";
    area.addEventListener("input", () => {
      if (area.value.trim() === "") { wrong.hidden = true; onSet({}); return; }
      try {
        const parsed = JSON.parse(area.value);
        wrong.hidden = typeof parsed === "object" && parsed !== null && !Array.isArray(parsed);
        if (wrong.hidden) onSet(parsed);
      } catch (_error) {
        wrong.hidden = false;
      }
    });
    row.append(area, wrong);
  }

  function setKey(holder, key, value) {
    if (value === undefined) delete holder[key];
    else holder[key] = value;
    changed();
  }

  function group(text, schema, path, value, remove) {
    const summary = el("summary", {
      text, "data-assistant-control": "form-group", "data-assistant-item": path, "data-assistant-label": "Group of settings",
    });
    const more = describe(schema);
    if (more) summary.append(" ", tip(more));
    const body = el("div", { class: "form-advanced-body pg-fields" }, ...fields(schema, path, value));
    if (remove) {
      const button = el("button", { type: "button", class: "button", text: "Remove " + text, "data-assistant-control": "off" });
      button.addEventListener("click", remove);
      body.append(el("div", { class: "pg-section-save" }, button));
    }
    const top = !path.includes(".");
    return el("details", { class: "form-advanced" + (top ? " is-section" : ""), open: top }, summary, body);
  }

  // ``named`` entries keep the name the operator gave them.
  function field(key, rawSchema, path, holder, named) {
    const schema = resolve(rawSchema, rootSchema);
    const type = typeOf(schema);
    const text = named ? key : labelFor(key);
    if (isGroup(schema)) {
      // Groups always exist in the working copy; empty ones are pruned on output.
      if (holder[key] == null || typeof holder[key] !== "object" || Array.isArray(holder[key])) holder[key] = {};
      return group(text, schema, path, holder[key], named);
    }
    const id = "sf-" + (counter += 1);
    const row = el("div", { class: "pg-field" }, label(text, schema, id));
    const set = (value) => setKey(holder, key, value);
    if (type === "object") freeform(holder[key], set, row);
    else if (type === "array") row.append(list(schema, path, holder[key], set));
    else row.append(scalar(schema, path, holder[key], set));
    if (type === "object" || type === "array") row.classList.add("pg-field--wide");
    const control = row.querySelector("input,select,textarea");
    if (control) control.id = id;
    if (named) {
      const button = el("button", { type: "button", class: "button small", text: "Remove", "aria-label": "Remove " + key, "data-assistant-control": "off" });
      button.addEventListener("click", named);
      row.querySelector(".pg-field-label").append(button);
    }
    return row;
  }

  // The fields of one object, then its groups, then its named entries.
  function fields(schema, path, value) {
    const known = schema.properties || {};
    const at = (key) => (path ? path + "." + key : key);
    const listed = Object.entries(known).filter(([key, child]) => !("const" in child) && !(path === "" && skipped.has(key)));
    const grouped = listed.filter(([, child]) => isGroup(resolve(child, rootSchema)));
    const out = [...listed.filter((entry) => !grouped.includes(entry)), ...grouped]
      .map(([key, child]) => field(key, child, at(key), value));
    if (typeof schema.additionalProperties !== "object") return out;

    const entries = el("div", { class: "pg-fields pg-field--wide" });
    const draw = () => {
      entries.replaceChildren(...Object.keys(value).filter((key) => !(key in known)).map((name) => (
        field(name, schema.additionalProperties, at(name), value, () => { delete value[name]; changed(); draw(); })
      )));
    };
    draw();
    const what = window.Ovid2Words.inSentence(labelFor(path.split(".").pop()));
    const id = "sf-" + (counter += 1);
    const name = el("input", { type: "text", id, autocomplete: "off", spellcheck: "false", placeholder: "Name" });
    const add = el("button", { type: "button", class: "button", text: "Add", "data-assistant-control": "off" });
    const enter = () => {
      const typed = name.value.trim();
      if (!typed || typed in value) return;
      const kind = typeOf(resolve(schema.additionalProperties, rootSchema));
      value[typed] = kind === "object" ? {} : kind === "array" ? [] : "";
      name.value = "";
      changed();
      draw();
    };
    add.addEventListener("click", enter);
    name.addEventListener("keydown", (event) => {
      if (event.key === "Enter") { event.preventDefault(); enter(); }
    });
    out.push(entries, el("div", { class: "pg-field pg-field--wide" },
      el("div", { class: "pg-field-label" }, el("label", { for: id, text: "Add to " + what })),
      el("div", { class: "pg-inline" }, el("span", {}, name), add)));
    return out;
  }

  function pruned(node) {
    if (Array.isArray(node)) return node.slice();
    if (node === null || typeof node !== "object") return node;
    const out = {};
    for (const [key, value] of Object.entries(node)) {
      const kept = pruned(value);
      const empty = kept === undefined || kept === ""
        || (typeof kept === "object" && kept !== null && !Array.isArray(kept) && !Object.keys(kept).length);
      if (!empty) out[key] = kept;
    }
    return out;
  }

  function render() {
    container.replaceChildren(...fields(resolve(rootSchema, rootSchema), "", doc));
  }

  render();
  return {
    getValue: () => pruned(doc),
    setValue: (next) => { doc = structuredClone(next || {}); render(); },
  };
}
