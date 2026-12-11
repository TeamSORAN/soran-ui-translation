// Loopback experiments: only exact UI literals, semantic tags and boolean states
// cross the model boundary. The full DOM is archived exclusively on this host.
(source) => {
  const ui = new Set([source, "opened", "by", "Issues", "Milestones", "Labels",
    "Open", "Closed", "New Issue", "Projects", "Pull Requests", "Code", "Slim",
    "Raw", "Download", "Copy", "View", "Edit", "Normal", "History"]);
  const skip = "script,style,pre,code,textarea,input,.markup,.comment-body,.user-content,.code-view,.snippet-content,[contenteditable=true]";
  const safeRoles = new Set(["button","link","heading","navigation","tab","menuitem","status"]);
  const nodes = [...document.body.querySelectorAll("*")].filter(e => !e.closest(skip)
    && e.checkVisibility({visibilityProperty:true,opacityProperty:true}) && e.getClientRects().length);
  const path = e => {
    const parts = [];
    for (; e && e !== document.body; e=e.parentElement) {
      const peers = [...e.parentElement.children].filter(c=>c.localName===e.localName);
      parts.unshift(e.localName+":nth-of-type("+(peers.indexOf(e)+1)+")");
    }
    return ["body",...parts].join(" > ");
  };
  const escape = s => s.replaceAll("&","&amp;").replaceAll('"',"&quot;").replaceAll("<","&lt;");
  const entries = [], controls = [], matches = [], facts = [], signature = [];
  const seen = new Map();
  const scope = "local UI";
  for (const e of nodes) {
    const texts = [...e.childNodes].filter(n=>n.nodeType===3).map(n=>n.textContent.trim());
    let labels = texts.filter(t=>ui.has(t));
    if (!labels.length && e.matches("button,a,[role=button]") && ui.has(e.getAttribute("aria-label")))
      labels = [e.getAttribute("aria-label")];
    for (const name of new Set(labels)) {
      const control = e.closest("button,a[href],[role=button],[role=link]");
      const active = !!control && control.textContent.trim()===name;
      const el = active ? control : e;
      const role = safeRoles.has(el.getAttribute("role")) ? el.getAttribute("role") : el.localName;
      if (!/^(?:a|span|p|div|button|h[1-6]|li|small|label|td|th|em|strong|time|option|link|heading|status|menuitem|tab|navigation)$/.test(role)) continue;
      const base=role+" / "+name, index=(seen.get(base)||0)+1;
      seen.set(base,index);
      const element_id=base+" #"+index;
      const item={name, role, active, scope, element_id, selector:path(el),
                  disabled:el.matches(":disabled,[aria-disabled=true]"), editable:false};
      if (active) controls.push(item);
      if (name===source) matches.push(item);
      const marker=name===source?' data-translation-target="true"':"";
      // Preserve adjacent temporal markup without dates or account identifiers.
      const time=(e.parentElement.querySelector("relative-time,time") ? "<time></time>" : "");
      entries.push('<'+role+' data-element="'+escape(element_id)+'"'+marker+'>'+escape(name)+'</'+role+'>'+time);
      facts.push(scope+" | "+role+" | "+name);
      signature.push([role,name,item.disabled]);
    }
  }
  const html="<main>"+entries.join("\n")+"</main>";
  return {url:location.href,title:"Local application",raw:document.documentElement.outerHTML,
          html, signature, facts, controls, matches};
}
