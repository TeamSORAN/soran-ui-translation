// Executed in the current main frame. Keep raw DOM and model-facing UI HTML separate.
(source) => {
  const norm = s => (s || "").replace(/\s+/g, " ").trim();
  const cleanClock = s => s.replace(/\b\d{1,2}:\d{2}(?::\d{2})?(?:\s?[AP]M)?\b/gi, "{time}");
  const attrs = ["role","type","name","placeholder","title","aria-label","aria-selected",
    "aria-expanded","aria-pressed","aria-checked","aria-current","open","disabled"];
  const customChoice = '[tabindex="0"][class~="cursor-pointer"]';
  const interact = 'button,a[href],input:not([type=hidden]),select,textarea,[contenteditable=true],summary,[role=button],[role=link],[role=menuitem],[role=tab],[role=checkbox],[role=option],[role=switch],'+customChoice;
  const landmark = 'section,form,nav,header,aside,dialog,[role=dialog],[role=tabpanel],main,article,fieldset';
  const heading = 'h1,h2,h3,h4,h5,h6,legend,[role=heading]';
  const skip = 'script,style,noscript,template,link,meta,svg,canvas,iframe';
  const root = document.body;
  const all = [...root.querySelectorAll('*')].filter(e => !e.closest(skip));
  const visible = e => e.checkVisibility({visibilityProperty:true, opacityProperty:true}) &&
    (e.getClientRects().length > 0 || getComputedStyle(e).display === "contents");
  const shown = all.filter(visible);
  const visibleSet = new Set([root, ...shown]);
  const text = e => norm(e.innerText || e.textContent);
  const scopeNames = new WeakMap();
  const scopeName = region => {
    if (!region) return "body";
    if (scopeNames.has(region)) return scopeNames.get(region);
    const title = region.querySelector(heading);
    // Some editors present editable section headings as prefilled inputs.
    const firstInput = region.querySelector("input");
    const name = norm(region.getAttribute("aria-label") || (title && text(title)) ||
      (firstInput && firstInput.getAttribute("value")) || region.localName).slice(0,90);
    scopeNames.set(region,name); return name;
  };
  const label = e => norm(e.getAttribute("aria-label") || e.labels?.[0]?.innerText ||
    e.getAttribute("placeholder") || (e.matches('input[type=button],input[type=submit]') && e.value) ||
    (e.matches("input,textarea") ? e.name : text(e)) || e.title);
  const ownText = e => norm([...e.childNodes].filter(n=>n.nodeType===3).map(n=>n.textContent).join(" "));
  const candidates = new Set();
  for (const e of shown) {
    if (ownText(e) === source || (text(e) === source && ![...e.children].some(c=>text(c)===source)) ||
      (e.matches(interact) && label(e) === source)) {
      const control = e.closest(interact) || e.closest("label")?.control;
      // A time or status inside a larger event link can be a reading target.
      const readOnly = e.matches(heading + ",time,[role=status],[role=timer]") ||
        (e !== control && !!e.closest('[style*="--fc-event-color"]'));
      candidates.add(!readOnly && control && visible(control) && (control === e || label(control) === source ||
        control.localName === "button" || control.matches(customChoice+",input[type=checkbox],input[type=radio]")) ? control : e);
    }
  }
  const ids = new Map(), counters = new Map(), controls = [], matches = [];
  const signature = [], facts = [];
  function path(e) {
    const parts = [];
    while (e !== root) {
      const siblings = [...e.parentElement.children].filter(x=>x.localName===e.localName);
      parts.unshift(e.localName + ":nth-of-type(" + (siblings.indexOf(e)+1) + ")");
      e = e.parentElement;
    }
    return ["body",...parts].join(" > ");
  }
  for (const e of shown) {
    const scope = scopeName(e.closest(landmark));
    const tag = e.localName, role = e.getAttribute("role") || tag;
    const active = e.matches(interact);
    const name = active || candidates.has(e) || e.matches(heading+",[role=status],[role=alert]") ? label(e) : "";
    const state = attrs.filter(a=>a.startsWith("aria-") && a!=="aria-label" || a==="open" || a==="disabled")
      .filter(a=>e.hasAttribute(a)).map(a=>[a,e.getAttribute(a)]);
    if (e.matches("input[type=checkbox],input[type=radio]")) state.push(["checked", e.checked]);
    if (tag === "select") state.push(["selected", e.selectedIndex]);
    if (e.matches(customChoice) && e.style.backgroundColor) state.push(["inline-background",e.style.backgroundColor]);
    if (active || e.matches(heading+","+landmark+",[role=alert],[role=status],[role=tablist]")) {
      const descriptor = [cleanClock(scope),role,cleanClock(name.slice(0,120)),state];
      if (!active && !e.matches(heading+",[role=status],[role=alert]")) descriptor[2]=cleanClock(scopeName(e));
      signature.push(descriptor);
      if (state.length) facts.push(scope + " | " + role + " state | " + JSON.stringify(state));
      if (e.matches("dialog,[role=dialog],[role=tabpanel]")) facts.push(scope + " | panel | " + role);
    }
    if (ownText(e)) facts.push(scope + " | " + tag + " | " + ownText(e));
    if (!active && !candidates.has(e)) continue;
    const base = JSON.stringify([cleanClock(scope),role,cleanClock(name.slice(0,120))]);
    const order = (counters.get(base) || 0) + 1;
    counters.set(base, order);
    const id = base + "#" + order;
    ids.set(e,id);
    const item = {element_id:id, selector:path(e), role, name, scope, active, disabled:e.matches(":disabled,[aria-disabled=true]"),
      editable:e.matches('textarea,[contenteditable=true],input:not([type]),input[type=text],input[type=search],input[type=email],input[type=url],input[type=tel]')};
    if (e.title) item.title = e.title;
    if (candidates.has(e)) {
      const row = e.closest('[role=row][aria-label]');
      if (row) item.row_label=row.getAttribute('aria-label');
    }
    if (e.matches(customChoice)) {
      item.option_group = path(e.parentElement);
      item.inline_background = e.style.backgroundColor;
    }
    if (active) {
      controls.push(item);
      facts.push(scope + " | " + role + " | " + name);
      if (item.editable && e.value) facts.push(scope + " | " + role + " value | " + e.value);
    }
    if (candidates.has(e)) matches.push(item);
  }
  const containingVisible = new Set();
  for (const e of shown) {
    for (let p=e.parentElement; p && !containingVisible.has(p); p=p.parentElement) containingVisible.add(p);
  }
  function project(node) {
    if (node.nodeType === 3) return document.createTextNode(node.textContent);
    if (!visibleSet.has(node)) {
      if (!containingVisible.has(node)) return null;
      const fragment=document.createDocumentFragment();
      for (const c of node.children) { const part=project(c); if (part) fragment.append(part); }
      return fragment;
    }
    const el = document.createElement(node.localName);
    for (const a of attrs) if (node.hasAttribute(a)) el.setAttribute(a,node.getAttribute(a));
    if (ids.has(node)) el.setAttribute("data-element",ids.get(node));
    if (node.matches(customChoice) && node.style.backgroundColor) el.setAttribute("data-inline-background",node.style.backgroundColor);
    if (node.matches('input:not([type=password]),textarea') && node.value) el.setAttribute("value",node.value);
    if (node.matches("input:checked,option:checked")) el.setAttribute("data-selected","true");
    if (node.matches("a[href]")) el.setAttribute("href",node.getAttribute("href"));
    for (const child of node.childNodes) {
      const projected = project(child);
      if (projected) el.append(projected);
    }
    if (["div","span"].includes(node.localName) && !el.attributes.length) {
      const fragment=document.createDocumentFragment(); fragment.append(...el.childNodes); return fragment;
    }
    return el;
  }
  let selected = candidates.size === 1 ? [...candidates][0] : null;
  let reason = "unique visible exact match";
  const fragment = document.getElementById(location.hash.slice(1));
  if (fragment?.matches(landmark)) {
    for (const e of candidates) {
      if (!fragment.contains(e)) candidates.delete(e);
    }
    selected = candidates.size === 1 ? [...candidates][0] : null;
    if (selected) reason = "only exact occurrence inside the CSV URL fragment";
  }
  for (const e of candidates) {
    if (e.matches(interact) && e.closest('[style*="--fc-event-color"]') &&
        [...candidates].some(child=>child!==e && e.contains(child))) candidates.delete(e);
  }
  if (!selected && candidates.size===1) {
    selected=[...candidates][0]; reason="single matching text slot inside its visible container";
  }
  if (candidates.size > 1) {
    const anchored = fragment ? [...candidates].filter(e=>fragment.contains(e)) : [];
    const pool = anchored.length ? anchored : [...candidates];
    const exact = pool.filter(e => label(e) === source);
    const slug = s => s.trim().toLowerCase().replace(/[\s_]+/g,"-");
    const route = location.pathname.split("/").filter(Boolean).pop() || "";
    const headings = exact.filter(e=>e.matches(heading));
    const columnHeaders = pool.filter(e=>e.closest('[role=columnheader]'));
    if (anchored.length === 1) {
      selected = anchored[0]; reason = "only exact occurrence inside the CSV URL fragment";
    } else if (anchored.length > 1 && anchored.every(e=>e.localName===anchored[0].localName &&
        e.className===anchored[0].className && !e.matches(interact)) &&
        (anchored.every(e=>e.closest("th,[role=columnheader]")) ||
         (/^\d{1,2}(:\d{2})?[ap]m?$/i.test(source) &&
          anchored.every(e=>e.nextElementSibling && e.closest('[style*="--fc-event-color"]'))))) {
      selected=anchored[0]; reason="first equivalent repeated header/time slot in the CSV fragment; all matching positions recorded";
    } else if (anchored.length > 1 && anchored.every(e=>!e.matches(interact) &&
        e.className===anchored[0].className && e.closest('[role=listitem]') &&
        e.closest('[style*="--fc-event-color"]') && e.closest('[role=row][aria-label]'))) {
      selected=anchored[0]; reason="first occurrence of the same event title in the same calendar view and event-title slot; row labels identify each alternative";
    } else if (columnHeaders.length===1 && pool.every(e=>e===columnHeaders[0] ||
        e.closest('[role=treeitem]')?.getAttribute('aria-label')===source+' Column Group')) {
      selected=columnHeaders[0]; reason="grid column header; the other occurrence in the column chooser explicitly names the same column group";
    } else if (exact.length === 1) {
      selected = exact[0]; reason = "only candidate whose full displayed name equals the source";
    } else if (headings.length === 1 && slug(route) === slug(source)) {
      selected = headings[0]; reason = "unique heading whose text matches both source and current route";
    }
  }
  const region = fragment && visibleSet.has(fragment) && fragment.matches(landmark) ? fragment : root;
  return {url:location.href, title:document.title, raw:document.documentElement.outerHTML,
    html:project(region).outerHTML, signature, facts,
    controls:region===root ? controls : controls.filter(item=>region.contains(document.querySelector(item.selector))),
    candidates:matches, matches:selected ? matches.filter(item=>item.element_id===ids.get(selected)) :
      matches.filter(item=>[...candidates].some(e=>ids.get(e)===item.element_id)), reason};
}
