/*
 * Schema form — draw an editable form from a JSON schema.
 *
 *   const form = mountSchemaForm(container, schema, doc, {
 *     choicesFor: (path) => ["a", "b"] | null,   // closed value lists (UI rule U2)
 *     onChange: (doc) => {},
 *   });
 *   form.getValue(); form.setValue(doc);
 *
 * Objects with listed properties become collapsible sections, maps (objects
 * with `additionalProperties`) become named entries you can add and remove,
 * enums / booleans / closed lists become selects and checkboxes, and every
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

const title = (key) => key.replace(/_/g, " ");

function describe(schema) {
  const parts = [schema.description || ""];
  if (schema["x-ovid2-env"]) parts.push("Environment variable: " + schema["x-ovid2-env"] + ".");
  if ((schema["x-ovid2-restart"] || []).length) parts.push("Restart: " + schema["x-ovid2-restart"].join(", ") + ".");
  if (schema["x-ovid2-status"] === "inert") parts.push("Stored, but no service reads this setting yet.");
  return parts.filter(Boolean).join(" ");
}

function label(key, schema, forId) {
  const node = el("label", { for: forId, text: title(key) + " " });
  const text = describe(schema);
  if (text) node.append(tip(text));
  if (schema["x-ovid2-status"] === "inert") node.append(el("span", { class: "badge", text: "not in use yet" }));
  return node;
}

let counter = 0;

export function mountSchemaForm(container, rootSchema, initial, options = {}) {
  let doc = structuredClone(initial || {});
  const choicesFor = options.choicesFor || (() => null);
  const changed = () => options.onChange && options.onChange(pruned(doc));

  function select(values, current, onPick, { optional = true } = {}) {
    const node = el("select", {});
    if (optional) node.append(el("option", { value: "", text: "—" }));
    const listed = values.map(String);
    for (const value of listed) node.append(el("option", { value, text: value }));
    if (current != null && current !== "" && !listed.includes(String(current))) {
      node.append(el("option", { value: String(current), text: current + " (not in the list)" }));
    }
    node.value = current == null ? "" : String(current);
    node.addEventListener("change", () => onPick(node.value === "" ? undefined : node.value));
    return node;
  }

  function scalar(schema, path, current, onSet) {
    const type = typeOf(schema);
    const listed = choicesFor(path);
    if ("const" in schema) return el("code", { text: String(schema.const) });
    if (schema.enum || listed) {
      const values = (schema.enum || listed).filter((value) => value !== null);
      const cast = type === "integer" || type === "number" ? Number : (value) => value;
      return select(values, current, (value) => onSet(value === undefined ? undefined : cast(value)));
    }
    if (type === "boolean") {
      return select(["true", "false"], current == null ? "" : String(current),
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
      const box = el("div", { class: "form-row" });
      const all = [...new Set([...listed.map(String), ...chosen])];
      for (const value of all) {
        const check = el("input", { type: "checkbox", checked: chosen.has(value) });
        check.addEventListener("change", () => {
          if (check.checked) chosen.add(value); else chosen.delete(value);
          onSet(all.filter((item) => chosen.has(item)));
        });
        box.append(el("label", {}, check, document.createTextNode(" " + value)));
      }
      if (!all.length) box.append(el("span", { text: "Nothing to choose from." }));
      return box;
    }
    const area = el("textarea", { rows: "3", spellcheck: "false", "aria-label": title(path.split(".").pop()) });
    area.value = (current || []).join("\n");
    area.addEventListener("input", () => {
      const lines = area.value.split("\n").map((line) => line.trim()).filter(Boolean);
      onSet(lines.length ? lines : undefined);
    });
    return area;
  }

  function freeform(path, current, onSet) {
    const area = el("textarea", { rows: "4", spellcheck: "false", "aria-label": title(path.split(".").pop()) });
    const status = el("span", { class: "badge", hidden: true, text: "not valid JSON" });
    area.value = current && Object.keys(current).length ? JSON.stringify(current, null, 2) : "";
    area.addEventListener("input", () => {
      if (area.value.trim() === "") { status.hidden = true; onSet({}); return; }
      try {
        const parsed = JSON.parse(area.value);
        status.hidden = typeof parsed === "object" && parsed !== null && !Array.isArray(parsed);
        if (status.hidden) onSet(parsed);
      } catch (_error) {
        status.hidden = false;
      }
    });
    return el("div", {}, area, status);
  }

  function setKey(holder, key, value) {
    if (value === undefined) delete holder[key];
    else holder[key] = value;
    changed();
  }

  function field(key, rawSchema, path, holder) {
    const schema = resolve(rawSchema, rootSchema);
    const type = typeOf(schema);
    const id = "sf-" + (counter += 1);
    if (type === "object" && (schema.properties || typeof schema.additionalProperties === "object")) {
      // Sections always exist in the working copy; empty ones are pruned on output.
      if (holder[key] == null || typeof holder[key] !== "object" || Array.isArray(holder[key])) holder[key] = {};
      const section = el("details", { open: !path.includes(".") });
      const summary = el("summary", { text: title(key) + " " });
      if (describe(schema)) summary.append(tip(describe(schema)));
      section.append(summary, objectBody(schema, path, holder[key]));
      return section;
    }
    const row = el("div", { class: "form-row" }, label(key, schema, id));
    let control;
    if (type === "object") control = freeform(path, holder[key], (value) => setKey(holder, key, value));
    else if (type === "array") control = list(schema, path, holder[key], (value) => setKey(holder, key, value));
    else control = scalar(schema, path, holder[key], (value) => setKey(holder, key, value));
    const target = control.matches("input,select,textarea") ? control : control.querySelector("input,select,textarea");
    if (target) target.id = id;
    row.append(control);
    return row;
  }

  function objectBody(schema, path, value) {
    const body = el("div", { class: "edit-form" });
    const known = schema.properties || {};
    for (const [key, child] of Object.entries(known)) {
      body.append(field(key, child, path ? path + "." + key : key, value));
    }
    if (typeof schema.additionalProperties === "object") {
      const entries = el("div", {});
      const draw = () => {
        entries.replaceChildren();
        for (const name of Object.keys(value).filter((key) => !(key in known))) {
          const remove = el("button", { type: "button", text: "Remove " + name, "data-assistant-control": "off" });
          remove.addEventListener("click", () => { delete value[name]; changed(); draw(); });
          entries.append(field(name, schema.additionalProperties, path + "." + name, value), remove);
        }
      };
      draw();
      const what = title(path.split(".").pop() || "profile");
      const nameInput = el("input", { type: "text", autocomplete: "off", "aria-label": "New entry name in " + what });
      const add = el("button", { type: "button", text: "Add to " + what, "data-assistant-control": "off" });
      add.addEventListener("click", () => {
        const name = nameInput.value.trim();
        if (!name || name in value) return;
        value[name] = {};
        nameInput.value = "";
        changed();
        draw();
      });
      body.append(entries, el("div", { class: "form-row" }, nameInput, add));
    }
    return body;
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
    container.replaceChildren(objectBody(resolve(rootSchema, rootSchema), "", doc));
  }

  render();
  return {
    getValue: () => pruned(doc),
    setValue: (next) => { doc = structuredClone(next || {}); render(); },
  };
}
