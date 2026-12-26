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
      rows.forEach(item => { const b = el("button", "", item.text); b.type = "button"; b.tabIndex = -1; b.append(el("small", "", item.sub));
        b.onmousedown = e => { e.preventDefault(); choose(item); }; list.append(b); });
      const f = box.closest("form"), name = id.value ? "" : text.value.trim();
      if (box.hasAttribute("data-party") && f?.dataset.addParty && (f.mlNew || (f.elements.mode?.value !== "cash" && name)) && !rows.some(r => r.text.toLowerCase() === name.toLowerCase())) {
        const b = el("button", "new", name ? `+ ${T("Add new")}: ${name}` : `+ ${T("Add new")}`); b.type = "button"; b.tabIndex = -1;
        b.onmousedown = async e => { e.preventDefault(); if (f.mlNew) { close(); return f.mlNew(name); } if (b.disabled) return; b.disabled = true; const d = new FormData(); d.set("name", name); d.set("quick", f.dataset.quick);
          try { const a = await send(f.dataset.addParty, d); choose({ id: a.id, text: a.text, balance: "0" }); toast(a.message); } catch (err) { b.disabled = false; toast(err.message, true); } };
        list.append(b);
      }
      text.after(list); text.setAttribute("aria-expanded", "true"); mark(rows.length ? 0 : -1);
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
    let item = null, editing = null, src = "";   // src: the rate box the user typed in; the other two are locked
    const trim = n => n ? +n.toFixed(3) : "";
    const isKg = uom => !uom || /^(kg|kgs|kilogram|কেজি)$/i.test(uom.trim());
    const isBag = uom => !!uom && /^(bag|bags|বস্তা|ব্যাগ)$/i.test(uom.trim());
    const weigh = l => isKg(l.uom) ? num(l.kg) : isBag(l.uom) ? num(l.bags) * num(l.bag_kg) : 0;   // real kg, for mon
    function figure(l) {
      const bags = num(l.bags), units = num(l.kg), w = weigh(l), rate = num(l.rate);
      l.amount = r2(l.rate_per === "bag" ? bags * rate : l.rate_per === "kg" ? units * rate : w * rate / monKg);
      l.per = { bag: l.rate_per === "bag" ? rate : bags && l.amount ? l.amount / bags : 0, mon: l.rate_per === "mon" ? rate : w && l.amount ? l.amount / w * monKg : 0, unit: l.rate_per === "kg" ? rate : units && l.amount ? l.amount / units : 0 };
      return l;
    }
    function current() {
      const used = src && num(e(src).value) ? src : "";
      return figure({ product: hidden.value, product_text: text.value, uom: item?.uom, godown: e("godown").value, bags: e("bags").value, bag_kg: e("bag_kg").value, kg: e("kg").value,
        rate: used ? e(used).value : "", rate_per: used === "bag_rate" ? "bag" : used === "unit_rate" ? "kg" : "mon", note: e("note").value });
    }
    const noSize = () => isBag(item?.uom) && !num(e("bag_kg").value);   // a Bag product with unknown weight has no mon
    function lock() {
      if (noSize()) { e("mon").value = ""; if (src === "mon_rate") src = ""; }
      e("mon").disabled = noSize();
      const l = current(), per = { bag_rate: l.per.bag, mon_rate: l.per.mon, unit_rate: l.per.unit };
      RATES.forEach(k => {
        const x = e(k), other = !!src && k !== src, off = k === "mon_rate" && noSize();
        if (off) x.value = "";
        else if (other) x.value = per[k] ? +per[k].toFixed(2) : "";
        else if (x.disabled) x.value = "";
        x.disabled = other || off;
      });
    }
    function work(from) {
      const bags = num(e("bags").value), size = num(e("bag_kg").value), bag = isBag(item?.uom);
      if (from === "mon") {
        if (!bag) e("kg").value = trim(num(e("mon").value) * monKg);
        else if (size) e("bags").value = e("kg").value = trim(num(e("mon").value) * monKg / size);
      } else if (bag) {   // one unit is one bag
        if (from === "kg") e("bags").value = e("kg").value;
        else if (from === "bags" || from === "bag_kg") e("kg").value = e("bags").value;
      } else if ((from === "bags" || from === "bag_kg") && bags && size) e("kg").value = trim(bags * size);
      if (from !== "mon") e("mon").value = trim(weigh({ uom: item?.uom, kg: e("kg").value, bags: e("bags").value, bag_kg: e("bag_kg").value }) / monKg);
      if (RATES.includes(from)) src = e(from).value.trim() ? from : "";
      lock();
      $("[data-amount]", entry).textContent = fmt(current().amount);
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
      src = ""; editing = null;
      ["bags", "bag_kg", "mon", "kg", "note", ...RATES].forEach(k => e(k).value = "");
      hidden.value = ""; text.value = ""; box.item = null; item = null; unit(); stock(); work(); labels(); draw();
      if (focus) { text.mlQuiet = true; text.focus(); text.mlQuiet = false; }
    }
    function picked(p) {
      item = p; unit(p.uom); stock();
      if (isBag(p.uom)) e("bag_kg").value = p.bag_kg ? +num(p.bag_kg) : ""; else if (p.bag_kg && !e("bag_kg").value) e("bag_kg").value = +num(p.bag_kg);
      if (!src) { if (num(p.bag_rate)) { src = "bag_rate"; e(src).value = +num(p.bag_rate); } else if (num(p.unit_rate)) { src = "unit_rate"; e(src).value = +num(p.unit_rate); } }
      work("bag_kg"); e("bags").focus();
    }
    async function refresh(id) {   // stock of a row that is being edited
      const u = new URL(box.dataset.pick, location.href); u.searchParams.set("id", id);
      try { const p = (await (await fetch(u)).json()).items[0]; if (p && hidden.value === String(id)) { item = p; stock(); } } catch (err) { /* offline */ }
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
        td(tr, show(num(l.bags) && kg(num(l.bags)))); td(tr, show(l.per.bag && fmt(l.per.bag)));
        if (buying) { td(tr, show(w && kg(w / monKg)), "opt"); td(tr, show(w && l.per.mon && fmt(l.per.mon)), "opt"); }
        td(tr, kg(num(l.kg)) + (isKg(l.uom) ? "" : " " + l.uom)); td(tr, show(l.per.unit && fmt(l.per.unit))); td(tr, show(l.amount && fmt(l.amount)));
        const x = el("button", "ml-x", "×"); x.type = "button"; x.title = T("Remove"); td(tr, "", "del").append(x);
        x.onclick = ev => { ev.stopPropagation(); const gone = rows.splice(i, 1)[0]; gone === editing ? clear() : draw(); changed(); };
        tr.onclick = () => { load(l); changed(); };
        body.append(tr);
      });
      if (!rows.length) { const tr = el("tr"), c = td(tr, T("No product added yet."), "none"); c.colSpan = buying ? 10 : 8; body.append(tr); return; }
      const sum = k => rows.reduce((a, l) => a + num(l[k]), 0), tr = el("tr"), weight = rows.reduce((a, l) => a + weigh(l), 0);
      const same = new Set(rows.map(l => isKg(l.uom) ? "kg" : l.uom.trim().toLowerCase())).size === 1;
      td(tr, "", "sl"); td(tr, T("Total"), "nm"); td(tr, show(sum("bags") && kg(sum("bags")))); td(tr, "-");
      if (buying) { td(tr, show(weight && kg(weight / monKg)), "opt"); td(tr, "-", "opt"); }
      td(tr, show(same && kg(sum("kg")))); td(tr, "-"); td(tr, show(sum("amount") && fmt(r2(sum("amount"))))); td(tr, "", "del"); foot.append(tr);
    }
    function load(l) {
      clear(); editing = l; hidden.value = l.product; text.value = l.product_text; item = { uom: l.uom }; unit(l.uom);
      ["godown", "bags", "bag_kg", "kg", "note"].forEach(k => e(k).value = l[k] === undefined ? "" : l[k]);
      if (l.rate !== "") { src = l.rate_per === "bag" ? "bag_rate" : l.rate_per === "kg" ? "unit_rate" : "mon_rate"; e(src).value = l.rate; }
      work("loaded"); labels(); draw(); refresh(l.product);
    }
    function put() {
      const l = current();
      if (!l.product) { toast(T("Choose the product."), true); return text.focus(); }
      if (!l.godown) { toast(T("Choose the godown."), true); return e("godown").focus(); }
      if (num(l.kg) <= 0) { toast(T("Enter the quantity."), true); return e("kg").focus(); }
      if (editing) rows[rows.indexOf(editing)] = l; else rows.push(l);
      clear(true); changed();
    }
    box.dataset.pick = new URL(entry.dataset.products, location.href); pick(box, picked);
    text.addEventListener("input", () => { item = null; stock(); });
    e("godown").addEventListener("change", stock);
    entry.addEventListener("input", ev => work(ev.target.dataset.e));
    entry.addEventListener("keydown", ev => { if (ev.key === "Enter" && ev.target.matches("[data-e]")) { ev.preventDefault(); put(); } });
    $("[data-put]", entry).onclick = put; $("[data-clear]", entry).onclick = () => clear(true);
    draw();
    return { add: data => { if (!data) return; const l = { ...data }; ["bags", "bag_kg", "kg", "rate"].forEach(k => l[k] = l[k] === "" ? "" : +num(l[k])); rows.push(figure(l)); draw(); },
      all: () => rows, kg: () => rows.reduce((a, l) => a + num(l.kg), 0), money: () => r2(rows.reduce((a, l) => a + l.amount, 0)), waiting: () => hidden.value ? (editing ? "Press Update Product or Cancel first." : "Press Add Product first, or Clear it.") : "",
      read: () => rows.map(({ product, godown, bags, bag_kg, kg, rate, rate_per, note }) => ({ product, godown, bags, bag_kg, kg, rate, rate_per, note })) };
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
      if (cash()) {
        if (!text.value.trim()) return void (info.textContent = T("No name selected."));
        return card(text.value, [[T("Contact no."), f.elements.contact.value], [T("Address"), f.elements.address.value]]);
      }
      if (!id) return void (info.textContent = T("No account selected."));
      try {
        const u = new URL(f.dataset.account, location.href); u.searchParams.set("id", id);
        const a = await (await fetch(u)).json();
        if (mine === turn) card(a.name, [...a.rows, [T("Current balance"), due(num(a.balance))]], a.photo);
      } catch (err) { if (mine === turn) info.textContent = T("Try again"); }
    }
    const apply = () => { box.dataset.pick = url + (cash() ? "&cash=1" : ""); };
    $$("[name=mode]", f).forEach(r => r.addEventListener("change", () => {
      apply(); box.set({ id: "", text: "" }); box.item = null; f.elements.contact.value = f.elements.address.value = ""; show();
    }));
    box.addEventListener("pick", ev => {
      const item = ev.detail;
      f.elements.contact.value = cash() && item?.contact || ""; f.elements.address.value = cash() && item?.address || "";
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
    let turn = 0;
    async function refresh() {
      const mine = ++turn;
      if (transfer) {
        const [from, to] = [f.elements.other.value, f.elements.party.value], [a, b] = await Promise.all([account(from), account(to)]);
        if (mine !== turn) return;
        row("from", from, a ? num(a.balance) : null, -1); row("to", to, b ? num(b.balance) : null, 1); return;
      }
      const receive = f.elements.direction.value === "receive", other = f.elements.source.value === "other", sign = receive ? 1 : -1;
      if (!f.dataset.editing) f.elements.cash_kind.value = f.elements.direction.value;
      $$("[data-dir]", f).forEach(x => x.hidden = x.dataset.dir !== f.elements.direction.value);
      $("[data-other]", f).hidden = !other;
      const id = f.elements.party.value, oid = other ? f.elements.other.value : "";
      const [a, o] = await Promise.all([account(id), account(oid)]);
      if (mine !== turn) return;
      const info = $("[data-info]", f); info.textContent = "";
      if (!a) info.append(el("p", "", T("No account selected.")));
      else {
        if (a.photo) { const img = el("img"); img.src = a.photo; img.alt = ""; img.onerror = () => img.remove(); info.append(img); }
        const list = el("dl"); a.rows.forEach(([k, v]) => list.append(el("dt", "", k), el("dd", "", v || "-"))); info.append(el("b", "", a.name), list);
      }
      row("party", id, a ? num(a.balance) : null, -sign);
      const name = $("[data-bal=money] [data-name]", f); name.dataset.cash ||= name.textContent; name.textContent = o ? o.name : name.dataset.cash;
      row("money", other ? oid : cashId, other ? (o ? num(o.balance) : null) : num(f.dataset.cashBalance), sign);
    }
    if (!transfer) {
      $$("[name=source]", f).forEach(r => r.addEventListener("change", () => { if (f.elements.source.value === "cash") $("[data-other]", f).set({ id: "", text: "" }); }));
      f.mlCheck = () => f.elements.source.value === "other" && !f.elements.other.value ? "Choose the account." : "";
    }
    f.addEventListener("input", refresh); f.addEventListener("change", refresh); f.addEventListener("pick", refresh);
    f.mlInfo = () => { if (!transfer && f.elements.other.value) f.elements.source.value = "other"; refresh(); };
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
        const a = boxes.inputs.kg(), b = boxes.outputs.kg(), cost = boxes.inputs.all().reduce((s, r) => s + (r.kg || 0) * num($(".ml-pick", r).item?.rate_kg), 0);
        put("in", kg(a) + " " + T("kg")); put("out", kg(b) + " " + T("kg")); put("left", a ? `${kg(a - b)} ${T("kg")} (${((a - b) / a * 100).toFixed(1)}%)` : "0 " + T("kg")); put("cost", cost ? fmt(cost) : T("From stock")); put("by", fmt(boxes.outputs.money()));
        out("left").forEach(x => x.classList.toggle("bad", b > a));
        const main = boxes.outputs.all().filter(r => !num($("[data-k=rate]", r).value)).reduce((s, r) => s + (r.kg || 0), 0), rest = cost + val("extra_cost") - boxes.outputs.money();
        put("rice", main && cost ? fmt(rest / main * mon) + " / " + T("mon") : main && a ? T("After saving") : "0.00"); return;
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
    const changed = e => { if (e?.target?.name !== "side_pick") dirty = true; if ($("[data-cart]", f) && num($("[data-pct]", f).value)) f.elements.discount.value = r2(boxes.lines.money() * num($("[data-pct]", f).value) / 100); total(); };
    window.mlUnsaved = () => dirty && f.isConnected; window.mlForget = () => { dirty = false; };
    $$("[data-pick]", f).forEach(b => { if (!b.closest("template")) pick(b); });
    $$("[data-lines]", f).forEach(b => boxes[b.dataset.lines] = lines(b, mon, changed));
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
      const wait = f.mlCheck?.() || boxes.lines?.waiting?.(); if (wait) return toast(T(wait), true);
      const buttons = $$("button", f), print = e.submitter?.dataset.print; if (f.busy) return;
      const d = { token: f.dataset.token }; if (old) Object.assign(d, { id: old.id, revision: old.revision });
      new FormData(f).forEach((v, k) => { if (k !== "csrfmiddlewaretoken" && k !== "side_pick" && k !== "what") d[k] = v; }); for (const [k, b] of Object.entries(boxes)) d[k] = b.read();
      const url = f.elements.cash_kind ? f.dataset.save.replace(/[^/]+\/$/, f.elements.cash_kind.value + "/") : f.dataset.save;
      if (f.elements.cash_kind?.value !== "transfer") delete d.direction;
      const go = async extra => {
        f.busy = true; buttons.forEach(b => b.disabled = true); loading(true, "Saving");
        const paper = print ? window.open("", "_blank") : null;   // opened now, or the browser blocks it later
        try {
          const a = await send(url, { ...d, ...extra }); dirty = false; sessionStorage.mlSaid = a.message;
          if (paper) paper.location = a.print;
          location.href = f.dataset.next === "list" ? f.dataset.list : f.dataset.next === "same" ? location.pathname : a.url;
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
    form(root); rates(root); simple(root); more(root); small(root);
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
