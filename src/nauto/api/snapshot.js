// nauto's page snapshot: an accessibility-style outline of what a person can see and use,
// one line per element, each with a stable ref ([ref=e12]) that page.ref("e12") finds
// again. Refs are kept in a data-nauto-ref attribute, so an element keeps its ref across
// snapshots. Runs in the page; works with every browser driver.
//
// arg.op: "snapshot" -> the outline text; "suggest" -> a durable locator for arg.ref
// (used when recorded actions are exported as scripts).
(arg) => {
  const REF = "data-nauto-ref";
  const COUNTER = Symbol.for("nauto.refs");
  const norm = (s) => (s || "").replace(/\s+/g, " ").trim();
  const clip = (s, n) => (s.length > n ? s.slice(0, n - 1) + "…" : s);
  const quote = (s) => JSON.stringify(s);

  const INPUT_ROLES = {
    button: "button", submit: "button", reset: "button", image: "button",
    checkbox: "checkbox", radio: "radio", range: "slider", number: "spinbutton",
    search: "searchbox", email: "textbox", tel: "textbox", text: "textbox", url: "textbox",
    password: "textbox", date: "textbox", "datetime-local": "textbox", time: "textbox",
    month: "textbox", week: "textbox", file: "button", color: "button",
  };
  const TAG_ROLES = {
    BUTTON: "button", TEXTAREA: "textbox", UL: "list", OL: "list", LI: "listitem",
    TABLE: "table", TR: "row", TD: "cell", TH: "columnheader", NAV: "navigation",
    MAIN: "main", DIALOG: "dialog", OPTION: "option", PROGRESS: "progressbar",
    ARTICLE: "article", ASIDE: "complementary", H1: "heading", H2: "heading",
    H3: "heading", H4: "heading", H5: "heading", H6: "heading", SUMMARY: "button",
    IFRAME: "iframe", FIELDSET: "group",
  };
  const LEAVES = new Set([
    "button", "link", "textbox", "searchbox", "checkbox", "radio", "combobox", "listbox",
    "slider", "spinbutton", "heading", "img", "option", "progressbar", "iframe", "switch", "tab",
    "menuitem",
  ]);
  const CONTAINERS = new Set([
    "list", "listitem", "table", "row", "cell", "columnheader", "navigation", "main", "form",
    "dialog", "region", "banner", "contentinfo", "complementary", "article", "group", "menu",
    "tablist", "tabpanel", "alert", "status",
  ]);
  const SKIP = new Set(["SCRIPT", "STYLE", "NOSCRIPT", "TEMPLATE", "HEAD", "META", "LINK"]);

  const textOf = (el) => norm(el.innerText ?? el.textContent);

  function roleOf(el) {
    const explicit = (el.getAttribute("role") || "").trim().split(/\s+/)[0];
    if (explicit) return explicit;
    const tag = el.tagName;
    if (tag === "A") return el.hasAttribute("href") ? "link" : null;
    if (tag === "INPUT") {
      const type = (el.getAttribute("type") || "text").toLowerCase();
      return type === "hidden" ? null : INPUT_ROLES[type] || "textbox";
    }
    if (tag === "SELECT") return el.multiple || el.size > 1 ? "listbox" : "combobox";
    if (tag === "IMG") return el.getAttribute("alt") === "" ? null : "img";
    if (tag === "FORM") return "form";
    if (tag === "SECTION") return el.hasAttribute("aria-label") || el.hasAttribute("aria-labelledby") ? "region" : null;
    if (tag === "HEADER") return el.closest("article,aside,main,nav,section") ? null : "banner";
    if (tag === "FOOTER") return el.closest("article,aside,main,nav,section") ? null : "contentinfo";
    if (el.isContentEditable && el.contentEditable === "true") return "textbox";
    return TAG_ROLES[tag] || null;
  }

  function nameOf(el) {
    const by = el.getAttribute("aria-labelledby");
    if (by) {
      const text = by.split(/\s+/).map((id) => document.getElementById(id)).filter(Boolean).map(textOf).join(" ");
      if (norm(text)) return norm(text);
    }
    const aria = el.getAttribute("aria-label");
    if (aria && aria.trim()) return norm(aria);
    if (el.labels && el.labels.length) return norm(Array.from(el.labels).map(textOf).join(" "));
    const tag = el.tagName;
    if (tag === "INPUT") {
      const type = (el.getAttribute("type") || "text").toLowerCase();
      if (["button", "submit", "reset"].includes(type)) return norm(el.value);
      return norm(el.getAttribute("title") || el.getAttribute("placeholder") || "");
    }
    if (tag === "IMG") return norm(el.getAttribute("alt") || el.getAttribute("title") || "");
    if (tag === "SELECT" || tag === "TEXTAREA") return norm(el.getAttribute("title") || el.getAttribute("placeholder") || "");
    if (tag === "IFRAME") return norm(el.getAttribute("title") || el.getAttribute("name") || "");
    if (["FORM", "TABLE", "UL", "OL", "NAV", "MAIN", "SECTION", "ARTICLE", "ASIDE", "DIALOG", "FIELDSET", "LI", "TR"].includes(tag)) {
      return norm(el.getAttribute("title") || "");
    }
    return clip(textOf(el), 100);
  }

  function hidden(el) {
    if (el.hidden || el.getAttribute("aria-hidden") === "true") return true;
    const style = getComputedStyle(el);
    if (style.display === "none" || style.visibility === "hidden" || style.visibility === "collapse") return true;
    return false;
  }

  function refFor(el) {
    let ref = el.getAttribute(REF);
    if (!ref) {
      window[COUNTER] = (window[COUNTER] || 0) + 1;
      ref = `e${window[COUNTER]}`;
      el.setAttribute(REF, ref);
    }
    return ref;
  }

  function describe(el, role) {
    let line = role;
    const name = nameOf(el);
    if (name) line += ` ${quote(clip(name, 100))}`;
    const states = [];
    if (role === "heading") states.push(`level=${el.tagName.match(/^H(\d)$/)?.[1] || el.getAttribute("aria-level") || 2}`);
    if (el.checked === true || el.getAttribute("aria-checked") === "true") states.push("checked");
    if (el.disabled || el.getAttribute("aria-disabled") === "true") states.push("disabled");
    if (el.getAttribute("aria-expanded")) states.push(`expanded=${el.getAttribute("aria-expanded")}`);
    if (el.required) states.push("required");
    for (const state of states) line += ` [${state}]`;
    line += ` [ref=${refFor(el)}]`;
    if (role === "link" && el.getAttribute("href")) line += ` -> ${clip(el.getAttribute("href"), 120)}`;
    if (["textbox", "searchbox", "spinbutton", "slider"].includes(role) && "value" in el) {
      const value = el.type === "password" ? (el.value ? "••••" : "") : el.value;
      if (value) line += `: ${quote(clip(String(value), 100))}`;
    } else if (role === "combobox" && el.tagName === "SELECT" && el.selectedOptions.length) {
      line += `: ${quote(clip(norm(el.selectedOptions[0].textContent), 100))}`;
    }
    return line;
  }

  function snapshot(maxLines) {
    const lines = [];
    let truncated = false;
    const emit = (depth, text) => {
      if (lines.length >= maxLines) { truncated = true; return false; }
      lines.push(`${"  ".repeat(depth)}- ${text}`);
      return true;
    };
    function walk(node, depth) {
      for (const child of node.childNodes) {
        if (truncated) return;
        if (child.nodeType === Node.TEXT_NODE) {
          // Label text already names its control.
          if (node.nodeType === 1 && node.tagName === "LABEL" && node.control) continue;
          const text = norm(child.textContent);
          if (text) emit(depth, `text: ${quote(clip(text, 160))}`);
          continue;
        }
        if (child.nodeType !== Node.ELEMENT_NODE || SKIP.has(child.tagName) || hidden(child)) continue;
        const role = roleOf(child);
        if (role && LEAVES.has(role)) {
          emit(depth, describe(child, role));
        } else if (role && CONTAINERS.has(role)) {
          if (emit(depth, `${describe(child, role)}:`)) walk(child, depth + 1);
        } else {
          if (child.shadowRoot) walk(child.shadowRoot, depth);
          walk(child, depth);
        }
      }
    }
    walk(document.body || document.documentElement, 0);
    const header = [`page: ${quote(document.title)}`, `url: ${location.href}`];
    if (truncated) lines.push(`- … (stopped after ${maxLines} lines)`);
    return [...header, ...lines].join("\n");
  }

  function unique(selector) {
    try { return document.querySelectorAll(selector).length === 1; } catch { return false; }
  }

  function cssPath(el) {
    const parts = [];
    for (let node = el; node && node.nodeType === 1 && node !== document.documentElement; node = node.parentElement) {
      if (node.id && unique(`#${CSS.escape(node.id)}`)) { parts.unshift(`#${CSS.escape(node.id)}`); break; }
      const siblings = node.parentElement ? Array.from(node.parentElement.children).filter((s) => s.tagName === node.tagName) : [];
      const tag = node.tagName.toLowerCase();
      parts.unshift(siblings.length > 1 ? `${tag}:nth-of-type(${siblings.indexOf(node) + 1})` : tag);
    }
    return parts.join(" > ");
  }

  function suggest(ref) {
    const el = document.querySelector(`[${REF}="${ref}"]`);
    if (!el) return null;
    const role = roleOf(el);
    const name = nameOf(el);
    if (role && name) {
      const same = Array.from(document.querySelectorAll("*")).filter((other) => !hidden(other) && roleOf(other) === role && nameOf(other) === name);
      if (same.length === 1) return { kind: "role", role, name };
    }
    const testId = el.getAttribute("data-testid");
    if (testId && unique(`[data-testid="${CSS.escape(testId)}"]`)) return { kind: "testid", value: testId };
    if (el.id && unique(`#${CSS.escape(el.id)}`)) return { kind: "css", value: `#${CSS.escape(el.id)}` };
    if (el.labels && el.labels.length === 1) {
      const label = textOf(el.labels[0]);
      const others = Array.from(document.querySelectorAll("label")).filter((l) => textOf(l) === label);
      if (label && others.length === 1) return { kind: "label", value: label };
    }
    const placeholder = el.getAttribute("placeholder");
    if (placeholder && unique(`[placeholder="${CSS.escape(placeholder)}"]`)) return { kind: "placeholder", value: placeholder };
    return { kind: "css", value: cssPath(el) };
  }

  if (arg.op === "suggest") return suggest(arg.ref);
  return snapshot(arg.maxLines || 2000);
}
