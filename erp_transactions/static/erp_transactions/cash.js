/* T01 — Company-scoped Cash/Transfer drafts. No financial posting.
   Small DOM-only implementation: debounced filters, cursor-safe infinite load,
   tenant-scoped account search, optimistic draft editing and accessible dialogs.
*/
(() => {
  "use strict";
  const root = document.getElementById("txApp");
  if (!root) return;
  const $ = (id) => root.querySelector(`#${id}`);
  const cfg = {
    list: root.dataset.list, lookup: root.dataset.lookup,
    save: root.dataset.save, detail: root.dataset.detailTemplate,
    void: root.dataset.voidTemplate,
    canCreate: root.dataset.canCreate === "1",
    canEdit: root.dataset.canEdit === "1",
    canVoid: root.dataset.canVoid === "1"
  };
  const state = {
    items: [], seen: new Set(), page: 1, loading: false, hasMore: true,
    generation: 0, controller: null, observer: null, pendingVoid: null
  };
  const elements = {
    rows: $("txRows"), cards: $("txCards"), skeleton: $("txSkeleton"),
    empty: $("txEmpty"), error: $("txError"), end: $("txEnd"),
    load: $("txLoadMore"), more: $("txMoreLoading"), count: $("txCount"),
    dialog: $("txDialog"), form: $("txForm"), voidDialog: $("txVoidDialog"),
    toast: $("txToast"), submit: $("txSave")
  };
  const csrf = root.querySelector("input[name='csrfmiddlewaretoken']")?.value || "";
  let toastTimer = 0;
  const encode = (value) => String(value ?? "").replace(/[&<>"']/g, (c) => ({
    "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;"
  })[c]);
  const money = (value) => "৳ " + Number(value || 0).toLocaleString("en-BD", {
    minimumFractionDigits: 2, maximumFractionDigits: 2
  });
  const pathFor = (template, id) => template.replace("999999999", encode(id));
  function notice(message, isError = false) {
    clearTimeout(toastTimer);
    elements.toast.textContent = message;
    elements.toast.style.background = isError ? "#842d46" : "#18274c";
    elements.toast.hidden = false;
    toastTimer = window.setTimeout(() => { elements.toast.hidden = true; }, 4100);
  }
  function dateToday() {
    const now = new Date();
    return [now.getFullYear(), String(now.getMonth() + 1).padStart(2, "0"),
      String(now.getDate()).padStart(2, "0")].join("-");
  }
  async function api(url, options = {}) {
    const response = await fetch(url, { credentials: "same-origin", ...options });
    const type = response.headers.get("content-type") || "";
    const json = type.includes("application/json") ? await response.json() : {};
    if (!response.ok || json.success === false) {
      const error = new Error(json.message || `Request failed (${response.status}).`);
      error.details = json.errors || null;
      throw error;
    }
    return json;
  }
  const badge = (text, variant) => `<span class="tx-pill tx-pill-${variant}">${encode(text)}</span>`;
  function actions(item, mobile = false) {
    const valid = item.status === "DRAFT";
    const style = mobile ? "tx-mobile-action" : "tx-row-action";
    const make = (action, title, symbol, extra = "") => `<button type="button" class="${style} ${extra}" data-action="${action}" data-id="${item.id}" title="${title}" aria-label="${title} ${encode(item.reference)}">${symbol}</button>`;
    return `<div class="${mobile ? "tx-card-actions" : "tx-actions"}">
      ${make("view", "View", mobile ? "View" : "◎")}
      ${valid && cfg.canEdit ? make("edit", "Edit", mobile ? "Edit" : "✎") : ""}
      ${valid && cfg.canVoid ? make("void", "Void", mobile ? "Void" : "×", "tx-row-action-void") : ""}
    </div>`;
  }
  function statusBadge(item) {
    return badge(item.status === "DRAFT" ? "Draft" : "Voided", item.status === "DRAFT" ? "draft" : "void");
  }
  function typeBadge(item) {
    return badge(item.entry_type === "TRANSFER" ? "Transfer" : item.direction === "PAYMENT" ? "Payment" : "Receive",
      item.entry_type === "TRANSFER" ? "transfer" : item.direction === "PAYMENT" ? "payment" : "receive");
  }
  function accountMarkup(item) {
    const to = item.transfer_account_name ? `<small>→ ${encode(item.transfer_account_name)}</small>` : "";
    return `<div class="tx-account-cell"><span>${encode(item.account_name)}</span>${to}</div>`;
  }
  function rowMarkup(item) {
    return `<tr><td class="tx-ref">${encode(item.reference)}</td><td>${encode(item.transaction_date)}</td>
      <td>${typeBadge(item)}</td><td>${accountMarkup(item)}</td><td class="tx-amount">${money(item.amount)}</td>
      <td>${statusBadge(item)}</td><td>${actions(item)}</td></tr>`;
  }
  function cardMarkup(item) {
    const field = (label, value) => `<div class="tx-card-field"><small>${encode(label)}</small><span>${value}</span></div>`;
    return `<article class="tx-record-card"><div class="tx-card-head"><strong>${encode(item.reference)}</strong>${statusBadge(item)}</div>
      <div class="tx-card-details">
        ${field("Date", encode(item.transaction_date))}
        ${field("Type", typeBadge(item))}
        ${field("Account", encode(item.account_name))}
        ${field("Destination", encode(item.transfer_account_name || "—"))}
        ${field("Amount", `<b>${money(item.amount)}</b>`)}
        ${field("Direction", encode(item.direction))}
        ${field("Description", encode(item.description || "—"))}
        ${field("Created by", encode(item.created_by_username || "—"))}
        ${field("Last edited by", encode(item.updated_by_username || "—"))}
      </div>${actions(item, true)}</article>`;
  }
  function display() {
    elements.rows.innerHTML = state.items.map(rowMarkup).join("");
    elements.cards.innerHTML = state.items.map(cardMarkup).join("");
    elements.empty.hidden = state.items.length !== 0 || state.loading;
    elements.end.hidden = state.items.length === 0 || state.hasMore;
    elements.load.hidden = !state.hasMore || state.loading || state.items.length === 0;
  }
  function queryString() {
    const q = new URLSearchParams({
      page: String(state.page), q: $("txSearch").value.trim(),
      status: $("txStatus").value, entry_type: $("txType").value,
      sort: $("txSort").value
    });
    if ($("txFrom").value) q.set("from", $("txFrom").value);
    if ($("txTo").value) q.set("to", $("txTo").value);
    return q.toString();
  }
  function renderStats(stats) {
    $("txDraftCount").textContent = Number(stats.draft_count).toLocaleString("en-BD");
    $("txReceiveTotal").textContent = money(stats.receives);
    $("txPaymentTotal").textContent = money(stats.payments);
    $("txTransferTotal").textContent = money(stats.transfers);
  }
  async function fetchNext() {
    if (state.loading || !state.hasMore) return;
    state.loading = true;
    const generation = state.generation;
    const controller = new AbortController();
    state.controller = controller;
    elements.error.hidden = true;
    elements.empty.hidden = true;
    elements.skeleton.hidden = state.items.length > 0;
    elements.more.hidden = state.items.length === 0;
    elements.load.hidden = true;
    try {
      const separator = cfg.list.includes("?") ? "&" : "?";
      const payload = await api(`${cfg.list}${separator}${queryString()}`, {signal: controller.signal});
      if (generation !== state.generation) return;
      for (const item of payload.items) {
        if (!state.seen.has(item.id)) {
          state.items.push(item);
          state.seen.add(item.id);
        }
      }
      state.page = Number(payload.page || state.page) + 1;
      state.hasMore = !!payload.has_more;
      elements.count.textContent = `${payload.total} matching entries`;
      renderStats(payload.summary);
    } catch (error) {
      if (generation !== state.generation || error.name === "AbortError") return;
      elements.error.hidden = false;
      $("txErrorMessage").textContent = error.message || "Unable to load transactions.";
      state.hasMore = true;
    } finally {
      if (generation === state.generation) {
        state.loading = false;
        elements.skeleton.hidden = true;
        elements.more.hidden = true;
        display();
        if (!elements.error.hidden) elements.empty.hidden = true;
      }
    }
  }
  function reset() {
    state.generation += 1;
    state.controller?.abort();
    state.controller = null;
    state.items = [];
    state.seen.clear();
    state.page = 1;
    state.hasMore = true;
    state.loading = false;
    elements.rows.innerHTML = "";
    elements.cards.innerHTML = "";
    elements.count.textContent = "Loading…";
    elements.empty.hidden = true;
    elements.end.hidden = true;
    elements.error.hidden = true;
    fetchNext();
  }
  let searchTimer;
  $("txSearch").addEventListener("input", () => {
    clearTimeout(searchTimer);
    searchTimer = window.setTimeout(reset, 280);
  });
  for (const id of ["txStatus", "txType", "txSort", "txFrom", "txTo"]) $(id).addEventListener("change", reset);
  $("txClear").addEventListener("click", () => {
    $("txSearch").value = ""; $("txType").value = "all";
    $("txStatus").value = "all"; $("txSort").value = "newest";
    $("txFrom").value = ""; $("txTo").value = "";
    reset();
  });
  $("txRefresh").addEventListener("click", reset);
  $("txRetry").addEventListener("click", fetchNext);
  elements.load.addEventListener("click", fetchNext);
  if ("IntersectionObserver" in window) {
    state.observer = new IntersectionObserver((entries) => {
      if (entries.some((entry) => entry.isIntersecting) && !state.loading && state.items.length && state.hasMore && elements.error.hidden) fetchNext();
    }, { rootMargin: "420px 0px" });
    state.observer.observe($("txSentinel"));
  }

  function picker({ hidden, input, list }) {
    const idEl = $(hidden), inputEl = $(input), menuEl = $(list);
    let timer = null, request = null, items = [], active = -1, seq = 0;
    function close() { menuEl.hidden = true; inputEl.setAttribute("aria-expanded", "false"); }
    function select(item) {
      idEl.value = item.id;
      inputEl.value = item.name + (item.number ? ` (${item.number})` : "");
      close();
    }
    function set(item) {
      if (item && item.id) select(item);
      else { idEl.value = ""; inputEl.value = ""; close(); }
    }
    function updateMenu() {
      if (!items.length) {
        menuEl.innerHTML = `<div class="tx-option-empty">No matching company accounts</div>`;
      } else {
        menuEl.innerHTML = items.map((item, index) => `<button type="button" class="tx-option" role="option" aria-selected="${index === active}" data-index="${index}">${encode(item.name)}<small>${encode(item.number || "Account record")}</small></button>`).join("");
      }
      menuEl.hidden = false;
      inputEl.setAttribute("aria-expanded", "true");
    }
    async function search() {
      seq += 1;
      const now = seq;
      request?.abort();
      request = new AbortController();
      const q = new URLSearchParams({q: inputEl.value.trim()});
      try {
        const payload = await api(`${cfg.lookup}?${q}`, {signal: request.signal});
        if (now !== seq || !elements.dialog.open || inputEl.disabled) return;
        items = payload.items;
        active = -1;
        updateMenu();
      } catch (error) {
        if (error.name !== "AbortError") notice("Account search failed. Please retry.", true);
      }
    }
    inputEl.addEventListener("input", () => {
      idEl.value = "";
      clearTimeout(timer);
      timer = window.setTimeout(search, 260);
    });
    inputEl.addEventListener("focus", () => {
      if (inputEl.disabled) return;
      clearTimeout(timer);
      timer = window.setTimeout(search, 130);
    });
    inputEl.addEventListener("keydown", (event) => {
      if (event.key === "Escape") {close();return;}
      if (event.key === "ArrowDown" || event.key === "ArrowUp") {
        if (menuEl.hidden || !items.length) return;
        event.preventDefault();
        active = Math.min(items.length - 1, Math.max(0, active + (event.key === "ArrowDown" ? 1 : -1)));
        updateMenu();
      }
      if (event.key === "Enter" && !menuEl.hidden && active >= 0 && items[active]) {
        event.preventDefault(); select(items[active]);
      }
    });
    menuEl.addEventListener("click", (event) => {
      const choice = event.target.closest("[data-index]");
      if (!choice) return;
      const item = items[Number(choice.dataset.index)];
      if (item) select(item);
    });
    return {set, close, cancel: () => {clearTimeout(timer);request?.abort();seq += 1;close();}};
  }
  const originPicker = picker({ hidden: "txAccount", input: "txAccountSearch", list: "txAccountOptions" });
  const destinationPicker = picker({ hidden: "txDestination", input: "txDestinationSearch", list: "txDestinationOptions" });
  root.addEventListener("pointerdown", (event) => {
    if (!event.target.closest('[data-picker="account"]')) originPicker.close();
    if (!event.target.closest('[data-picker="transfer_account"]')) destinationPicker.close();
  });
  function toggleType() {
    const transfer = $("txEntryType").value === "TRANSFER";
    $("txDirectionWrap").hidden = transfer;
    $("txDestinationWrap").hidden = !transfer;
    if (transfer) $("txDirection").value = "TRANSFER";
    else if ($("txDirection").value === "TRANSFER") $("txDirection").value = "PAYMENT";
  }
  $("txEntryType").addEventListener("change", toggleType);
  function formError(text) {
    $("txFormError").textContent = text;
    $("txFormError").hidden = !text;
  }
  function openEditor(item = null, readonly = false) {
    originPicker.cancel(); destinationPicker.cancel();
    elements.form.reset();
    for (const input of elements.form.querySelectorAll("input,select,textarea,button[type=submit]")) input.disabled = false;
    formError("");
    $("txId").value = item?.id || "";
    $("txVersion").value = item?.version || "";
    $("txDate").value = item?.transaction_date || dateToday();
    $("txEntryType").value = item?.entry_type || "CASH";
    $("txDirection").value = item?.direction || "PAYMENT";
    $("txAmount").value = item?.amount || "";
    $("txDescription").value = item?.description || "";
    originPicker.set(item && {id:item.account, name:item.account_name, number:item.account_number});
    destinationPicker.set(item && {id:item.transfer_account, name:item.transfer_account_name, number:item.transfer_account_number});
    toggleType();
    $("txDialogTitle").textContent = readonly ? "View transaction" : item ? "Edit draft transaction" : "New transaction";
    elements.submit.hidden = readonly;
    if (readonly) {
      for (const input of elements.form.querySelectorAll("input,select,textarea")) input.disabled = true;
    }
    elements.dialog.showModal();
    if (!readonly) $("txDate").focus();
  }
  async function openItem(id, readonly) {
    try {
      const payload = await api(pathFor(cfg.detail, id));
      openEditor(payload.item, readonly || payload.item.status !== "DRAFT");
    } catch (error) { notice(error.message, true); }
  }
  if (cfg.canCreate && $("txNew")) $("txNew").addEventListener("click", () => openEditor());
  root.addEventListener("click", (event) => {
    const button = event.target.closest("[data-action]");
    if (!button) return;
    const action = button.dataset.action, id = Number(button.dataset.id);
    if (!Number.isSafeInteger(id)) return;
    if (action === "view") openItem(id, true);
    if (action === "edit" && cfg.canEdit) openItem(id, false);
    if (action === "void" && cfg.canVoid) {
      const item = state.items.find((row) => row.id === id);
      if (!item || item.status !== "DRAFT") return;
      state.pendingVoid = item;
      $("txVoidReference").textContent = item.reference;
      $("txVoidReason").value = "";
      elements.voidDialog.showModal();
      $("txVoidReason").focus();
    }
  });
  root.querySelectorAll("[data-close]").forEach((button) => {
    button.addEventListener("click", () => $(button.dataset.close)?.close());
  });
  for (const dialog of [elements.dialog, elements.voidDialog]) {
    dialog.addEventListener("click", (event) => {
      if (event.target === dialog) dialog.close();
    });
  }
  elements.dialog.addEventListener("close", () => {originPicker.cancel();destinationPicker.cancel();});
  elements.form.addEventListener("submit", async (event) => {
    event.preventDefault();
    if (!elements.form.reportValidity()) return;
    const transfer = $("txEntryType").value === "TRANSFER";
    if (!$("txAccount").value || (transfer && !$("txDestination").value)) {
      formError("Please select valid company accounts from the search suggestions.");
      return;
    }
    formError("");
    elements.submit.disabled = true;
    elements.submit.textContent = "Saving…";
    try {
      const payload = await api(cfg.save, {
        method: "POST", body: new FormData(elements.form),
        headers: {"X-CSRFToken": csrf}
      });
      elements.dialog.close();
      notice(payload.message);
      reset();
    } catch (error) {
      const details = error.details ? Object.entries(error.details).map(([field, errs]) => `${field}: ${errs.join(", ")}`).join("\n") : "";
      formError(details || error.message);
      if (!error.details) notice(error.message, true);
    } finally {
      elements.submit.disabled = false;
      elements.submit.textContent = "Save draft";
    }
  });
  $("txVoidForm").addEventListener("submit", async (event) => {
    event.preventDefault();
    if (!$("txVoidForm").reportValidity() || !state.pendingVoid) return;
    const button = $("txVoidSubmit");
    button.disabled = true;
    button.textContent = "Voiding…";
    const data = new FormData($("txVoidForm"));
    data.append("version", String(state.pendingVoid.version));
    try {
      const payload = await api(pathFor(cfg.void, state.pendingVoid.id), {
        method: "POST", body: data, headers: {"X-CSRFToken": csrf}
      });
      elements.voidDialog.close();
      state.pendingVoid = null;
      notice(payload.message);
      reset();
    } catch (error) { notice(error.message, true); }
    finally {button.disabled = false;button.textContent = "Void draft";}
  });
  reset();
})();
