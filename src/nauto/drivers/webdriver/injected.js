// nauto's in-page engine for the WebDriver driver. It runs in an isolated sandbox realm
// ("nauto"), so page scripts can neither see nor tamper with it, and is installed once
// per frame. It resolves locator parts to elements, checks whether an element is ready
// for an action, and describes elements for error messages.
//
// Locator parts arrive as {kind, ...} objects (see webdriver/driver.py): css, xpath,
// text, role, label, placeholder, testid, attr, hastext, nth.
(() => {
  const SKIP = new Set(["SCRIPT", "STYLE", "NOSCRIPT", "TEMPLATE", "HEAD", "TITLE"]);
  const norm = (s) => (s || "").replace(/\s+/g, " ").trim();

  function textOf(el) {
    return norm(el.innerText !== undefined && el.isConnected ? el.innerText : el.textContent);
  }

  function matches(value, wanted, exact) {
    if (wanted && wanted.regex !== undefined) return new RegExp(wanted.regex, wanted.flags).test(value);
    if (exact) return value === norm(wanted);
    return value.toLowerCase().includes(norm(wanted).toLowerCase());
  }

  function isVisible(el) {
    if (!el.isConnected) return false;
    const style = getComputedStyle(el);
    if (style.visibility === "hidden" || style.visibility === "collapse") return false;
    if (style.display === "contents") return Array.from(el.children).some(isVisible);
    const rect = el.getBoundingClientRect();
    return rect.width > 0 && rect.height > 0;
  }

  function isHiddenForA11y(el) {
    for (let node = el; node; node = node.parentElement) {
      if (node.getAttribute("aria-hidden") === "true" || node.hidden) return true;
      const style = getComputedStyle(node);
      if (style.display === "none") return true;
    }
    return getComputedStyle(el).visibility === "hidden";
  }

  // ------------------------------------------------------------------ roles and names
  const INPUT_ROLES = {
    button: "button", submit: "button", reset: "button", image: "button",
    checkbox: "checkbox", radio: "radio", range: "slider", number: "spinbutton",
    search: "searchbox", email: "textbox", tel: "textbox", text: "textbox", url: "textbox",
    password: "textbox",
  };
  const TAG_ROLES = {
    BUTTON: "button", TEXTAREA: "textbox", UL: "list", OL: "list", LI: "listitem",
    TABLE: "table", TR: "row", TD: "cell", TH: "columnheader", NAV: "navigation",
    MAIN: "main", DIALOG: "dialog", OPTION: "option", PROGRESS: "progressbar",
    ARTICLE: "article", ASIDE: "complementary", H1: "heading", H2: "heading",
    H3: "heading", H4: "heading", H5: "heading", H6: "heading", HR: "separator",
    FIELDSET: "group", DETAILS: "group", SUMMARY: "button", METER: "meter",
    OUTPUT: "status", P: "paragraph", IFRAME: "iframe",
  };

  function roleOf(el) {
    const explicit = (el.getAttribute("role") || "").trim().split(/\s+/)[0];
    if (explicit) return explicit;
    const tag = el.tagName;
    if (tag === "A" || tag === "AREA") return el.hasAttribute("href") ? "link" : null;
    if (tag === "INPUT") return INPUT_ROLES[(el.getAttribute("type") || "text").toLowerCase()] || null;
    if (tag === "SELECT") return el.multiple || el.size > 1 ? "listbox" : "combobox";
    if (tag === "IMG") return el.getAttribute("alt") === "" ? "presentation" : "img";
    if (tag === "HEADER") return el.closest("article,aside,main,nav,section") ? null : "banner";
    if (tag === "FOOTER") return el.closest("article,aside,main,nav,section") ? null : "contentinfo";
    if (tag === "SECTION") return nameOf(el) ? "region" : null;
    if (tag === "FORM") return nameOf(el) ? "form" : null;
    return TAG_ROLES[tag] || null;
  }

  function labelsOf(el) {
    const found = [];
    if (el.labels) found.push(...el.labels);
    return found;
  }

  function nameOf(el) {
    const by = el.getAttribute("aria-labelledby");
    if (by) {
      const parts = by.split(/\s+/).map((id) => el.ownerDocument.getElementById(id)).filter(Boolean);
      if (parts.length) return norm(parts.map(textOf).join(" "));
    }
    const aria = el.getAttribute("aria-label");
    if (aria && aria.trim()) return norm(aria);
    const labels = labelsOf(el);
    if (labels.length) return norm(labels.map(textOf).join(" "));
    const tag = el.tagName;
    if (tag === "INPUT") {
      const type = (el.getAttribute("type") || "text").toLowerCase();
      if (["button", "submit", "reset"].includes(type)) return norm(el.value || (type === "submit" ? "Submit" : type === "reset" ? "Reset" : ""));
      if (type === "image") return norm(el.getAttribute("alt") || "");
      return norm(el.getAttribute("title") || el.getAttribute("placeholder") || "");
    }
    if (tag === "IMG" || tag === "AREA") return norm(el.getAttribute("alt") || el.getAttribute("title") || "");
    if (["SELECT", "TEXTAREA"].includes(tag)) return norm(el.getAttribute("title") || el.getAttribute("placeholder") || "");
    const text = textOf(el);
    return text || norm(el.getAttribute("title") || "");
  }

  // ------------------------------------------------------------------ query
  function descendants(root) {
    const doc = root.ownerDocument || root;
    const scope = root.nodeType === 9 ? root.documentElement : root;
    if (!scope) return [];
    const all = [scope, ...scope.querySelectorAll("*")];
    return root.nodeType === 9 ? all : all.slice(1);
  }

  function innermost(found) {
    const set = new Set(found);
    return found.filter((el) => !Array.from(el.querySelectorAll("*")).some((child) => set.has(child)));
  }

  function select(root, part) {
    switch (part.kind) {
      case "css":
        return Array.from((root.nodeType === 9 ? root : root).querySelectorAll(part.value));
      case "xpath": {
        const doc = root.ownerDocument || root;
        const result = doc.evaluate(part.value, root, null, XPathResult.ORDERED_NODE_SNAPSHOT_TYPE, null);
        const out = [];
        for (let i = 0; i < result.snapshotLength; i++) {
          const node = result.snapshotItem(i);
          if (node.nodeType === 1) out.push(node);
        }
        return out;
      }
      case "text":
        return innermost(descendants(root).filter((el) => !SKIP.has(el.tagName) && matches(textOf(el), part.value, part.exact)));
      case "role":
        return descendants(root).filter((el) => {
          if (roleOf(el) !== part.role || isHiddenForA11y(el)) return false;
          return part.name === null || part.name === undefined || matches(nameOf(el), part.name, part.exact);
        });
      case "label":
        return descendants(root).filter((el) => {
          const aria = el.getAttribute("aria-label");
          if (aria && matches(norm(aria), part.value, part.exact)) return true;
          const by = el.getAttribute("aria-labelledby");
          if (by && matches(nameOf(el), part.value, part.exact)) return true;
          return labelsOf(el).some((label) => matches(textOf(label), part.value, part.exact));
        });
      case "placeholder":
        return descendants(root).filter((el) => el.hasAttribute("placeholder") && matches(norm(el.getAttribute("placeholder")), part.value, part.exact));
      case "attr":
        return descendants(root).filter((el) => el.getAttribute(part.name) === part.value);
      default:
        throw new Error(`unknown locator part ${part.kind}`);
    }
  }

  function order(elements) {
    const unique = Array.from(new Set(elements));
    return unique.sort((a, b) => (a === b ? 0 : a.compareDocumentPosition(b) & Node.DOCUMENT_POSITION_FOLLOWING ? -1 : 1));
  }

  function query(parts, roots) {
    let current = roots && roots.length ? roots : [document];
    for (const part of parts) {
      if (part.kind === "nth") {
        const index = part.index < 0 ? current.length + part.index : part.index;
        current = index >= 0 && index < current.length ? [current[index]] : [];
      } else if (part.kind === "hastext") {
        current = current.filter((el) => textOf(el).toLowerCase().includes(norm(part.value).toLowerCase()));
      } else {
        current = order(current.flatMap((root) => select(root, part)));
      }
    }
    return current.filter((el) => el && el.nodeType === 1);
  }

  // ------------------------------------------------------------------ actionability
  function describe(el) {
    if (!el || el.nodeType !== 1) return String(el);
    const tag = el.tagName.toLowerCase();
    let attrs = "";
    for (const name of ["id", "class", "name", "type", "role", "data-testid", "href"]) {
      const value = el.getAttribute(name);
      if (value) attrs += ` ${name}="${value.slice(0, 40)}"`;
    }
    const text = textOf(el).slice(0, 40);
    return `<${tag}${attrs}>${text}${text ? `</${tag}>` : ""}`;
  }

  function isEnabled(el) {
    if (el.disabled) return false;
    if (el.closest("fieldset[disabled]") && !el.closest("legend")) return false;
    return el.getAttribute("aria-disabled") !== "true";
  }

  function isEditable(el) {
    if (el.isContentEditable) return true;
    if (!["INPUT", "TEXTAREA", "SELECT"].includes(el.tagName)) return false;
    return !el.readOnly && isEnabled(el);
  }

  const frame = () => new Promise((resolve) => requestAnimationFrame(() => resolve()));

  async function actionable(el, checks) {
    if (!el.isConnected) return { ok: false, reason: "element is not attached" };
    if (checks.visible && !isVisible(el)) return { ok: false, reason: "element is not visible" };
    if (checks.enabled && !isEnabled(el)) return { ok: false, reason: "element is not enabled" };
    if (checks.editable && !isEditable(el)) return { ok: false, reason: "element is not editable" };
    if (!checks.pointer) return { ok: true };
    el.scrollIntoView({ block: "center", inline: "center", behavior: "instant" });
    await frame();
    const first = el.getBoundingClientRect();
    await frame();
    const rect = el.getBoundingClientRect();
    if (first.x !== rect.x || first.y !== rect.y || first.width !== rect.width || first.height !== rect.height) {
      return { ok: false, reason: "element is not stable" };
    }
    const x = rect.x + (checks.dx ?? rect.width / 2);
    const y = rect.y + (checks.dy ?? rect.height / 2);
    if (x < 0 || y < 0 || x > innerWidth || y > innerHeight) {
      return { ok: false, reason: "element is outside of the viewport" };
    }
    let hit = el.ownerDocument.elementFromPoint(x, y);
    while (hit && hit.shadowRoot) {
      const inner = hit.shadowRoot.elementFromPoint(x, y);
      if (!inner || inner === hit) break;
      hit = inner;
    }
    if (hit && hit !== el && !el.contains(hit) && !(el.tagName === "LABEL" || hit.closest("label") === el)) {
      const labelled = hit.tagName === "LABEL" && hit.control === el;
      if (!labelled && !(el.labels && Array.from(el.labels).some((label) => label.contains(hit)))) {
        return { ok: false, reason: `${describe(hit)} intercepts pointer events` };
      }
    }
    return { ok: true, left: rect.x, top: rect.y, width: rect.width, height: rect.height };
  }

  // ------------------------------------------------------------------ helpers for actions
  function setValue(el, value) {
    el.focus();
    if (el.isContentEditable) {
      el.textContent = value;
    } else {
      const proto = el.tagName === "TEXTAREA" ? HTMLTextAreaElement.prototype : HTMLInputElement.prototype;
      const setter = Object.getOwnPropertyDescriptor(proto, "value").set;
      setter.call(el, value);
    }
    el.dispatchEvent(new InputEvent("input", { bubbles: true, composed: true, inputType: "insertText", data: value }));
    el.dispatchEvent(new Event("change", { bubbles: true }));
  }

  function selectOptions(el, values, labels, indexes) {
    if (el.tagName !== "SELECT") throw new Error("element is not a <select> element");
    const options = Array.from(el.options);
    const wanted = (option, index) =>
      (values && (values.includes(option.value) || values.includes(norm(option.label || option.textContent)))) ||
      (labels && labels.includes(norm(option.label || option.textContent))) ||
      (indexes && indexes.includes(index));
    const chosen = options.filter(wanted);
    if (!chosen.length) throw new Error("no option matches");
    if (!el.multiple && chosen.length > 1) chosen.length = 1;
    options.forEach((option) => { option.selected = chosen.includes(option); });
    el.dispatchEvent(new Event("input", { bubbles: true, composed: true }));
    el.dispatchEvent(new Event("change", { bubbles: true }));
    return chosen.map((option) => option.value);
  }

  const EVENT_CLASSES = [
    [/^(pointer)/, "PointerEvent"], [/^(click|auxclick|dblclick|contextmenu|mouse)/, "MouseEvent"],
    [/^key/, "KeyboardEvent"], [/^(focus|blur)/, "FocusEvent"], [/^wheel/, "WheelEvent"],
    [/^drag|^drop/, "DragEvent"], [/^touch/, "TouchEvent"], [/^textInput|^input/, "InputEvent"],
  ];

  function dispatch(el, type, init, custom) {
    const options = { bubbles: true, cancelable: true, composed: true, ...init };
    if (custom) return el.dispatchEvent(new CustomEvent(type, options));
    const entry = EVENT_CLASSES.find(([pattern]) => pattern.test(type));
    const Ctor = (entry && globalThis[entry[1]]) || Event;
    return el.dispatchEvent(new Ctor(type, options));
  }

  // HTML5 drag and drop: WebDriver pointer actions do not start native drags in every
  // browser, so draggable elements get the DOM events a real drag fires.
  function html5Drag(source, target) {
    const data = new DataTransfer();
    const at = (el) => {
      const r = el.getBoundingClientRect();
      return { clientX: r.x + r.width / 2, clientY: r.y + r.height / 2, dataTransfer: data };
    };
    const fire = (el, type) => el.dispatchEvent(new DragEvent(type, { bubbles: true, cancelable: true, composed: true, ...at(el) }));
    fire(source, "dragstart");
    fire(target, "dragenter");
    const accepted = !fire(target, "dragover");
    if (accepted) fire(target, "drop");
    fire(source, "dragend");
    return accepted;
  }

  globalThis.__nauto = {
    query, describe, actionable, isVisible, isEnabled, isEditable, setValue, selectOptions,
    dispatch, textOf, norm, nameOf, roleOf, html5Drag,
  };
})();
