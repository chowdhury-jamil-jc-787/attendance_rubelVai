/* Rice Mill screens: pick boxes, goods lines, totals, safe saving, loader. */
(function () {
  "use strict";
  const $ = (s, r = document) => r.querySelector(s), $$ = (s, r = document) => [...r.querySelectorAll(s)];
  const WORDS = JSON.parse($("#mlWords")?.textContent || "{}"), T = x => WORDS[x] || x;
  const num = v => { const n = parseFloat(String(v ?? "").replace(/,/g, "")); return isFinite(n) ? n : 0; };
  const r2 = n => Math.round((n + Number.EPSILON) * 100) / 100;
  const fmt = (n, d = 2) => Number(n || 0).toLocaleString("en-IN", { minimumFractionDigits: d, maximumFractionDigits: d });
  const kg = n => Number(n || 0).toLocaleString("en-IN", { maximumFractionDigits: 3 });
  const due = n => !n ? T("No due") : fmt(Math.abs(n)) + " " + T(n > 0 ? "due to us" : "we owe");
  const el = (t, c, x) => { const e = document.createElement(t); if (c) e.className = c; if (x != null) e.textContent = x; return e; };

  /* ---------- loader and messages ---------- */
  let timer;
  function loading(on, text) {
    const box = $("#mlLoad"); if (!box) return;
    clearTimeout(timer);
    if (!on) return box.classList.remove("on");
    $("p", box).textContent = T(text || "Loading");
    timer = setTimeout(() => box.classList.add("on"), 120);   // quick pages never flash
  }
  function toast(text, bad) {
    $$(".ml-toast").forEach(t => t.remove());
    const t = el("div", "ml-toast" + (bad ? " bad" : ""), text);
    t.setAttribute("role", bad ? "alert" : "status");
    document.body.append(t);
    setTimeout(() => t.remove(), bad ? 9000 : 4500);
  }
  async function send(url, body) {
    const token = $(".ml [name=csrfmiddlewaretoken]").value, json = !(body instanceof FormData);
    let reply;
    try {
      reply = await fetch(url, { method: "POST", headers: { "X-CSRFToken": token, ...(json && { "Content-Type": "application/json" }) }, body: json ? JSON.stringify(body) : body });
    } catch (e) { throw Error(T("No connection. Your entry is still on the screen; press Save again.")); }
    let data; try { data = await reply.json(); } catch (e) { throw Error(T(reply.status === 403 ? "Your session ended or your role does not allow this." : "The server could not save this. Press Save again.")); }
    if (!data.ok) throw Object.assign(Error(data.message), { ask: data.ask });
    return data;
  }

  /* ---------- our own "leave this page?" popup ---------- */
  const unsaved = () => !!window.mlUnsaved?.();
  function middle(wrap) {
    const side = $(".erp-company-sidebar"), bar = $(".modern-topbar");
    wrap.style.left = (side && window.innerWidth >= 992 ? Math.max(0, side.getBoundingClientRect().right) : 0) + "px";
    wrap.style.top = (bar ? Math.max(0, bar.getBoundingClientRect().bottom) : 0) + "px";
  }
  function askLeave(go, stay) {
    $(".ml-leave")?.remove();
    const wrap = el("div", "ml-leave"), box = el("div", "ml-leave-box"), row = el("div", "ml-leave-actions");
    const no = el("button", "ml-btn", T("Stay here")), yes = el("button", "ml-btn go", T("Leave page"));
    no.type = yes.type = "button";
    box.setAttribute("role", "alertdialog"); box.setAttribute("aria-modal", "true"); box.setAttribute("aria-label", T("Leave this page?"));
    row.append(no, yes);
    box.append(el("div", "ml-leave-icon", "!"), el("h3", "", T("Leave this page?")), el("p", "", T("This entry is not saved. If you leave, it will be lost.")), row);
    wrap.append(box); ($(".ml") || document.body).append(wrap);
    middle(wrap);
    const close = () => { wrap.remove(); document.removeEventListener("keydown", esc); stay?.(); };
    const esc = e => { if (e.key === "Escape") close(); };
    document.addEventListener("keydown", esc);
    no.onclick = close; wrap.onclick = e => { if (e.target === wrap) close(); };
    yes.onclick = () => { window.mlForget?.(); wrap.remove(); document.removeEventListener("keydown", esc); go(); };
    no.focus();
  }
  if (!window.mlLeaveReady) {
    window.mlLeaveReady = true;
    // capture phase: runs before the link (or htmx) acts
    window.addEventListener("click", e => {
      const a = e.target.closest?.("a[href]");
      if (!a || !unsaved() || e.button || e.metaKey || e.ctrlKey || e.shiftKey || a.target === "_blank" || a.hasAttribute("download")) return;
      const href = a.getAttribute("href");
      if (!href || href.startsWith("#") || href.startsWith("javascript:")) return;
      e.preventDefault(); e.stopImmediatePropagation();
      askLeave(() => { location.href = a.href; });
    }, true);
  }

  /* ---------- dropdown: our own list instead of the browser's (phones keep their own picker) ---------- */
  function dropdowns() {
    let list = null, owner = null, at = 0, top = 0;
    const close = () => { list?.remove(); list = owner = null; };
    const mark = i => { const all = $$("button", list); at = (i + all.length) % all.length; all.forEach((b, n) => b.classList.toggle("on", n === at)); all[at]?.scrollIntoView({ block: "nearest" }); };
    const choose = o => { const s = owner; close(); s.focus(); if (s.value !== o.value) { s.value = o.value; s.dispatchEvent(new Event("input", { bubbles: true })); s.dispatchEvent(new Event("change", { bubbles: true })); } };
    function open(s) {
      close(); owner = s; list = el("div", "ml-list ml-drop"); list.setAttribute("role", "listbox");
      const options = [...s.options].filter(o => !o.hidden && !o.disabled);
      options.forEach(o => { const b = el("button", o.selected ? "picked" : "", o.text); b.type = "button"; b.tabIndex = -1; b.setAttribute("role", "option");
        b.onmousedown = e => { e.preventDefault(); choose(o); }; list.append(b); });
      s.closest(".ml").append(list);
      const r = s.getBoundingClientRect(); top = r.top;
      const below = window.innerHeight - r.bottom - 12, up = below < 180 && r.top > below;
      list.style.left = r.left + "px"; list.style.minWidth = list.style.maxWidth = r.width + "px";
      list.style.maxHeight = Math.min(290, up ? r.top - 12 : below) + "px";
      list.style[up ? "bottom" : "top"] = (up ? window.innerHeight - r.top : r.bottom) + "px";
      mark(Math.max(0, options.findIndex(o => o.selected)));
      list.options = options;
    }
    const mine = t => t.matches?.(".ml select:not([multiple]):not(:disabled)") && window.matchMedia("(pointer: fine)").matches;
    document.addEventListener("mousedown", e => {
      if (mine(e.target) && !e.button) { e.preventDefault(); e.target.focus({ preventScroll: true }); return owner === e.target ? close() : open(e.target); }
      if (list && !list.contains(e.target)) close();
    });
    document.addEventListener("keydown", e => {
      if (!mine(e.target)) return;
      if (!list) { if (["ArrowDown", "ArrowUp", "Enter", " "].includes(e.key)) { e.preventDefault(); open(e.target); } return; }
      if (e.key === "Escape" || e.key === "Tab") return close();
      e.preventDefault();
      if (e.key === "ArrowDown" || e.key === "ArrowUp") mark(at + (e.key === "ArrowDown" ? 1 : -1));
      if (e.key === "Enter" || e.key === " ") choose(list.options[at]);
    });
    document.addEventListener("focusout", e => { if (e.target === owner) close(); });
    window.addEventListener("scroll", e => { if (list && !list.contains(e.target) && Math.abs(owner.getBoundingClientRect().top - top) > 2) close(); }, true);   // only if the box really moved
    window.addEventListener("resize", close);
  }

  /* ---------- search-and-pick box ---------- */
  function pick(box, chosen) {
    const text = $("input[type=text]", box), id = $("input[type=hidden]", box), hint = $(".hint", box);
    let list, items = [], at = -1, wait, turn = 0;
    const close = () => { list?.remove(); list = null; at = -1; text.setAttribute("aria-expanded", "false"); };
    function choose(item) {
      id.value = item.id; text.value = item.text; box.item = item; close();
      if (hint && item.balance !== undefined) hint.textContent = due(num(item.balance));
      box.dispatchEvent(new CustomEvent("pick", { bubbles: true, detail: item }));
      chosen?.(item);
    }
    function show(rows) {
      items = rows; close(); list = el("div", "ml-list");
      const party = box.hasAttribute("data-party"), newable = party && !!box.closest("form")?.mlNew;
      if (!rows.length) list.append(el("p", "", T(newable && !text.value.trim() ? (box.closest("form").elements.mode.value === "cash" ? "No cash name yet." : "No supplier or customer account yet.") : "Nothing found.")));
      const table = rows.length && rows[0].no !== undefined;   // accounts are shown in columns
      if (table) { list.classList.add("acc"); const head = el("div", "head"); ["Account name", "Proprietor", "Type", "Address", "Account No"].forEach(h => head.append(el("span", "", T(h)))); list.append(head); }
      rows.forEach(item => { const b = el("button", "", table ? "" : item.text); b.type = "button"; b.tabIndex = -1;
        if (table) [item.text, item.prop, item.type, item.place, item.no].forEach(v => { const c = el("span", v ? "" : "none", v || "—"); c.title = v || ""; b.append(c); });
        else b.append(el("small", "", item.sub));
        b.onmousedown = e => { e.preventDefault(); choose(item); }; list.append(b); });
      const f = box.closest("form"), name = id.value ? "" : text.value.trim();
      if (box.hasAttribute("data-party") && f?.dataset.addParty && (f.mlNew || (f.elements.mode?.value !== "cash" && name)) && !rows.some(r => r.text.toLowerCase() === name.toLowerCase())) {
        const b = el("button", "new", name ? `+ ${T("Add new")}: ${name}` : `+ ${T("Add new")}`); b.type = "button"; b.tabIndex = -1;
        b.onmousedown = async e => { e.preventDefault(); if (f.mlNew) { close(); return f.mlNew(name); } if (b.disabled) return; b.disabled = true; const d = new FormData(); d.set("name", name); d.set("quick", f.dataset.quick);
          try { const a = await send(f.dataset.addParty, d); choose({ id: a.id, text: a.text, balance: "0" }); toast(a.message); } catch (err) { b.disabled = false; toast(err.message, true); } };
        list.append(b);
      }
      const typed = party && f?.elements.mode?.value === "cash";   // a cash name may be new: pick only with the arrow keys
      text.after(list); if (table) place(); text.setAttribute("aria-expanded", "true"); mark(rows.length && !typed && !(party && !text.value.trim()) ? 0 : -1);   // an empty name box picks nobody by itself
    }
    function place() {   // as wide as the columns need, and always inside the screen
      const edge = document.documentElement.clientWidth, wide = Math.min(780, edge - 16), left = box.getBoundingClientRect().left;
      list.style.width = list.style.maxWidth = wide + "px"; list.style.left = Math.min(0, edge - 8 - wide - left) + "px";
      list.classList.toggle("narrow", wide < 560);
    }
    function mark(i) { at = i; $$("button:not(.new)", list).forEach((b, n) => { b.classList.toggle("on", n === i); if (n === i) b.scrollIntoView({ block: "nearest" }); }); }
    async function search() {
      const mine = ++turn, u = new URL(box.dataset.pick, location.href); u.searchParams.set("q", id.value ? "" : text.value.trim());   // something chosen: the arrow shows all again
      try { const d = await (await fetch(u)).json(); if (mine === turn && document.activeElement === text) show(d.items); } catch (e) { /* offline: keep typing */ }
    }
    text.autocomplete = "off"; text.setAttribute("role", "combobox"); text.setAttribute("aria-expanded", "false");
    text.addEventListener("input", () => { id.value = ""; box.item = null; if (hint) hint.textContent = ""; box.dispatchEvent(new CustomEvent("pick", { bubbles: true })); clearTimeout(wait); wait = setTimeout(search, 170); });
    text.addEventListener("focus", () => { if (text.mlQuiet) return; text.select(); search(); });
    text.addEventListener("click", () => { if (!list) search(); });
    text.addEventListener("blur", () => { turn++; setTimeout(close, 120); const free = box.hasAttribute("data-party") && box.closest("form")?.elements.mode?.value === "cash";   /* a cash name is kept as typed */
      if (!id.value && !free) text.value = ""; });
    text.addEventListener("keydown", e => {
      if (e.key === "Escape") return close();
      if (!list) return;
      if (e.key === "ArrowDown" || e.key === "ArrowUp") { e.preventDefault(); if (items.length) mark((at + (e.key === "ArrowDown" ? 1 : -1) + items.length) % items.length); }
      if ((e.key === "Enter" || e.key === "Tab") && at >= 0 && items[at]) { if (e.key === "Enter") e.preventDefault(); choose(items[at]); }
    });
    box.set = item => { id.value = item.id; text.value = item.text; box.item = item; if (hint && item.balance !== undefined) hint.textContent = due(num(item.balance)); };
  }

  /* ---------- goods lines ---------- */
  function lines(box, monKg, changed) {
    const make = $("template", box.closest(".ml")), rows = $(".ml-lines", box), noRate = box.dataset.rate === "no";
    const g = (row, k) => $(`[data-k=${k}]`, row);
    function work(row, from) {
      const bags = num(g(row, "bags").value), size = num(g(row, "bag_kg").value), w = g(row, "kg");
      if ((from === "bags" || from === "bag_kg") && bags && size) w.value = +(bags * size).toFixed(3);
      const weight = num(w.value); row.kg = weight;
      $(".mon", row).textContent = weight ? `${(weight / monKg).toLocaleString("en-IN", { maximumFractionDigits: 3 })} ${T("mon")}` : "";
      if (noRate) { row.amount = 0; return; }
      const rate = num(g(row, "rate").value), per = g(row, "rate_per").value;
      row.amount = r2(per === "bag" ? bags * rate : per === "kg" ? weight * rate : weight * rate / monKg);
      $(".amt", row).textContent = rate ? fmt(row.amount) : box.dataset.auto && weight ? T("Auto") : "0.00";
    }
    function add(data) {
      const row = make.content.firstElementChild.cloneNode(true);
      if (noRate) { row.classList.add("norate"); $$(".rate-only", row).forEach(x => x.remove()); }
      rows.append(row);
      const p = $(".ml-pick", row), last = row.previousElementSibling;
      const u = new URL(box.dataset.products, location.href); if (box.dataset.side === "out") u.searchParams.set("stock", 1); p.dataset.pick = u;
      pick(p, item => { if (item.bag_kg && !g(row, "bag_kg").value) g(row, "bag_kg").value = +num(item.bag_kg); const r = g(row, "rate"), per = g(row, "rate_per"); if (r && !r.value && (item.bag_rate || item.unit_rate)) { per.value = item.bag_rate ? "bag" : "kg"; r.value = +num(item.bag_rate || item.unit_rate); } work(row, "bag_kg"); changed(); g(row, "bags").focus(); });
      if (last) g(row, "godown").value = g(last, "godown").value;
      if (data) { p.set({ id: data.product, text: data.product_text }); ["godown", "bags", "bag_kg", "kg", "rate", "rate_per"].forEach(k => { const f = g(row, k); if (f) f.value = k === "bags" || k === "bag_kg" || k === "kg" || k === "rate" ? (data[k] === "" ? "" : +num(data[k])) : data[k]; }); }
      else if (box.dataset.per && g(row, "rate_per")) g(row, "rate_per").value = box.dataset.per;
      row.addEventListener("input", e => { work(row, e.target.dataset.k); changed(); });
      row.addEventListener("change", e => { work(row, e.target.dataset.k); changed(); });
      $(".ml-x", row).onclick = () => { if (rows.children.length > 1) row.remove(); else { row.remove(); add(); } changed(); };
      work(row); return row;
    }
    $("[data-add]", box).onclick = () => { $("input[type=text]", add()).focus(); };
    rows.addEventListener("keydown", e => { if (e.key === "Enter" && e.target.matches("[data-k]") && !e.defaultPrevented) { e.preventDefault(); $("input[type=text]", add()).focus(); } });
    return { add, all: () => [...rows.children], kg: () => [...rows.children].reduce((a, r) => a + (r.kg || 0), 0), money: () => r2([...rows.children].reduce((a, r) => a + (r.amount || 0), 0)),
      read: () => [...rows.children].map(r => { const o = { product: $("input[type=hidden]", r).value }; $$("[data-k]", r).forEach(f => o[f.dataset.k] = f.value); return o; }).filter(o => o.product || num(o.kg)) };
  }

  /* ---------- purchase / sales: entry form on one side, list on the other ---------- */
  function cart(f, monKg, changed) {
    const entry = $("[data-entry]", f), table = $(".mm-table", f), body = $("tbody", table), foot = $("tfoot", table);
    const e = k => $(`[data-e=${k}]`, entry), box = $("[data-product]", entry), hidden = $("input[type=hidden]", box), text = $("input[type=text]", box);
    const buying = f.dataset.kind === "purchase", rows = [], RATES = ["bag_rate", "mon_rate", "unit_rate"];
    let item = null, editing = null, src = "";   // src: the rate typed last. Amount is only calculated.
    const trim = n => n ? +n.toFixed(3) : "";
    const isKg = uom => !uom || /^(kg|kgs|kilogram|কেজি)$/i.test(uom.trim());
    const isBag = uom => !!uom && /^(bag|bags|বস্তা|ব্যাগ)$/i.test(uom.trim());
    const weigh = l => isKg(l.uom) ? num(l.kg) : isBag(l.uom) ? num(l.weight) || num(l.bags) * num(l.bag_kg) : 0;   // real kg, for mon
    const packed = l => isBag(l.uom) && num(l.bag_kg) > 0;   // counted in bags, shown on screen in kg
    const shown = l => packed(l) ? weigh(l) : num(l.kg);   // the Unit Qty the user sees
    function figure(l) {
      const bags = num(l.bags), units = num(l.kg), w = weigh(l), rate = num(l.rate), full = packed(l) ? w / num(l.bag_kg) : bags;   // full: bags before rounding
      l.amount = r2(l.rate_per === "bag" ? full * rate : l.rate_per === "kg" ? units * rate : w * rate / monKg);
      l.per = { bag: l.rate_per === "bag" ? rate : full && l.amount ? l.amount / full : 0, mon: l.rate_per === "mon" ? rate : w && l.amount ? l.amount / w * monKg : 0,
        unit: l.rate_per === "kg" && !packed(l) ? rate : shown(l) && l.amount ? l.amount / shown(l) : 0 };
      return l;
    }
    const PER = { bag_rate: "bag", mon_rate: "mon", unit_rate: "kg" };
    function current() {
      const used = src && num(e(src).value) ? src : "", uom = item?.uom, size = num(e("bag_kg").value), bag = packed({ uom, bag_kg: size });
      let rate = used ? e(used).value : "", per = PER[used] || "mon";
      if (bag && per === "kg") { per = "bag"; rate = +(num(rate) * size).toFixed(4); }   // rate per kg -> rate per bag
      const bags = !isBag(uom) ? e("bags").value : size ? +(num(e("kg").value) / size).toFixed(3) || "" : e("kg").value;   // stock of a Bag product is counted in bags
      return figure({ side: mode, product: hidden.value, product_text: text.value, uom, godown: e("godown").value, bags, bag_kg: e("bag_kg").value,
        kg: bag ? bags : e("kg").value, weight: bag ? e("kg").value : "", rate, rate_per: per, note: e("note").value });
    }
    let mode = "";   // quantity side in use, "bag" or "mon": the other side stays empty
    let waiting = 0;   // Mon Qty typed before the bag count, for a product with no bag size. No box is ever disabled.
    function show(from) {   // fill every box the user did not just type
      const l = current(), per = { bag_rate: l.per.bag, mon_rate: l.per.mon, unit_rate: l.per.unit };
      const side = src === "bag_rate" || src === "mon_rate" ? src : mode ? mode + "_rate" : "";
      RATES.forEach(k => { if (k !== from && k !== src) e(k).value = src && per[k] && (k === "unit_rate" || k === side) ? +per[k].toFixed(2) : ""; });
      $("[data-amount]", entry).textContent = fmt(l.amount);
      mark(l);
    }
    function work(from) {
      const bag = isBag(item?.uom), own = bag && !num(item?.bag_kg);   // own: the weight of a bag comes from what is typed here
      let bags = num(e("bags").value || (bag ? e("kg").value : "")), size = num(e("bag_kg").value);
      if (own && from === "mon") { waiting = bags ? 0 : num(e("mon").value); if (bags) e("bag_kg").value = trim(num(e("mon").value) * monKg / bags); }
      else if (own && waiting && bags && (from === "bags" || from === "kg")) e("bag_kg").value = trim(waiting * monKg / bags);
      bags = num(e("bags").value); size = num(e("bag_kg").value);
      if (from === "mon") { mode = "mon"; if (!own) { e("bags").value = ""; bags = 0; if (src === "bag_rate") src = ""; } }
      else if (from === "bags" && (bag || size)) { mode = "bag"; if (!own) { e("mon").value = ""; if (src === "mon_rate") src = ""; } }
      if (from === "mon") {   // Unit Qty = Mon Qty x 40
        e("kg").value = bag && !size ? "" : trim(num(e("mon").value) * monKg);
      } else if (from === "bags" || from === "bag_kg") {   // Unit Qty = bags x Unit/Bag
        if (size && (bags || from === "bags")) e("kg").value = trim(bags * size);
        else if (bag && from === "bags") e("kg").value = e("bags").value;
      } else if (from === "kg" && bag && mode !== "mon") { e("bags").value = size ? trim(num(e("kg").value) / size) : e("kg").value; mode = "bag"; }
      if (from !== "mon" && !(waiting && !num(e("bags").value))) {
        const weight = !bag || size ? num(e("kg").value) : 0;
        e("mon").value = (own || mode === "mon") && (isKg(item?.uom) || bag) ? trim(weight / monKg) : "";
      }
      if (bag) $("[data-uom]", entry).textContent = num(e("bag_kg").value) ? T("kg") : item.uom;
      if (RATES.includes(from)) src = e(from).value.trim() ? from : "";
      show(from);
    }
    const saved = [];   // lines of the sale being changed: their stock is free to sell again
    function left(l) {   // what a sale can still take; null when buying or not known
      if (buying || item?.kg === undefined) return null;
      const g = String(l.godown || ""), same = x => String(x.product) === String(l.product) && (!g || String(x.godown) === g);
      const add = list => list.filter(x => same(x) && x !== editing).reduce((a, x) => a + num(x.kg), 0);
      return +(num(g ? item.places?.[g] : item.kg) + saved.filter(same).reduce((a, x) => a + num(x.kg), 0) - add(rows)).toFixed(3);
    }
    const tooMuch = (l, have) => have !== null && (num(l.kg) > have || num(l.bags) > have);
    const noStock = (l, have) => `${T("Not enough stock. Available:")} ${kg(Math.max(0, have))} ${isKg(l.uom) ? T("kg") : l.uom}`;
    function mark(l) {   // a sale over the stock is stopped while it is being typed
      const have = left(l), over = tooMuch(l, have);
      $("[data-stock]", entry).classList.toggle("over", over);
      ["bags", "kg", "mon"].forEach(k => e(k).classList.toggle("ml-over", over));
      $("[data-put]", entry).disabled = over;
      if (over) toast(noStock(l, have), true); else if (entry.wasOver) $$(".ml-toast").forEach(t => t.remove());
      entry.wasOver = over;
    }
    function stock() {   // no godown chosen: all godowns together
      const g = e("godown").value, have = item?.kg === undefined ? null : num(g ? item.places?.[g] : item.kg);
      $("[data-stock]", entry).textContent = have === null ? "—" : `${kg(have)} ${isKg(item.uom) ? T("kg") : item.uom}`;
    }
    function unit(uom) {
      $("[data-uom]", entry).textContent = isKg(uom) ? T("kg") : uom;
      $$("[data-kgonly]", entry).forEach(x => x.hidden = !isKg(uom) && !isBag(uom));
    }
    function labels() {
      $("[data-put]", entry).textContent = editing ? T("Update Product") : `+ ${T("Add Product")}`;
      $("[data-clear]", entry).textContent = T(editing ? "Cancel" : "Clear");
    }
    function clear(focus) {
      src = ""; mode = ""; waiting = 0; editing = null;
      ["bags", "bag_kg", "mon", "kg", "note", ...RATES].forEach(k => e(k).value = "");
      hidden.value = ""; text.value = ""; box.item = null; item = null; unit(); stock(); work(); labels(); draw();
      if (focus) { text.mlQuiet = true; text.focus(); text.mlQuiet = false; }
    }
    function picked(p) {
      item = p; unit(p.uom); stock();
      e("bag_kg").value = p.bag_kg ? +num(p.bag_kg) : "";   // from the product setup
      waiting = 0; mode = num(e("bags").value) ? "bag" : num(e("mon").value) ? "mon" : "";
      if (!src) { if (num(p.bag_rate)) { src = "bag_rate"; e(src).value = +num(p.bag_rate); } else if (num(p.unit_rate)) { src = "unit_rate"; e(src).value = +num(p.unit_rate); } }
      work("bag_kg"); e("bags").focus();
    }
    async function refresh(id) {   // stock of a row that is being edited
      const u = new URL(box.dataset.pick, location.href); u.searchParams.set("id", id);
      try { const p = (await (await fetch(u)).json()).items[0]; if (p && hidden.value === String(id)) { item = p; stock(); mark(current()); } } catch (err) { /* offline */ }
    }
    const td = (tr, value, cls) => { const c = el("td", cls, value); tr.append(c); return c; };
    function draw() {
      body.textContent = ""; foot.textContent = "";
      const show = v => v || "-";
      rows.forEach((l, i) => {
        const tr = el("tr", l === editing ? "editing" : ""), w = weigh(l);
        td(tr, i + 1, "sl");
        const name = td(tr, l.product_text, "nm"); if (l.note) name.append(el("small", "", l.note));
        name.title = l.product_text;
        const bagSide = l.side === "bag", monSide = l.side === "mon";
        td(tr, show((!monSide && num(l.bags)) && kg(num(l.bags)))); td(tr, show((bagSide && l.per.bag) && fmt(l.per.bag)));
        if (buying) { td(tr, show((!bagSide && w) && kg(w / monKg)), "opt"); td(tr, show((monSide && w && l.per.mon) && fmt(l.per.mon)), "opt"); }
        td(tr, kg(shown(l)) + (isKg(l.uom) || packed(l) ? "" : " " + l.uom)); td(tr, show(l.per.unit && fmt(l.per.unit))); td(tr, show(l.amount && fmt(l.amount)));
        const x = el("button", "ml-x", "×"); x.type = "button"; x.title = T("Remove"); td(tr, "", "del").append(x);
        x.onclick = ev => { ev.stopPropagation(); const gone = rows.splice(i, 1)[0]; gone === editing ? clear() : draw(); changed(); };
        tr.onclick = () => { load(l); changed(); };
        body.append(tr);
      });
      if (!rows.length) { const tr = el("tr"), c = td(tr, T("No product added yet."), "none"); c.colSpan = buying ? 10 : 8; body.append(tr); return; }
      const sum = k => rows.reduce((a, l) => a + num(l[k]), 0), tr = el("tr"), weight = rows.reduce((a, l) => a + (l.side === "bag" ? 0 : weigh(l)), 0), count = rows.reduce((a, l) => a + (l.side === "mon" ? 0 : num(l.bags)), 0);
      const same = new Set(rows.map(l => isKg(l.uom) || packed(l) ? "kg" : l.uom.trim().toLowerCase())).size === 1;
      td(tr, "", "sl"); td(tr, T("Total"), "nm"); td(tr, show(count && kg(count))); td(tr, "-");
      if (buying) { td(tr, show(weight && kg(weight / monKg)), "opt"); td(tr, "-", "opt"); }
      td(tr, show(same && kg(rows.reduce((a, l) => a + shown(l), 0)))); td(tr, "-"); td(tr, show(sum("amount") && fmt(r2(sum("amount"))))); td(tr, "", "del"); foot.append(tr);
    }
    function load(l) {
      clear(); editing = l; hidden.value = l.product; text.value = l.product_text; item = { uom: l.uom, bag_kg: l.bag_kg }; unit(l.uom);
      ["godown", "bags", "bag_kg", "kg", "note"].forEach(k => e(k).value = l[k] === undefined ? "" : l[k]);
      mode = l.side || ""; if (mode === "mon") { e("bags").value = ""; e("mon").value = trim(weigh(l) / monKg); }
      const basis = l.rate_per === "bag" ? "bag_rate" : l.rate_per === "kg" ? "unit_rate" : "mon_rate";
      if (l.rate !== "") { src = basis; e(src).value = l.rate; }
      if (packed(l)) e("kg").value = trim(shown(l));
      work("loaded"); labels(); draw(); refresh(l.product);
    }
    function put() {
      const l = current();
      if (!l.product) { toast(T("Choose the product."), true); return text.focus(); }
      if (!l.godown) { toast(T("Choose the warehouse."), true); return e("godown").focus(); }
      if (num(l.kg) <= 0) { toast(T("Enter the quantity."), true); return e("kg").focus(); }
      const have = left(l);
      if (tooMuch(l, have)) { toast(noStock(l, have), true); return e(isBag(l.uom) ? "bags" : "kg").focus(); }
      if (l.rate_per === "mon" && num(l.rate) && !weigh(l)) { toast(T("Enter Mon Qty to use Mon Rate."), true); return e("mon").focus(); }
      if (editing) rows[rows.indexOf(editing)] = l; else rows.push(l);
      clear(true); changed();
    }
    box.dataset.pick = new URL(entry.dataset.products, location.href); pick(box, picked);
    entry.addEventListener("focusin", ev => { const x = ev.target; if (x.matches("input.n[data-e]")) setTimeout(() => document.activeElement === x && x.select(), 0); });
    text.addEventListener("input", () => { item = null; stock(); });
    e("godown").addEventListener("change", () => { stock(); mark(current()); });
    entry.addEventListener("input", ev => work(ev.target.dataset.e));
    /* Enter and Tab do the same: next field; after the last product field, Add Product. Shift+Tab goes back. */
    const usable = x => !x.disabled && !x.readOnly && x.type !== "hidden" && (x.type !== "radio" || x.checked) && x.offsetParent !== null;
    function ahead(from) {
      const inEntry = entry.contains(from), all = $$("input, select", inEntry ? entry : $(".mm-sum", f)).filter(x => x === from || usable(x));
      const next = all[all.indexOf(from) + 1];
      if (next) { next.focus(); return void next.select?.(); }
      if (inEntry) return put();
      $(".mm-cart button[type=submit].go", f).focus();
    }
    f.addEventListener("keydown", ev => {
      const x = ev.target;
      if ((ev.key !== "Enter" && ev.key !== "Tab") || ev.shiftKey || ev.ctrlKey || ev.altKey || ev.metaKey || ev.isComposing) return;
      if (!x.matches("input, select") || !(entry.contains(x) || x.closest(".mm-sum"))) return;
      if (document.activeElement !== x) return ev.preventDefault();   // picking from a list already moved on
      if (ev.key === "Enter" && x.matches("select")) {
        if ($(".ml-drop")) return void setTimeout(() => ahead(x), 0);   // choose from the list, then move
        if (!x.value) return;                                          // nothing chosen: Enter opens the list
      }
      ev.preventDefault(); ev.stopPropagation();
      if (x === text && !hidden.value) return void x.click();          // a product is needed first
      ahead(x);
    });
    $("[data-put]", entry).onclick = put; $("[data-clear]", entry).onclick = () => clear(true);
    draw();
    return { add: data => { if (!data) return; const l = { ...data }; ["bags", "bag_kg", "kg", "rate"].forEach(k => l[k] = l[k] === "" ? "" : +num(l[k])); l.side = num(l.rate) && l.rate_per === "mon" ? "mon" : num(l.bags) ? "bag" : ""; const full = l.bags * l.bag_kg; if (Math.abs(full - Math.round(full)) <= l.bag_kg * .0005) l.weight = Math.round(full); figure(l); rows.push(l); saved.push({ ...l }); draw(); },
      all: () => rows, kg: () => rows.reduce((a, l) => a + num(l.kg), 0), money: () => r2(rows.reduce((a, l) => a + l.amount, 0)), waiting: () => hidden.value ? (editing ? "Press Update Product or Cancel first." : "Press Add Product first, or Clear it.") : "",
      read: () => rows.map(({ product, godown, bags, bag_kg, kg, rate, rate_per, weight, note }) => ({ product, godown, bags, bag_kg, kg, rate, rate_per, weight: weight || "", note })) };
  }

  /* production: one short form; each product goes to the input list or the output list */
  function prod(f, monKg, changed) {
    const entry = $("[data-entry]", f), box = $("[data-product]", entry), text = $("input[type=text]", box), hidden = $("input[type=hidden]", box);
    const e = k => $(`[data-e=${k}]`, entry), RATES = ["bag_rate", "mon_rate", "unit_rate"], dryer = f.elements.dryer_no;
    const trim = n => n ? +n.toFixed(3) : "";
    const isKg = uom => !uom || /^(kg|kgs|kilogram|কেজি)$/i.test(uom.trim());
    const isBag = uom => !!uom && /^(bag|bags|বস্তা|ব্যাগ)$/i.test(uom.trim());
    const rows = { input: [], output: [] }, saved = [];
    let item = null, editing = null, src = "", mode = "";   // src: rate typed last; mode: "bag" or "mon", the other side stays empty
    const side = () => $("[name=what]:checked", entry).value, taking = () => side() === "input";
    const size = () => num(e("bag_kg").value), monSize = () => num(e("mon_size").value) || monKg;
    function figure(l) {
      const packed = isBag(l.uom) && l.bag_kg > 0, full = packed ? l.weight / l.bag_kg : num(l.bags), units = packed ? l.weight : num(l.kg);
      if (l.side === "input") l.amount = r2((packed ? full : num(l.kg)) * num(l.cost_each));
      else l.amount = r2(l.src === "bag_rate" ? full * l.rate : l.src === "mon_rate" ? l.weight * l.rate / l.mon_size : l.src === "unit_rate" ? units * l.rate : 0);
      return l;
    }
    function current() {
      const uom = item?.uom, bag = isBag(uom), s = size(), typed = num(e("kg").value);
      const bags = bag ? (s ? trim(typed / s) : "") : e("bags").value;
      const cost = taking() ? num(item?.rate_kg) || num(editing?.cost_each) : 0;
      return figure({ side: side(), product: hidden.value, product_text: text.value, uom, godown: e("godown").value, godown_text: e("godown").selectedOptions[0]?.text || "",
        bags, bag_kg: s, kg: bag ? num(bags) : typed, weight: isKg(uom) || bag ? typed : 0, mon_size: monSize(), mode, note: e("note").value, cost_each: cost,
        src: !taking() && src && num(e(src).value) ? src : "", rate: !taking() && src ? num(e(src).value) : 0 });
    }
    const unitsOf = l => isBag(l.uom) && l.bag_kg > 0 ? l.weight : num(l.kg);   // the quantity as shown on screen
    function left(l) {   // stock that can still be taken as input; null when not known
      if (l.side !== "input" || item?.kg === undefined) return null;
      const g = String(l.godown || ""), same = x => x.side === "input" && String(x.product) === String(l.product) && (!g || String(x.godown) === g);
      const add = list => list.filter(x => same(x) && x !== editing).reduce((a, x) => a + num(x.kg), 0);
      return +(num(g ? item.places?.[g] : item.kg) + add(saved) - add(rows.input)).toFixed(3);
    }
    const tooMuch = (l, have) => have !== null && (num(l.kg) > have || num(l.bags) > have);
    const noStock = (l, have) => `${T("Not enough stock. Available:")} ${kg(Math.max(0, have))} ${isKg(l.uom) ? T("kg") : l.uom}`;
    let wasOver = false;
    function show(from) {   // fill the boxes that are calculated
      const l = current(), take = taking();
      RATES.forEach(k => e(k).readOnly = take);   // input cost always comes from stock
      const units = unitsOf(l), each = take ? (units ? l.amount / units : 0) : 0, s = size(), w = l.weight;
      const perUnit = take ? each : l.src === "unit_rate" ? l.rate : units && l.amount ? l.amount / units : 0;
      const per = { unit_rate: perUnit, bag_rate: take ? (s ? each * s : num(l.bags) ? l.amount / num(l.bags) : 0) : s && w ? l.amount / (w / s) : num(l.bags) ? l.amount / num(l.bags) : 0, mon_rate: w ? l.amount / w * l.mon_size : 0 };
      const use = l.src === "bag_rate" || l.src === "mon_rate" ? l.src : mode ? mode + "_rate" : "";
      RATES.forEach(k => { if (k !== from && (take || k !== src)) e(k).value = (take || src) && per[k] && (k === "unit_rate" || k === use) ? +per[k].toFixed(2) : ""; });
      $("[data-amount]", entry).textContent = fmt(l.amount);
      const have = left(l), over = tooMuch(l, have);
      $("[data-stock]", entry).classList.toggle("over", over);
      ["bags", "kg", "mon"].forEach(k => e(k).classList.toggle("ml-over", over));
      $("[data-put]", entry).disabled = over;
      if (over) toast(noStock(l, have), true); else if (wasOver) $$(".ml-toast").forEach(t => t.remove());
      wasOver = over;
    }
    function work(from) {
      const bag = isBag(item?.uom), s = size();
      if (from === "bags") { mode = "bag"; e("mon").value = ""; if (src === "mon_rate") src = ""; }
      else if (from === "mon") { mode = "mon"; e("bags").value = ""; if (src === "bag_rate") src = ""; }
      if (from === "mon") e("kg").value = trim(num(e("mon").value) * monSize());
      else if ((from === "bags" || from === "bag_kg") && mode !== "mon" && s) { if (e("bags").value || from === "bags") e("kg").value = trim(num(e("bags").value) * s); }
      else if (from === "bags" && bag) e("kg").value = e("bags").value;
      else if (from === "kg" && mode === "bag" && bag && s) e("bags").value = trim(num(e("kg").value) / s);
      if (from !== "mon") e("mon").value = mode === "mon" && (isKg(item?.uom) || bag) ? trim(num(e("kg").value) / monSize()) : "";
      if (RATES.includes(from)) src = e(from).value.trim() ? from : "";
      show(from);
    }
    function stock() {
      const g = e("godown").value, have = item?.kg === undefined ? null : num(g ? item.places?.[g] : item.kg);
      $("[data-stock]", entry).textContent = have === null ? "—" : `${kg(have)} ${isKg(item.uom) ? T("kg") : item.uom}`;
    }
    const labels = () => { f.dataset.side = side(); $("[data-put]", entry).textContent = editing ? T("Update Product") : `+ ${T(taking() ? "Add Input" : "Add Output")}`; };
    function source() {   // input: only what is in stock; output: every product
      const u = new URL(entry.dataset.products, location.href); if (taking()) u.searchParams.set("stock", 1); box.dataset.pick = u;
    }
    function clear(focus) {
      src = ""; mode = ""; editing = null; item = null; box.item = null; hidden.value = ""; text.value = "";
      ["bags", "bag_kg", "mon", "kg", "note", ...RATES].forEach(k => e(k).value = ""); e("mon_size").value = monKg;
      labels(); stock(); show(); draw();
      if (focus) { text.mlQuiet = true; text.focus(); text.mlQuiet = false; }
    }
    function picked(p) {
      item = p; stock(); e("bag_kg").value = p.bag_kg ? +num(p.bag_kg) : "";
      if (!taking() && !src) { if (num(p.bag_rate)) { src = "bag_rate"; e(src).value = +num(p.bag_rate); } else if (num(p.unit_rate)) { src = "unit_rate"; e(src).value = +num(p.unit_rate); } }
      work("bag_kg"); e("bags").focus();
    }
    async function refresh(id) {   // stock of a row that is being edited
      const u = new URL(box.dataset.pick, location.href); u.searchParams.set("id", id);
      try { const p = (await (await fetch(u)).json()).items[0]; if (p && hidden.value === String(id)) { item = p; stock(); show(); } } catch (err) { /* offline */ }
    }
    function load(l) {
      $(`[name=what][value=${l.side}]`, entry).checked = true; source(); clear();
      editing = l; hidden.value = l.product; text.value = l.product_text; item = { uom: l.uom }; src = l.src; mode = l.mode;
      e("godown").value = l.godown; e("note").value = l.note || ""; e("bag_kg").value = l.bag_kg || ""; e("mon_size").value = l.mon_size;
      e("bags").value = mode === "mon" ? "" : l.bags; e("kg").value = trim(unitsOf(l)); e("mon").value = mode === "mon" ? trim(l.weight / l.mon_size) : "";
      if (src) e(src).value = l.rate;
      show(); labels(); draw(); refresh(l.product);
    }
    function put() {
      const l = current(), stop = (message, k) => { toast(message, true); (k === "product" ? text : e(k)).focus(); };
      if (!l.product) return stop(T("Choose the product."), "product");
      if (isBag(l.uom) && !l.bag_kg) return stop(T("Enter Bag Size."), "bag_kg");
      if (!l.godown) return stop(T("Choose the warehouse."), "godown");
      if (num(l.kg) <= 0) return stop(T("Enter the quantity."), "kg");
      const have = left(l);
      if (tooMuch(l, have)) return stop(noStock(l, have), "kg");
      if (l.side === "output" && !(l.src && l.rate > 0)) return stop(T("Enter the rate."), isBag(l.uom) || num(l.bags) ? "bag_rate" : "unit_rate");
      if (l.src === "bag_rate" && !num(l.bags)) return stop(T("Enter Bag Qty to use Bag Rate."), "bags");
      if (l.src === "mon_rate" && !l.weight) return stop(T("Enter Mon Qty to use Mon Rate."), "mon");
      const old = editing;
      if (old && old.side === l.side) rows[l.side][rows[l.side].indexOf(old)] = l;
      else { if (old) rows[old.side].splice(rows[old.side].indexOf(old), 1); rows[l.side].push(l); }
      clear(true); changed();
    }
    const rateText = l => {
      if (l.side === "input") { const u = unitsOf(l); return u && l.amount ? fmt(l.amount / u) : "-"; }
      return l.src ? `${fmt(l.rate)} /${l.src === "bag_rate" ? T("bag") : l.src === "mon_rate" ? T("mon") : T("kg")}` : T("Auto");
    };
    function draw() {
      $$("[data-list]", f).filter(t => t.tagName === "TABLE").forEach(table => {
        const list = rows[table.dataset.list], body = $("tbody", table), foot = $("tfoot", table), dash = v => v || "-";
        body.textContent = ""; foot.textContent = "";
        const share = $("[data-ratio]", table) && rows.input.reduce((a, l) => a + l.weight, 0);   // output kg as % of the paddy put in
        const pct = w => share && w ? (w * 100 / share).toFixed(2) + "%" : "-";
        const td = (tr, value, cls) => { const c = el("td", cls, value); tr.append(c); return c; };
        if (!list.length) { const tr = el("tr"); td(tr, T("No product added yet."), "none").colSpan = $$("th", table).filter(x => x.offsetParent).length || 8; body.append(tr); return; }
        list.forEach((l, i) => {
          const tr = el("tr", l === editing ? "editing" : "");
          td(tr, i + 1, "sl"); const name = td(tr, l.product_text, "nm"); name.title = l.product_text; name.append(el("small", "", [l.godown_text, l.note].filter(Boolean).join(" · ")));
          td(tr, dash(l.mode !== "mon" && num(l.bags) && kg(num(l.bags)))); td(tr, dash(l.mode === "mon" && l.weight && kg(l.weight / l.mon_size)));
          td(tr, kg(unitsOf(l)) + (isKg(l.uom) || (isBag(l.uom) && l.bag_kg) ? "" : " " + l.uom)); if ($("[data-ratio]", table)) td(tr, pct(l.weight)); td(tr, rateText(l)); td(tr, l.side === "output" && !l.src ? T("Auto") : fmt(l.amount));
          const x = el("button", "ml-x", "×"); x.type = "button"; x.title = T("Remove"); td(tr, "", "del").append(x);
          x.onclick = ev => { ev.stopPropagation(); const gone = list.splice(i, 1)[0]; gone === editing ? clear() : draw(); changed(); };
          tr.onclick = () => { load(l); changed(); };
          body.append(tr);
        });
        const tr = el("tr"); td(tr, "", "sl"); td(tr, T("Total"), "nm");
        td(tr, dash(list.reduce((a, l) => a + (l.mode === "mon" ? 0 : num(l.bags)), 0) && kg(list.reduce((a, l) => a + (l.mode === "mon" ? 0 : num(l.bags)), 0)))); td(tr, dash(list.reduce((a, l) => a + (l.mode === "mon" ? l.weight / l.mon_size : 0), 0) && kg(list.reduce((a, l) => a + (l.mode === "mon" ? l.weight / l.mon_size : 0), 0))));
        td(tr, kg(list.reduce((a, l) => a + unitsOf(l), 0))); if ($("[data-ratio]", table)) td(tr, pct(list.reduce((a, l) => a + l.weight, 0))); td(tr, "-"); td(tr, fmt(r2(list.reduce((a, l) => a + l.amount, 0)))); td(tr, "", "del"); foot.append(tr);
      });
    }
    function payload(l) {   // what the server gets
      let rate = l.src ? l.rate : "", per = "kg";
      const packed = isBag(l.uom) && l.bag_kg > 0, four = n => +n.toFixed(4);
      if (l.src === "bag_rate") per = "bag";
      else if (l.src === "mon_rate") { if (l.mon_size === monKg) per = "mon"; else if (packed) { per = "bag"; rate = four(l.rate * l.bag_kg / l.mon_size); } else rate = four(l.rate / l.mon_size); }
      else if (l.src === "unit_rate" && packed) { per = "bag"; rate = four(l.rate * l.bag_kg); }
      return { product: l.product, godown: l.godown, bags: l.bags, bag_kg: l.bag_kg || "", kg: l.kg, weight: packed ? l.weight : "", rate, rate_per: per, note: l.note };
    }
    const waiting = () => hidden.value ? (editing ? "Press Update Product or Cancel first." : "Press Add Product first, or Clear it.") : "";
    function add(data) {   // a line of a saved entry
      if (!data) return;
      const l = { ...data, side: data.side === "out" ? "input" : "output", bags: num(data.bags) || "", bag_kg: num(data.bag_kg), kg: num(data.kg), mon_size: monKg };
      const full = num(l.bags) * l.bag_kg, packed = isBag(l.uom) && l.bag_kg > 0;
      l.weight = packed ? (Math.abs(full - Math.round(full)) <= l.bag_kg * .0005 ? Math.round(full) : full) : isKg(l.uom) || isBag(l.uom) ? l.kg : 0;
      l.cost_each = l.side === "input" && l.kg ? (num(data.cost) || num(data.amount)) / l.kg : 0;
      l.rate = num(data.rate); l.src = l.side === "output" && l.rate ? (data.rate_per === "mon" ? "mon_rate" : data.rate_per === "bag" || isBag(l.uom) ? "bag_rate" : "unit_rate") : "";
      l.mode = l.src === "mon_rate" ? "mon" : num(l.bags) ? "bag" : "";
      rows[l.side].push(figure(l)); saved.push({ ...l }); draw();
    }
    const api = name => ({ add, all: () => rows[name === "inputs" ? "input" : "output"],
      kg: () => rows[name === "inputs" ? "input" : "output"].reduce((a, l) => a + l.weight, 0), money: () => r2(rows[name === "inputs" ? "input" : "output"].reduce((a, l) => a + l.amount, 0)),
      main: () => rows.output.filter(l => !l.src).reduce((a, l) => a + l.weight, 0), read: () => rows[name === "inputs" ? "input" : "output"].map(payload), waiting });
    source(); pick(box, picked);
    entry.addEventListener("focusin", ev => { const x = ev.target; if (x.matches("input.n[data-e]")) setTimeout(() => document.activeElement === x && x.select(), 0); });
    text.addEventListener("input", () => { item = null; stock(); });
    e("godown").addEventListener("change", () => { stock(); show(); });
    entry.addEventListener("input", ev => { if (ev.target.dataset.e) work(ev.target.dataset.e === "mon_size" ? (mode === "mon" ? "mon" : "mon_size") : ev.target.dataset.e); });
    $$("[name=what]", entry).forEach(r => r.addEventListener("change", () => { source(); clear(); }));
    /* Enter and Tab: next field; after the last one, Add Product. Shift+Tab goes back. */
    const usable = x => !x.disabled && !x.readOnly && x.type !== "hidden" && x.type !== "radio" && x.offsetParent !== null;
    function ahead(from) {
      const all = $$("input, select", entry).filter(x => x === from || usable(x)), next = all[all.indexOf(from) + 1];
      if (next) { next.focus(); return void next.select?.(); }
      put();
    }
    f.addEventListener("keydown", ev => {
      const x = ev.target;
      if (x === f.elements.extra_cost && ev.key === "Enter") { ev.preventDefault(); return $("button[type=submit]", f).focus(); }
      if ((ev.key !== "Enter" && ev.key !== "Tab") || ev.shiftKey || ev.ctrlKey || ev.altKey || ev.metaKey || ev.isComposing) return;
      if (!x.matches("input, select") || !entry.contains(x) || x.type === "radio") return;
      if (document.activeElement !== x) return ev.preventDefault();
      if (ev.key === "Enter" && x.matches("select")) { if ($(".ml-drop")) return void setTimeout(() => ahead(x), 0); if (!x.value) return; }
      ev.preventDefault(); ev.stopPropagation();
      if (x === text && !hidden.value) return void x.click();
      ahead(x);
    });
    $("[data-put]", entry).onclick = put; $("[data-clear]", entry).onclick = () => clear(true);
    $("[data-next-side]", f).onclick = () => { if (hidden.value) return toast(T(waiting()), true); $("[name=what][value=output]", entry).checked = true; source(); clear(true); };
    clear();
    return { inputs: api("inputs"), outputs: api("outputs") };
  }

  /* account or cash name on the left, its details on the right, new ones by popup */
  function memoParty(f) {
    const box = $("[data-party]", f), info = $("[data-info]", f), url = box.dataset.pick, text = $("input[type=text]", box);
    let turn = 0;
    const cash = () => f.elements.mode.value === "cash";
    function card(name, rows, photo) {
      info.textContent = "";
      const head = el("div", "mm-info-head"); info.append(head);
      if (photo) { const img = el("img"); img.src = photo; img.alt = ""; img.onerror = () => img.remove(); head.append(img); }
      head.append(el("b", "", name));
      const list = el("dl"); rows.forEach(([k, v]) => list.append(el("dt", "", k), el("dd", "", v || "-"))); info.append(list);
    }
    async function show() {
      const mine = ++turn, id = f.elements.party.value;
      apply();
      if (cash()) {
        if (!text.value.trim()) return void (info.textContent = T("No name selected."));
        return card(text.value, [[T("Contact no."), f.elements.contact.value], [T("Address"), f.elements.address.value]]);
      }
      if (!id) return void (info.textContent = T("No account selected."));
      try {
        const u = new URL(f.dataset.account, location.href); u.searchParams.set("id", id);
        const a = await (await fetch(u)).json();
        if (mine === turn) { who[0].value = a.contact; who[1].value = a.address; }
        if (mine === turn) card(a.name, [...a.rows, [T("Current balance"), due(num(a.balance))]], a.photo);
      } catch (err) { if (mine === turn) info.textContent = T("Try again"); }
    }
    const who = [f.elements.contact, f.elements.address];
    let filled = false;   // contact and address came from a picked name, not typed
    const apply = () => { box.dataset.pick = url + (cash() ? "&cash=1" : ""); who.forEach(x => x.readOnly = !cash()); };
    who.forEach(x => x.addEventListener("input", () => { filled = false; show(); }));
    $$("[name=mode]", f).forEach(r => r.addEventListener("change", () => {
      apply(); box.set({ id: "", text: "" }); box.item = null; f.elements.contact.value = f.elements.address.value = ""; show();
    }));
    box.addEventListener("pick", ev => {
      const item = ev.detail;
      if (item || filled || !cash()) { who[0].value = item?.contact || ""; who[1].value = item?.address || ""; filled = !!item; }
      show();
    });
    f.mlNew = name => {
      const wrap = el("div", "ml-leave"), pop = el("div", "ml-leave-box ml-form"), row = el("div", "ml-leave-actions");
      const field = (label, value, max) => { const l = el("label", "", T(label)), i = el("input"); i.value = value; i.maxLength = max; i.setAttribute("aria-label", T(label)); pop.append(l, i); return i; };
      const title = T(cash() ? "New cash name" : "New account");
      pop.setAttribute("role", "dialog"); pop.setAttribute("aria-modal", "true"); pop.setAttribute("aria-label", title); pop.append(el("h3", "", title));
      const who = field("Name", name, 160), phone = field("Contact no.", "", 60), address = field("Address", "", 255);
      const no = el("button", "ml-btn", T("Cancel")), yes = el("button", "ml-btn go", T("Save")); no.type = yes.type = "button";
      row.append(no, yes); pop.append(row); wrap.append(pop); $(".ml").append(wrap); middle(wrap);
      const close = () => wrap.remove();
      no.onclick = close; wrap.onclick = ev => { if (ev.target === wrap) close(); };
      yes.onclick = async () => {
        if (!who.value.trim()) return who.focus();
        yes.disabled = true;
        const d = new FormData(); d.set("name", who.value.trim()); d.set("phone", phone.value); d.set("address", address.value); d.set("quick", f.dataset.quick);
        try {
          const a = await send(cash() ? f.dataset.addCash : f.dataset.addParty, d);
          const item = { id: a.id, text: a.text, contact: a.contact, address: a.address, balance: "0" };
          box.set(item); box.dispatchEvent(new CustomEvent("pick", { bubbles: true, detail: item })); close(); toast(a.message);
        } catch (err) { toast(err.message, true); yes.disabled = false; }
      };
      pop.addEventListener("keydown", ev => { if (ev.key === "Escape") close(); if (ev.key === "Enter" && ev.target.matches("input")) { ev.preventDefault(); yes.click(); } });
      (name ? phone : who).focus();
    };
    apply();
    f.mlInfo = show; show();
  }

  /* description box: offers what was typed before; a chosen one can be cleared with the cross */
  function history(f) {
    const text = f.elements.comment, wrap = text.closest(".cx-note"), cross = $(".cx-clear", wrap);
    const past = JSON.parse($("#mlPast", f)?.textContent || "[]");
    let list, at = -1;
    const close = () => { list?.remove(); list = null; at = -1; };
    const mark = i => { at = i; [...list.children].forEach((b, n) => b.classList.toggle("on", n === at)); list.children[at]?.scrollIntoView({ block: "nearest" }); };
    const choose = value => { close(); text.value = value; cross.hidden = false; text.dispatchEvent(new Event("change", { bubbles: true })); };
    text.addEventListener("input", () => {
      close(); cross.hidden = true;
      const q = text.value.trim().toLowerCase(), found = q ? past.filter(p => p.toLowerCase().includes(q) && p.toLowerCase() !== q).slice(0, 8) : [];
      if (!found.length) return;
      list = el("div", "ml-list");
      found.forEach(p => { const b = el("button", "", p); b.type = "button"; b.tabIndex = -1; b.onmousedown = e => { e.preventDefault(); choose(p); }; list.append(b); });
      wrap.append(list);
    });
    text.addEventListener("keydown", e => {
      if (!list) return;
      if (e.key === "Escape") return close();
      if (e.key === "ArrowDown" || e.key === "ArrowUp") { e.preventDefault(); const n = list.children.length; mark((at + (e.key === "ArrowDown" ? 1 : at < 0 ? 0 : -1) + n) % n); }
      if ((e.key === "Enter" || e.key === "Tab") && at >= 0) { if (e.key === "Enter") e.preventDefault(); choose(list.children[at].textContent); }
    });
    text.addEventListener("blur", close);
    cross.onclick = () => { text.value = ""; text.dispatchEvent(new Event("input", { bubbles: true })); text.focus(); };
  }

  /* cash and transfer pages: balances now and after this entry */
  function cashForm(f) {
    const url = f.dataset.account, cashId = f.dataset.cashId, seen = {}, transfer = f.dataset.kind === "transfer";
    const account = async id => {
      if (!id) return null;
      if (!seen[id]) { const u = new URL(url, location.href); u.searchParams.set("id", id); seen[id] = fetch(u).then(r => r.json()); }
      try { return await seen[id]; } catch (e) { delete seen[id]; return null; }
    };
    const shown = (id, n) => String(id) === cashId ? fmt(n) : due(n);
    function row(key, id, bal, sign) {
      const box = $(`[data-bal=${key}]`, f), amount = num(f.elements.amount.value);
      if (!box) return;
      $("[data-now]", box).textContent = bal === null ? "-" : shown(id, bal);
      $("[data-after]", box).textContent = bal === null || f.dataset.editing ? "-" : shown(id, r2(bal + sign * amount));
    }
    /* + : we will get it from them, - : they will get it from us */
    const signed = n => !n ? fmt(0) : (n > 0 ? "+ " : "\u2212 ") + fmt(Math.abs(n));
    function statement(bal, receive) {
      const box = $("[data-bal=party]", f), amount = num(f.elements.amount.value);
      const known = bal !== null && !f.dataset.editing, change = receive ? -amount : amount;
      $("[data-name]", box).textContent = T(receive ? "Today receive" : "Today payment");
      $("[data-now]", box).textContent = bal === null ? "-" : signed(bal);
      $("[data-add]", box).textContent = amount && !f.dataset.editing ? signed(change) : "-";
      $("[data-after]", box).textContent = known ? signed(r2(bal + change)) : "-";
    }
    let turn = 0;
    async function refresh() {
      const mine = ++turn;
      if (transfer) {
        const [from, to] = [f.elements.other.value, f.elements.party.value], [a, b] = await Promise.all([account(from), account(to)]);
        if (mine !== turn) return;
        row("from", from, a ? num(a.balance) : null, -1); row("to", to, b ? num(b.balance) : null, 1); return;
      }
      const receive = f.elements.direction.value === "receive";
      if (!f.dataset.editing) f.elements.cash_kind.value = f.elements.direction.value;
      const id = f.elements.party.value, a = await account(id);
      if (mine !== turn) return;
      const info = $("[data-info]", f); info.textContent = "";
      if (!a) info.append(el("p", "", T("No account selected.")));
      else {
        if (a.photo) { const img = el("img"); img.src = a.photo; img.alt = ""; img.onerror = () => img.remove(); info.append(img); }
        const list = el("dl"); a.rows.forEach(([k, v]) => list.append(el("dt", "", k), el("dd", "", v || "-"))); info.append(el("b", "", a.name), list);
      }
      statement(a ? num(a.balance) : null, receive);
    }
    history(f);
    f.addEventListener("input", refresh); f.addEventListener("change", refresh); f.addEventListener("pick", refresh);
    f.mlInfo = refresh;
    f.mlInfo();
  }

  /* ---------- forms ---------- */
  function form(root) {
    const f = $("form[data-save]", root); if (!f) return;
    const old = JSON.parse($("#mlOld")?.textContent || "null"), mon = num(f.dataset.mon) || 40, out = k => $$(`[data-out=${k}]`, f);
    const val = k => num(f.elements[k]?.value), put = (k, v) => out(k).forEach(x => x.textContent = v);
    const boxes = {}; let dirty = false;
    function total() {
      const party = $("[data-party]", f)?.item, bal = num(party?.balance);
      if (f.dataset.kind === "production") {
        const a = boxes.inputs.kg(), b = boxes.outputs.kg(), cost = boxes.inputs.money(), made = boxes.outputs.money(), profit = r2(made - cost - val("extra_cost"));
        put("in", kg(a) + " " + T("kg")); put("out", kg(b) + " " + T("kg")); put("left", a ? `${kg(a - b)} ${T("kg")} (${((a - b) / a * 100).toFixed(1)}%)` : "0 " + T("kg"));
        put("made", fmt(made)); put("cost", fmt(cost)); const any = boxes.outputs.all().length > 0; put("profit", any ? fmt(profit) : "—");
        out("left").forEach(x => x.classList.toggle("bad", b > a));
        const short = boxes.inputs.all().length > 0 && boxes.outputs.all().length > 0 && profit <= 0;
        out("profit").forEach(x => { x.classList.toggle("bad", any && (profit < 0 || short)); x.classList.toggle("good", any && profit > 0); });
        $("[data-warn]", f).hidden = !short; $("button[type=submit]", f).disabled = short; return;
      }
      const goods = boxes.lines ? boxes.lines.money() : 0, sum = r2(goods - val("discount") + val("transport") + val("loading")), memo = !!f.elements.paid, walkIn = memo && (f.elements.mode ? f.elements.mode.value === "cash" : !f.elements.party.value), paid = memo ? (walkIn ? sum : val("paid")) : 0;
      put("before", party ? due(bal) : "—");
      put("goods", fmt(goods)); put("total", fmt(sum)); put("left", fmt(r2(sum - paid))); put("weight", boxes.lines && boxes.lines.kg() ? kg(boxes.lines.kg()) + " " + T("kg") + ", " + kg(boxes.lines.kg() / mon) + " " + T("mon") : "");
      if (!memo) return;
      if ($("[data-cart]", f)) {
        const cash = f.elements.mode.value === "cash", sign = f.dataset.kind === "sale" ? 1 : -1;
        put("before", !cash && party?.balance !== undefined ? due(bal) : "—"); put("left", !cash && party?.balance !== undefined ? due(r2(bal + sign * (sum - paid))) : fmt(r2(sum - paid)));
      }
      f.elements.paid.disabled = walkIn; f.elements.paid.placeholder = walkIn ? fmt(sum) : "0";
      put("after", party ? `${T("After this memo")}: ${due(r2(bal + (f.dataset.kind === "sale" ? 1 : -1) * (sum - paid)))}` : walkIn && sum ? T("Cash memo: full payment") : "");
    }
    const changed = e => { if (!["side_pick", "what"].includes(e?.target?.name)) dirty = true; if ($("[data-cart]", f) && num($("[data-pct]", f).value)) f.elements.discount.value = r2(boxes.lines.money() * num($("[data-pct]", f).value) / 100); total(); };
    window.mlUnsaved = () => dirty && f.isConnected; window.mlForget = () => { dirty = false; };
    $$("[data-pick]", f).forEach(b => { if (!b.closest("template")) pick(b); });
    $$("[data-lines]", f).forEach(b => boxes[b.dataset.lines] = lines(b, mon, changed));
    if ($("[data-prod]", f)) Object.assign(boxes, prod(f, mon, changed));
    if ($("[data-cart]", f)) {
      boxes.lines = cart(f, mon, changed); memoParty(f);
      const pct = $("[data-pct]", f);
      f.addEventListener("input", ev => { if (ev.target === f.elements.discount) pct.value = ""; else if (num(pct.value)) f.elements.discount.value = r2(boxes.lines.money() * num(pct.value) / 100); total(); });
    }
    if (f.hasAttribute("data-cash")) { if (old) f.dataset.editing = 1; cashForm(f); }
    if (old) {
      for (const [k, v] of Object.entries(old)) { const e = f.elements[k]; if (e && typeof v === "string" && k !== "lines") { if (e.length && e[0]?.type === "radio") e.value = v; else e.value = /^-?\d+\.\d+$/.test(v) ? +v : v; } }
      const p = $("[data-party]", f), o = $("[data-other]", f);
      if (p && old.party) p.set({ id: old.party, text: old.party_text, balance: old.party_balance }); else if (p && old.party_text) p.set({ id: "", text: old.party_text }); if (o && old.other) o.set({ id: old.other, text: old.other_text });
      f.mlInfo?.();
      if (boxes.inputs) old.lines.forEach(l => boxes[l.side === "out" ? "inputs" : "outputs"].add(l)); else if (boxes.lines) old.lines.forEach(l => boxes.lines.add(l));
    } else Object.values(boxes).forEach(b => b.add());
    f.addEventListener("input", changed); f.addEventListener("change", changed); f.addEventListener("pick", changed); total(); dirty = false;
    window.onbeforeunload = () => { if (dirty && f.isConnected) { loading(false); return ""; } };
    f.addEventListener("submit", async e => {
      e.preventDefault(); e.stopPropagation();
      const wait = f.mlCheck?.() || boxes.lines?.waiting?.() || boxes.inputs?.waiting?.(); if (wait) return toast(T(wait), true);
      const buttons = $$("button", f), print = e.submitter?.dataset.print; if (f.busy) return;
      const prefix = $("[data-prefix]", f)?.textContent || "";
      if (prefix && !f.elements.dryer_no.value.trim()) { toast(T("Enter the dryer number."), true); return f.elements.dryer_no.focus(); }
      const d = { token: f.dataset.token }; if (old) Object.assign(d, { id: old.id, revision: old.revision });
      new FormData(f).forEach((v, k) => { if (k !== "csrfmiddlewaretoken" && k !== "side_pick" && k !== "what") d[k] = v; }); for (const [k, b] of Object.entries(boxes)) d[k] = b.read();
      if (prefix) d.dryer_no = prefix + d.dryer_no.trim();
      const url = f.elements.cash_kind ? f.dataset.save.replace(/[^/]+\/$/, f.elements.cash_kind.value + "/") : f.dataset.save;
      if (f.elements.cash_kind?.value !== "transfer") delete d.direction;
      const go = async extra => {
        f.busy = true; buttons.forEach(b => b.disabled = true); loading(true, "Saving");
        const paper = print ? window.open("", "_blank") : null;   // opened now, or the browser blocks it later
        try {
          const a = await send(url, { ...d, ...extra }); dirty = false; sessionStorage.mlSaid = a.message;
          if (paper) paper.location = a.print;
          location.href = f.dataset.next === "stay" ? location.pathname + "?kind=" + f.elements.cash_kind.value : f.dataset.next === "list" ? f.dataset.list : f.dataset.next === "same" ? location.pathname : a.url;
        }
        catch (err) { paper?.close(); loading(false); f.busy = false; buttons.forEach(b => b.disabled = false);
          if (err.ask && f.dataset.manage && confirm(err.message + "\n\n" + T("Save anyway and keep the difference as production profit or loss?"))) return go({ accept_difference: true });
          toast(err.message, true); }
      };
      go();
    });
  }
  function rates(root) {
    $$("form[data-rates]", root).forEach(f => {
      const mon = num(f.dataset.mon), show = () => $("[data-out=sum]", f).textContent = fmt($$("[data-kg]", f).reduce((s, i) => s + r2(num(i.dataset.kg) * num(i.value) / mon), 0));
      f.addEventListener("input", show);
      f.addEventListener("submit", async e => { e.preventDefault(); e.stopPropagation(); const b = $("button", f); if (b.disabled) return; b.disabled = true; loading(true, "Saving");
        const d = { token: f.dataset.token, purchase: f.dataset.purchase, rates: {} }; $$("[data-kg]", f).forEach(i => d.rates[i.name] = i.value);
        try { const a = await send(f.dataset.rates, d); sessionStorage.mlSaid = a.message; location.reload(); } catch (err) { loading(false); b.disabled = false; toast(err.message, true); } });
    });
  }
  function simple(root) {
    $$("form[data-simple]", root).forEach(f => f.addEventListener("submit", async e => {
      e.preventDefault(); e.stopPropagation(); if (f.dataset.ask && !confirm(f.dataset.ask)) return;
      const b = $("button[type=submit]", f); if (b.disabled) return; b.disabled = true; loading(true, "Saving");
      try { const a = await send(f.action, new FormData(f)); sessionStorage.mlSaid = a.message; a.url ? location.href = a.url : location.reload(); } catch (err) { loading(false); b.disabled = false; toast(err.message, true); }
    }));
  }
  function more(root) {
    const b = $("[data-more]", root); if (!b) return;
    const load = async () => { if (b.disabled) return; b.disabled = true; b.textContent = T("Loading");
      try { const u = new URL(location.href); u.searchParams.set("after", b.dataset.more); u.searchParams.set("part", 1); const h = await (await fetch(u)).text(), t = el("template"); t.innerHTML = h;
        const next = $("[data-next]", t.content)?.dataset.next; $("[data-next]", t.content)?.remove(); $("tbody[data-rows]", root).append(t.content); if (next) { b.dataset.more = next; b.disabled = false; b.textContent = T("Load more"); } else b.remove(); } catch (e) { b.disabled = false; b.textContent = T("Try again"); } };
    b.onclick = load; new IntersectionObserver(e => e[0].isIntersecting && b.isConnected && load(), { rootMargin: "300px" }).observe(b);
  }
  function small(root) {
    $(".ml-tabs-phone", root)?.addEventListener("change", e => { loading(true); location.href = e.target.value; });
    $$("[data-go]", root).forEach(i => i.addEventListener("change", () => { if (i.value) { loading(true); i.form.submit(); } }));
    const f = $("form[data-save]", root); if (!f) return;
    $$("[name=side_pick]", f).forEach(r => r.addEventListener("change", () => {
      const go = () => { loading(true); location.href = r.value; };
      if (!unsaved()) return go();
      askLeave(go, () => { const here = $$("[name=side_pick]", f).find(x => x.defaultChecked); if (here) here.checked = true; });
    }));
  }
  function start() {
    const root = $(".ml"); if (!root || root.ready) return; root.ready = true; loading(false);
    if (sessionStorage.mlSaid) { toast(sessionStorage.mlSaid); delete sessionStorage.mlSaid; }
    form(root); rates(root); simple(root); more(root); small(root); $$(".rp-form .ml-pick", root).forEach(b => pick(b));
  }
  if (!window.millReady) {
    window.millReady = true;
    dropdowns();
    document.addEventListener("click", e => { const a = e.target.closest("a[href]"); if (!a || !$(".ml") || e.defaultPrevented || e.ctrlKey || e.metaKey || e.shiftKey || a.target || a.origin !== location.origin || a.getAttribute("href").startsWith("#")) return; loading(true); });
    document.addEventListener("submit", e => { if ($(".ml")?.contains(e.target) && !e.defaultPrevented) loading(true); });
    window.addEventListener("pageshow", () => loading(false)); document.addEventListener("htmx:afterSettle", start);
  }
  start();
})();
