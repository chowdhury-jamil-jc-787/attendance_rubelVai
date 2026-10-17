
(() => {
  "use strict";

  /*
   * Company ERP / Master Data UI v4.
   * All writes, permissions, company scoping and audit logging stay server-side.
   * One file handles the independent list and create/edit page templates.
   */
  const root = document.getElementById("riceMasterData");
  if (!root || root.dataset.booted === "1") return;

  const mode = root.dataset.mode;
  const kind = root.dataset.kind;
  const sections = new Set([
    "categories", "products", "sales-rates", "purchase-rates", "godowns", "suppliers"
  ]);
  if (!sections.has(kind) || !["list", "form"].includes(mode)) return;
  root.dataset.booted = "1";

  const $ = (id) => root.querySelector(`#${id}`);
  const apiRoot = root.dataset.root || "";
  const route = (tail = "") => `${apiRoot}${kind}/${tail}`;
  const isRate = kind === "sales-rates" || kind === "purchase-rates";
  const capabilities = {
    create: root.dataset.create === "1",
    edit: root.dataset.edit === "1",
    delete: root.dataset.delete === "1"
  };
  const moneyFields = new Set(["purchase_rate", "sales_rate", "minimum_price"]);
  const booleanFields = new Set(["is_active", "is_bag", "is_card", "is_sale_item", "insert_card"]);
  const columns = {
    categories: [
      ["name", "Category / Item"], ["is_bag", "Bag?"], ["is_card", "Card?"],
      ["product_type", "Product Type"], ["is_sale_item", "Sale Item"],
      ["is_active", "Enabled"], ["description", "Description"],
      ["created_by_username", "Created By"], ["updated_by_username", "Last Edited By"],
      ["created_at", "Entry Date"]
    ],
    products: [
      ["name", "Product / Subitem"], ["code", "Short Name / ID"],
      ["category_label", "Category"], ["unit_label", "Unit"],
      ["secondary_unit", "Secondary Unit"], ["units_per_bag", "Unit / Bag"],
      ["units_per_mon", "Unit / Mon"], ["kg_weight", "Kg Weight"],
      ["bag_size", "Bag Size"], ["minimum_price", "Minimum Price"],
      ["alert_quantity", "Alert Qty"], ["unit_project_name", "Unit / Project"],
      ["empty_bag_product_label", "Empty Bag"], ["insert_card", "Insert Card"],
      ["purchase_rate", "Purchase Rate"], ["sales_rate", "Sales Rate"],
      ["is_active", "Enabled"], ["created_by_username", "Created By"],
      ["updated_by_username", "Last Edited By"], ["created_at", "Entry Date"]
    ],
    "sales-rates": [
      ["name", "Product / Subitem"], ["code", "Short Name"],
      ["category_label", "Category"], ["unit_label", "Unit"],
      ["sales_rate", "Piece Rate"], ["created_by_username", "Created By"],
      ["updated_by_username", "Last Edited By"], ["created_at", "Entry Date"]
    ],
    "purchase-rates": [
      ["name", "Product / Subitem"], ["code", "Short Name"],
      ["category_label", "Category"], ["unit_label", "Unit"],
      ["purchase_rate", "Piece / Kg / Box"], ["created_by_username", "Created By"],
      ["updated_by_username", "Last Edited By"], ["created_at", "Entry Date"]
    ],
    godowns: [
      ["number", "Godown No."], ["name", "Godown Name"],
      ["address", "Address"], ["incharge", "Incharge"],
      ["is_active", "Enabled"], ["created_by_username", "Created By"],
      ["updated_by_username", "Last Edited By"], ["created_at", "Entry Date"]
    ],
    suppliers: [
      ["name", "Supplier Name"], ["phone", "Phone"],
      ["email", "Email"], ["address", "Address"], ["is_active", "Enabled"],
      ["created_by_username", "Created By"], ["updated_by_username", "Last Edited By"],
      ["created_at", "Entry Date"]
    ]
  };
  const headings = {
    categories: ["Category / Item", "Product Type", "Status", "Created By"],
    products: ["Product / ID", "Category / Unit", "Current Rates", "Status", "Created By"],
    "sales-rates": ["Product / ID", "Category", "Unit", "Sales Rate", "Created By"],
    "purchase-rates": ["Product / ID", "Category", "Unit", "Purchase Rate", "Created By"],
    godowns: ["Godown", "Location", "Incharge", "Status", "Created By"],
    suppliers: ["Supplier", "Contact", "Status", "Created By"]
  };
  const svg = {
    view: '<svg viewBox="0 0 24 24" aria-hidden="true"><path d="M2 12s3.7-7 10-7 10 7 10 7-3.7 7-10 7S2 12 2 12Z"/><circle cx="12" cy="12" r="3"/></svg>',
    edit: '<svg viewBox="0 0 24 24" aria-hidden="true"><path d="M4 20h5L20 9l-5-5L4 15v5Zm9-14 5 5"/></svg>',
    delete: '<svg viewBox="0 0 24 24" aria-hidden="true"><path d="M4 7h16M9 7V4h6v3m-9 0 .8 13h10.4L18 7M10 11v6m4-6v6"/></svg>',
    chevron: '<svg viewBox="0 0 24 24" aria-hidden="true"><path d="m6 9 6 6 6-6"/></svg>'
  };
  const esc = (value) => String(value ?? "").replace(/[&<>"']/g, (c) => ({
    "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;"
  })[c]);
  const show = (node, yes) => { if (node) node.hidden = !yes; };
  const csrf = () => root.querySelector('input[name="csrfmiddlewaretoken"]')?.value || "";
  const preferReduced = window.matchMedia?.("(prefers-reduced-motion: reduce)").matches || false;

  const state = {
    query: "", status: "all", sort: "name", page: 1, hasMore: true,
    fetching: false, generation: 0, request: null, rows: new Map(), observer: null,
    searchTimer: 0, toastTimer: 0, toastNode: null, tooltipTrigger: null,
    dropdown: null, deleting: null, lastFocused: null, savedOverflow: "",
    hints: {
      open: false, busy: false, generation: 0, controller: null,
      query: "", page: 1, more: true, items: new Map(), index: -1, timer: 0
    },
    audit: {
      page: 1, hasMore: true, busy: false, generation: 0,
      controller: null, seen: new Set()
    }
  };

  function dateOnly(value) {
    if (!value) return "—";
    const date = new Date(value);
    return Number.isNaN(date.getTime()) ? "—" : date.toLocaleDateString(undefined, {
      year: "numeric", month: "short", day: "2-digit"
    });
  }

  function dateAndTime(value) {
    const date = value ? new Date(value) : null;
    if (!date || Number.isNaN(date.getTime())) return { day: "—", clock: "" };
    return {
      day: date.toLocaleDateString(undefined, {
        year: "numeric", month: "short", day: "2-digit"
      }),
      clock: date.toLocaleTimeString(undefined, {
        hour: "2-digit", minute: "2-digit"
      })
    };
  }

  function fieldValue(item, key) {
    if (booleanFields.has(key)) return item[key] ? "Yes" : "No";
    if (key === "product_type") return item[key] === "sub" ? "Sub Product" : "Main Product";
    if (key === "created_at") return dateOnly(item[key]);
    const value = item[key];
    if (value === "" || value === null || value === undefined) return "—";
    if (moneyFields.has(key)) {
      const num = Number(value);
      return Number.isFinite(num) ? num.toFixed(2) : "—";
    }
    return String(value);
  }

  async function json(url, options = {}) {
    const method = (options.method || "GET").toUpperCase();
    const response = await fetch(url, {
      ...options,
      credentials: "same-origin",
      headers: {
        "X-Requested-With": "XMLHttpRequest",
        ...(method === "POST" ? { "X-CSRFToken": csrf() } : {}),
        ...(options.headers || {})
      }
    });

    let payload;
    try {
      payload = await response.json();
    } catch {
      throw new Error(`Invalid response from server (${response.status}).`);
    }

    if (!response.ok || !payload.success) {
      let message = payload.message || `Request failed (${response.status}).`;
      if (payload.errors) {
        const explanation = Object.entries(payload.errors).map(([field, errors]) => {
          const entries = Array.isArray(errors) ? errors : [errors];
          return `${field}: ${entries.map((item) =>
            item?.message || String(item)
          ).join(", ")}`;
        }).join("\n");
        if (explanation) message += "\n" + explanation;
      }
      const error = new Error(message);
      error.status = response.status;
      throw error;
    }
    return payload;
  }

  // Success/error messages
  function toast(message, error = false) {
    const box = $("rmdToast");
    if (!box) return;
    clearTimeout(state.toastTimer);

    const title = document.createElement("strong");
    title.textContent = error ? "Action failed" : "Success";

    const body = document.createElement("span");
    body.textContent = message;

    const symbol = document.createElement("span");
    symbol.className = "rmd-toast-symbol";
    symbol.textContent = error ? "!" : "✓";
    symbol.setAttribute("aria-hidden", "true");

    const content = document.createElement("span");
    content.className = "rmd-toast-copy";
    content.append(title, body);

    const close = document.createElement("button");
    close.type = "button";
    close.className = "rmd-toast-close";
    close.setAttribute("aria-label", "Dismiss message");
    close.textContent = "×";
    close.addEventListener("click", () => show(box, false));

    box.replaceChildren(symbol, content, close);
    box.classList.toggle("is-error", error);
    box.setAttribute("role", error ? "alert" : "status");
    show(box, true);
    state.toastTimer = window.setTimeout(
      () => show(box, false),
      error ? 6300 : 4300
    );
  }

  // Floating tooltips avoid clipping in table cells.
  const tip = document.createElement("div");
  tip.className = "rmd-global-tooltip";
  tip.id = "rmdGlobalTooltip";
  tip.setAttribute("role", "tooltip");
  tip.hidden = true;
  document.body.append(tip);

  function positionTip() {
    const trigger = state.tooltipTrigger;
    if (!trigger || tip.hidden || !trigger.isConnected) return;
    const rect = trigger.getBoundingClientRect();
    const tipRect = tip.getBoundingClientRect();
    const left = Math.min(
      window.innerWidth - tipRect.width - 8,
      Math.max(8, rect.left + rect.width / 2 - tipRect.width / 2)
    );
    const top = rect.top >= tipRect.height + 13
      ? rect.top - tipRect.height - 9
      : rect.bottom + 9;
    tip.style.left = `${Math.round(left)}px`;
    tip.style.top = `${Math.round(top)}px`;
  }

  function hideTip() {
    state.tooltipTrigger = null;
    tip.hidden = true;
  }

  function showTip(trigger) {
    const label = trigger?.dataset.rmdTip;
    if (!label) return;
    state.tooltipTrigger = trigger;
    tip.textContent = label;
    tip.hidden = false;
    positionTip();
  }

  root.addEventListener("pointerover", (event) => {
    const button = event.target.closest("[data-rmd-tip]");
    if (button && root.contains(button) && button !== state.tooltipTrigger) {
      showTip(button);
    }
  });

  root.addEventListener("pointerout", (event) => {
    if (
      state.tooltipTrigger &&
      !state.tooltipTrigger.contains(event.relatedTarget)
    ) hideTip();
  });

  root.addEventListener("focusin", (event) => {
    const button = event.target.closest("[data-rmd-tip]");
    if (button && root.contains(button)) showTip(button);
  });

  root.addEventListener("focusout", (event) => {
    if (state.tooltipTrigger === event.target) hideTip();
  });

  window.addEventListener("scroll", positionTip, {
    passive: true,
    capture: true
  });
  window.addEventListener("resize", positionTip, { passive: true });

  // Custom dropdowns retain real <select> values for Django.
  function enhanceSelect(select, index) {
    if (select.dataset.enhanced === "1") return;
    select.dataset.enhanced = "1";

    const shell = document.createElement("div");
    shell.className = "rmd-select";
    select.before(shell);
    shell.append(select);
    select.classList.add("rmd-native-select");
    select.tabIndex = -1;
    select.setAttribute("aria-hidden", "true");

    const button = document.createElement("button");
    button.type = "button";
    button.className = "rmd-select-button";
    button.setAttribute("role", "combobox");
    button.setAttribute("aria-haspopup", "listbox");
    button.setAttribute("aria-expanded", "false");

    const listId = `rmdSelectList${index}`;
    button.setAttribute("aria-controls", listId);

    const text = document.createElement("span");
    text.className = "rmd-select-caption";
    const arrow = document.createElement("span");
    arrow.innerHTML = svg.chevron;
    button.append(text, arrow);
    shell.append(button);

    const panel = document.createElement("div");
    panel.className = "rmd-select-panel";
    panel.hidden = true;
    let search = null;

    if (select.dataset.rmdSearchable !== "false") {
      search = document.createElement("input");
      search.type = "search";
      search.className = "rmd-select-search";
      search.placeholder = "Search options...";
      search.setAttribute("aria-label", "Filter options");
      search.autocomplete = "off";
      panel.append(search);
    }

    const choices = document.createElement("div");
    choices.className = "rmd-select-options";
    choices.id = listId;
    choices.setAttribute("role", "listbox");
    panel.append(choices);
    shell.append(panel);

    let highlighted = 0;

    function options() {
      return [...choices.querySelectorAll('[role="option"]')];
    }

    function updateCaption() {
      text.textContent =
        select.selectedOptions[0]?.textContent?.trim() || "Select";
      text.title = text.textContent;
      button.disabled = select.disabled;
      button.setAttribute(
        "aria-invalid",
        String(select.required && !select.value)
      );
    }

    function close(focus = false) {
      show(panel, false);
      button.setAttribute("aria-expanded", "false");
      if (state.dropdown === shell) state.dropdown = null;
      if (focus) button.focus();
    }

    function highlight(n) {
      const items = options();
      if (!items.length) return;
      highlighted = (n + items.length) % items.length;
      items.forEach((element, i) => {
        element.classList.toggle("is-highlighted", i === highlighted);
        element.setAttribute(
          "aria-selected",
          String(element.dataset.value === select.value)
        );
      });
      items[highlighted].scrollIntoView({ block: "nearest" });
    }

    function build(filter = "") {
      choices.replaceChildren();
      const term = filter.trim().toLocaleLowerCase();
      const matched = [...select.options].filter(
        (entry) =>
          !entry.disabled &&
          entry.textContent.toLocaleLowerCase().includes(term)
      );

      matched.forEach((entry) => {
        const choice = document.createElement("button");
        choice.type = "button";
        choice.className = "rmd-option";
        choice.dataset.value = entry.value;
        choice.setAttribute("role", "option");
        choice.textContent = entry.textContent.trim();
        choice.setAttribute(
          "aria-selected",
          String(entry.value === select.value)
        );
        if (entry.value === select.value) {
          choice.classList.add("is-selected");
        }
        choice.addEventListener("click", () => {
          select.value = entry.value;
          select.dispatchEvent(
            new Event("change", { bubbles: true })
          );
          updateCaption();
          close(true);
        });
        choices.append(choice);
      });

      if (!matched.length) {
        const empty = document.createElement("p");
        empty.className = "rmd-option-empty";
        empty.textContent = "No matching options";
        choices.append(empty);
      }

      highlighted = Math.max(
        0,
        matched.findIndex((entry) => entry.value === select.value)
      );
      highlight(highlighted);
    }

    function open() {
      if (state.dropdown && state.dropdown !== shell) {
        show(
          state.dropdown.querySelector(".rmd-select-panel"),
          false
        );
        state.dropdown.querySelector(".rmd-select-button")
          ?.setAttribute("aria-expanded", "false");
      }
      state.dropdown = shell;
      show(panel, true);
      button.setAttribute("aria-expanded", "true");
      if (search) search.value = "";
      build();
      (search || button).focus();
    }

    button.addEventListener("click", () =>
      panel.hidden ? open() : close()
    );
    search?.addEventListener("input", () => build(search.value));
    select.addEventListener("change", updateCaption);

    if (select.id) {
      const label = [...root.querySelectorAll("label[for]")]
        .find((item) => item.htmlFor === select.id);
      label?.addEventListener("click", (event) => {
        event.preventDefault();
        button.focus();
        open();
      });
    }

    shell.addEventListener("keydown", (event) => {
      if (event.key === "Escape" && !panel.hidden) {
        event.preventDefault();
        close(true);
      } else if (
        event.key === "ArrowDown" ||
        event.key === "ArrowUp"
      ) {
        event.preventDefault();
        if (panel.hidden) open();
        else highlight(
          highlighted + (event.key === "ArrowDown" ? 1 : -1)
        );
      } else if (event.key === "Enter" && !panel.hidden) {
        event.preventDefault();
        options()[highlighted]?.click();
      } else if (event.key === "Tab" && !panel.hidden) {
        close();
      }
    });

    updateCaption();
  }

  root.querySelectorAll("select[data-rmd-select]")
    .forEach(enhanceSelect);

  document.addEventListener("pointerdown", (event) => {
    if (state.dropdown && !state.dropdown.contains(event.target)) {
      show(
        state.dropdown.querySelector(".rmd-select-panel"),
        false
      );
      state.dropdown.querySelector(".rmd-select-button")
        ?.setAttribute("aria-expanded", "false");
      state.dropdown = null;
    }
  });

  function statusHTML(active) {
    return `<span class="rmd-status${active ? "" : " is-off"}">${
      active ? "Active" : "Inactive"
    }</span>`;
  }

  function primaryCells(item) {
    const name = esc(item.name || "—");
    const code = esc(item.code || "");
    const author = esc(item.created_by_username || "Legacy record");
    const category = esc(item.category_label || "—");
    const unit = esc(item.unit_label || "—");
    const rate = (field) => esc(fieldValue(item, field));

    if (kind === "categories") return [
      `<strong class="rmd-row-title">${name}</strong>`,
      esc(fieldValue(item, "product_type")),
      statusHTML(item.is_active),
      author
    ];

    if (kind === "products") return [
      `<strong class="rmd-row-title">${name}</strong>
       <small class="rmd-row-subtitle">${code}</small>`,
      `<strong>${category}</strong>
       <small class="rmd-row-subtitle">${unit}</small>`,
      `<span class="rmd-cell-rate">
         <span><small>Buy</small> ${rate("purchase_rate")}</span>
         <span><small>Sell</small> ${rate("sales_rate")}</span>
       </span>`,
      statusHTML(item.is_active),
      author
    ];

    if (isRate) return [
      `<strong class="rmd-row-title">${name}</strong>
       <small class="rmd-row-subtitle">${code}</small>`,
      category,
      unit,
      `<strong>${rate(
        kind === "sales-rates" ? "sales_rate" : "purchase_rate"
      )}</strong>`,
      author
    ];

    if (kind === "godowns") return [
      `<strong class="rmd-row-title">${esc(item.number || "")}</strong>
       <small class="rmd-row-subtitle">${name}</small>`,
      esc(item.address || "—"),
      esc(item.incharge || "—"),
      statusHTML(item.is_active),
      author
    ];

    return [
      `<strong class="rmd-row-title">${name}</strong>`,
      `${esc(item.phone || "—")}
       <small class="rmd-row-subtitle">${esc(item.email || "")}</small>`,
      statusHTML(item.is_active),
      author
    ];
  }

  function detailsHTML(item) {
    return columns[kind].map(([field, title]) =>
      `<div class="rmd-detail-field">
         <dt>${esc(title)}</dt>
         <dd>${esc(fieldValue(item, field))}</dd>
       </div>`
    ).join("");
  }

  function editURL(id) {
    return (root.dataset.editUrl || "").replace(
      "999999999",
      String(id)
    );
  }

  function actions(item) {
    const id = Number(item.id);
    if (!Number.isSafeInteger(id) || id < 1) return "";

    let result = `
      <button class="rmd-icon-btn" type="button"
        data-rmd-tip="View all fields"
        data-rmd-action="details"
        data-id="${id}"
        aria-label="View all fields"
        aria-expanded="false">${svg.view}</button>
    `;

    if (capabilities.edit) {
      result += `
        <a class="rmd-icon-btn"
          href="${esc(editURL(id))}"
          hx-boost="false"
          data-rmd-tip="Edit record"
          aria-label="Edit record">${svg.edit}</a>
      `;
    }

    if (capabilities.delete && !isRate) {
      result += `
        <button class="rmd-icon-btn is-danger"
          type="button"
          data-rmd-tip="Delete record"
          data-rmd-action="delete"
          data-id="${id}"
          aria-label="Delete record">${svg.delete}</button>
      `;
    }

    return `<div class="rmd-row-actions">${result}</div>`;
  }

  function renderRecord(item) {
    const id = Number(item.id);
    const cells = primaryCells(item);

    const row = document.createElement("tr");
    row.dataset.recordId = String(id);
    row.innerHTML = cells.map(
      (content) => `<td>${content}</td>`
    ).join("") + `<td>${actions(item)}</td>`;
    $("rmdRows").append(row);

    const detailRow = document.createElement("tr");
    detailRow.className = "rmd-detail-row";
    detailRow.id = `rmdDetail${id}`;
    detailRow.hidden = true;
    detailRow.innerHTML = `
      <td colspan="${headings[kind].length + 1}"
        class="rmd-detail-cell">
        <dl class="rmd-detail-grid">${detailsHTML(item)}</dl>
      </td>
    `;
    $("rmdRows").append(detailRow);

    const card = document.createElement("article");
    card.className = "rmd-card";
    card.dataset.recordId = String(id);

    card.innerHTML = `
      <div class="rmd-card-head">
        <div>
          <strong>${esc(item.name || "—")}</strong>
          <small>${esc(item.code || item.number || "")}</small>
        </div>
        ${statusHTML(item.is_active)}
      </div>
      <dl class="rmd-card-fields rmd-card-preview">
        <div>
          <dt>Created By</dt>
          <dd>${esc(item.created_by_username || "Legacy record")}</dd>
        </div>
        <div>
          <dt>Entry Date</dt>
          <dd>${esc(fieldValue(item, "created_at"))}</dd>
        </div>
      </dl>
      <details>
        <summary>All record details</summary>
        <dl class="rmd-card-fields">
          ${columns[kind].map(([field, label]) => `
            <div>
              <dt>${esc(label)}</dt>
              <dd>${esc(fieldValue(item, field))}</dd>
            </div>
          `).join("")}
        </dl>
      </details>
      <div class="rmd-card-actions">
        ${
          capabilities.edit
            ? `<a class="rmd-btn"
                href="${esc(editURL(id))}"
                hx-boost="false">Edit record</a>`
            : ""
        }
        ${
          capabilities.delete && !isRate
            ? `<button type="button"
                class="rmd-icon-btn is-danger"
                data-rmd-tip="Delete record"
                aria-label="Delete record"
                data-rmd-action="delete"
                data-id="${id}">${svg.delete}</button>`
            : ""
        }
      </div>
    `;
    $("rmdCards").append(card);
  }

  // Infinite scroll
  function resetList() {
    state.generation++;
    state.request?.abort();
    state.request = null;
    state.rows.clear();
    state.page = 1;
    state.hasMore = true;
    state.fetching = false;
    state.query = $("rmdSearch").value.trim().slice(0, 100);

    $("rmdRows").replaceChildren();
    $("rmdCards").replaceChildren();
    $("rmdHead").innerHTML = `
      <tr>
        ${[...headings[kind], "Actions"]
          .map((heading) =>
            `<th scope="col">${esc(heading)}</th>`
          ).join("")}
      </tr>
    `;
    $("rmdCount").textContent = "Loading records...";
    show($("rmdEmpty"), false);
    show($("rmdError"), false);
    show($("rmdEnd"), false);
    show($("rmdLoadMore"), false);
    show($("rmdLoading"), true);
    root.classList.add("rmd-is-loading");
    loadNext();
  }

  async function loadNext() {
    if (
      state.fetching ||
      !state.hasMore ||
      !state.page ||
      !$("rmdError").hidden
    ) return;

    state.fetching = true;
    const generation = state.generation;
    const page = state.page;
    const controller = new AbortController();
    state.request = controller;
    show($("rmdLoading"), true);

    try {
      const params = new URLSearchParams({
        q: state.query,
        status: state.status,
        sort: state.sort,
        page: String(page)
      });
      const payload = await json(
        `${route("data/")}?${params}`,
        { signal: controller.signal }
      );

      if (generation !== state.generation) return;
      if (!Array.isArray(payload.items)) {
        throw new Error("The server returned an invalid record list.");
      }

      for (const item of payload.items) {
        const id = Number(item.id);
        if (!Number.isSafeInteger(id) || state.rows.has(id)) continue;
        state.rows.set(id, item);
        renderRecord(item);
      }

      state.hasMore = Boolean(payload.has_more);
      const nextPage = Number(payload.next_page);
      state.page =
        state.hasMore &&
        Number.isSafeInteger(nextPage) &&
        nextPage > page
          ? nextPage
          : null;

      if (!state.page) state.hasMore = false;

      $("rmdCount").textContent =
        `${Number(payload.count || 0)} records`;
      show($("rmdEmpty"), state.rows.size === 0);
      show(
        $("rmdEnd"),
        !state.hasMore && state.rows.size > 0
      );
      show(
        $("rmdLoadMore"),
        state.hasMore && !state.observer
      );
    } catch (error) {
      if (
        generation === state.generation &&
        error.name !== "AbortError"
      ) {
        show($("rmdError"), true);
        toast(error.message || "Unable to load records.", true);
      }
    } finally {
      if (generation === state.generation) {
        state.fetching = false;
        show($("rmdLoading"), false);
        root.classList.remove("rmd-is-loading");

        if (
          state.hasMore &&
          state.observer &&
          $("rmdError").hidden &&
          $("rmdSentinel").getBoundingClientRect().top <
            window.innerHeight + 260
        ) {
          queueMicrotask(loadNext);
        }
      }
    }
  }

  // Search dropdown with immediate results and pagination
  const suggestions = () => $("rmdSuggestions");

  function clearHints(hide = true) {
    const box = suggestions();
    if (!box) return;
    if (hide) {
      state.hints.open = false;
      show(box, false);
      $("rmdSearch").setAttribute("aria-expanded", "false");
    }
    state.hints.index = -1;
  }

  function changeHintHighlight(index) {
    const choices = [
      ...suggestions().querySelectorAll("[data-rmd-hint-id]")
    ];
    if (!choices.length) return;

    state.hints.index = (index + choices.length) % choices.length;
    choices.forEach((node, i) => {
      node.classList.toggle(
        "is-highlighted",
        i === state.hints.index
      );
      node.setAttribute(
        "aria-selected",
        String(i === state.hints.index)
      );
    });
    choices[state.hints.index].scrollIntoView({
      block: "nearest"
    });
  }

  function chooseHint(item) {
    $("rmdSearch").value = item.name || "";
    show(
      $("rmdClearSearch"),
      Boolean($("rmdSearch").value)
    );
    state.hints.controller?.abort();
    clearHints();
    resetList();
    $("rmdSearch").focus({ preventScroll: true });
  }

  function drawHints() {
    const box = suggestions();
    if (!box || !state.hints.open) return;
    box.className = "rmd-suggestions rmd-suggestion-panel";
    box.replaceChildren();

    const caption = document.createElement("div");
    caption.className = "rmd-suggestions-caption";
    caption.textContent = state.hints.query
      ? "Matching records"
      : "All records · select or start typing";
    box.append(caption);

    const items = [...state.hints.items.values()];
    if (!items.length && !state.hints.busy) {
      const empty = document.createElement("div");
      empty.className = "rmd-suggestion-empty";
      empty.textContent = "No records match. Try another search.";
      box.append(empty);
    }

    items.forEach((item) => {
      const button = document.createElement("button");
      button.type = "button";
      button.className = "rmd-suggestion";
      button.setAttribute("role", "option");
      button.dataset.rmdHintId = String(item.id);
      button.setAttribute("aria-selected", "false");

      const name = document.createElement("strong");
      name.textContent = item.name || "Record";

      const note = document.createElement("small");
      note.textContent = [
        item.code,
        item.category_label || item.number,
        item.created_by_username
      ].filter(Boolean).join(" · ") || "Available record";

      button.append(name, note);
      button.addEventListener("click", () => chooseHint(item));
      box.append(button);
    });

    if (state.hints.busy) {
      const spinner = document.createElement("div");
      spinner.className = "rmd-suggestion-loading";
      spinner.textContent = "Loading suggestions...";
      box.append(spinner);
    }

    const footer = document.createElement("div");
    footer.className = "rmd-suggestion-footer";

    const view = document.createElement("button");
    view.type = "button";
    view.className = "rmd-suggestion-footer-btn";
    view.textContent = state.hints.query
      ? `Search all for “${state.hints.query}”`
      : "View complete register";
    view.addEventListener("click", () => {
      clearHints();
      resetList();
    });
    footer.append(view);

    if (state.hints.more && !state.hints.busy) {
      const more = document.createElement("button");
      more.type = "button";
      more.className = "rmd-suggestion-footer-btn rmd-hint-more";
      more.textContent = "Load more";
      more.addEventListener("click", () => loadHints(true));
      footer.append(more);
    }

    box.append(footer);
  }

  async function loadHints(append = false) {
    if (!append) {
      state.hints.generation++;
      state.hints.controller?.abort();
      state.hints.items.clear();
      state.hints.page = 1;
      state.hints.more = true;
      state.hints.busy = false;
    }
    if (
      !state.hints.open ||
      state.hints.busy ||
      !state.hints.more
    ) return;

    const generation = state.hints.generation;
    const query = $("rmdSearch").value.trim().slice(0, 100);
    state.hints.query = query;
    state.hints.busy = true;

    const controller = new AbortController();
    state.hints.controller = controller;
    drawHints();

    try {
      const page = state.hints.page;
      const params = new URLSearchParams({
        q: query,
        page: String(page),
        status: "all",
        sort: "name"
      });
      const payload = await json(
        `${route("data/")}?${params}`,
        { signal: controller.signal }
      );

      if (
        generation !== state.hints.generation ||
        !state.hints.open ||
        state.hints.query !==
          $("rmdSearch").value.trim().slice(0, 100)
      ) return;

      for (const item of payload.items || []) {
        const id = Number(item.id);
        if (
          Number.isSafeInteger(id) &&
          !state.hints.items.has(id)
        ) state.hints.items.set(id, item);
      }

      state.hints.more = Boolean(payload.has_more);
      const nextPage = Number(payload.next_page);
      state.hints.page =
        state.hints.more &&
        Number.isSafeInteger(nextPage) &&
        nextPage > page
          ? nextPage
          : null;
      if (!state.hints.page) state.hints.more = false;
    } catch (error) {
      if (
        generation === state.hints.generation &&
        error.name !== "AbortError"
      ) {
        state.hints.more = false;
        toast(error.message || "Could not load suggestions.", true);
      }
    } finally {
      if (generation === state.hints.generation) {
        state.hints.busy = false;
        drawHints();
      }
    }
  }

  function openHints() {
    const box = suggestions();
    if (!box) return;
    state.hints.open = true;
    show(box, true);
    $("rmdSearch").setAttribute("aria-expanded", "true");
    loadHints(false);
  }

  // Activity History
  function auditChanges(fields) {
    if (!Array.isArray(fields) || fields.length === 0) return "—";
    const tags = fields.map(
      (field) =>
        `<span class="rmd-audit-tag">${
          esc(field.replace(/_/g, " "))
        }</span>`
    ).join("");
    return `
      <details class="rmd-audit-changes">
        <summary>
          ${fields.length} field${fields.length === 1 ? "" : "s"} changed
        </summary>
        <div class="rmd-audit-tags">${tags}</div>
      </details>
    `;
  }

  function auditWhen(value) {
    const stamp = dateAndTime(value);
    return `
      <time class="rmd-audit-time"
        datetime="${esc(value || "")}">
        <strong>${esc(stamp.day)}</strong>
        <span>${esc(stamp.clock)}</span>
      </time>
    `;
  }

  function resetAudit() {
    const audit = state.audit;
    audit.generation++;
    audit.controller?.abort();
    audit.page = 1;
    audit.hasMore = true;
    audit.busy = false;
    audit.seen.clear();

    $("rmdAuditRows").replaceChildren();
    $("rmdAuditCards").replaceChildren();
    show($("rmdAuditEmpty"), false);
    show($("rmdAuditError"), false);
    show($("rmdAuditMore"), false);

    if ($("rmdActivityDetails")?.open) loadAudit();
  }

  function renderAudit(item) {
    const fields = Array.isArray(item.changed_fields)
      ? item.changed_fields
      : [];

    const row = document.createElement("tr");
    row.innerHTML = `
      <td>
        <span class="rmd-audit-action">${esc(item.action || "—")}</span>
      </td>
      <td>
        <strong class="rmd-audit-name">${esc(item.record_label || "—")}</strong>
      </td>
      <td>${esc(item.username || "—")}</td>
      <td>${auditChanges(fields)}</td>
      <td>${auditWhen(item.date)}</td>
    `;
    $("rmdAuditRows").append(row);

    const card = document.createElement("article");
    card.className = "rmd-card rmd-audit-card";
    card.innerHTML = `
      <div class="rmd-card-head">
        <strong>${esc(item.record_label || "—")}</strong>
        <span class="rmd-audit-action">${esc(item.action || "—")}</span>
      </div>
      <dl class="rmd-card-fields">
        <div>
          <dt>Username</dt>
          <dd>${esc(item.username || "—")}</dd>
        </div>
        <div>
          <dt>When</dt>
          <dd>${auditWhen(item.date)}</dd>
        </div>
      </dl>
      <div class="rmd-audit-card-changes">
        ${auditChanges(fields)}
      </div>
    `;
    $("rmdAuditCards").append(card);
  }

  async function loadAudit() {
    const audit = state.audit;
    if (
      audit.busy ||
      !audit.hasMore ||
      !audit.page ||
      !root.dataset.audit
    ) return;

    audit.busy = true;
    const generation = audit.generation;
    const page = audit.page;
    const controller = new AbortController();
    audit.controller = controller;

    show($("rmdAuditLoading"), true);
    show($("rmdAuditError"), false);

    try {
      const params = new URLSearchParams({
        kind,
        page: String(page)
      });
      const payload = await json(
        `${root.dataset.audit}?${params}`,
        { signal: controller.signal }
      );
      if (generation !== audit.generation) return;
      if (!Array.isArray(payload.items)) {
        throw new Error("Invalid activity response.");
      }

      for (const item of payload.items) {
        const id = Number(item.id);
        if (
          !Number.isSafeInteger(id) ||
          audit.seen.has(id)
        ) continue;

        audit.seen.add(id);
        renderAudit(item);
      }

      audit.hasMore = Boolean(payload.has_more);
      const nextPage = Number(payload.next_page);
      audit.page =
        audit.hasMore &&
        Number.isSafeInteger(nextPage) &&
        nextPage > page
          ? nextPage
          : null;
      if (!audit.page) audit.hasMore = false;

      show($("rmdAuditEmpty"), audit.seen.size === 0);
      show($("rmdAuditMore"), audit.hasMore);
    } catch (error) {
      if (
        generation === audit.generation &&
        error.name !== "AbortError"
      ) {
        show($("rmdAuditError"), true);
        toast(error.message || "Unable to load activity.", true);
      }
    } finally {
      if (generation === audit.generation) {
        audit.busy = false;
        show($("rmdAuditLoading"), false);
      }
    }
  }

  // Delete dialog
  function closeDelete() {
    const modal = $("rmdDeleteModal");
    if (!modal) return;
    show(modal, false);
    document.body.style.overflow = state.savedOverflow;
    state.deleting = null;
    show($("rmdDeleteError"), false);
    state.lastFocused?.focus?.();
  }

  function askDelete(item) {
    if (!capabilities.delete || isRate) return;
    state.deleting = item;
    state.lastFocused = document.activeElement;
    state.savedOverflow = document.body.style.overflow;

    $("rmdDeleteMessage").textContent =
      `Delete “${item.name || item.number}”? The username, ` +
      "timestamp and old values remain in Activity History. " +
      "Records used by transactions cannot be deleted.";

    show($("rmdDeleteError"), false);
    show($("rmdDeleteModal"), true);
    document.body.style.overflow = "hidden";
    $("rmdDeleteConfirm").focus();
  }

  async function deleteRecord() {
    if (!state.deleting || !capabilities.delete) return;
    const button = $("rmdDeleteConfirm");
    button.disabled = true;

    try {
      const id = Number(state.deleting.id);
      const payload = await json(
        route(`${id}/delete/`),
        { method: "POST", body: new FormData() }
      );
      closeDelete();
      toast(payload.message || "Record deleted. Activity retained.");
      resetList();
      resetAudit();
    } catch (error) {
      const box = $("rmdDeleteError");
      box.textContent =
        error.message || "Unable to delete record.";
      show(box, true);
      toast(box.textContent, true);
    } finally {
      button.disabled = false;
    }
  }

  function setupList() {
    const search = $("rmdSearch");
    const clear = $("rmdClearSearch");

    search.addEventListener("focus", openHints);
    search.addEventListener("click", () => {
      if (!state.hints.open) openHints();
    });

    search.addEventListener("input", () => {
      clearTimeout(state.searchTimer);
      clearTimeout(state.hints.timer);
      state.hints.controller?.abort();
      show(clear, Boolean(search.value));

      state.searchTimer = window.setTimeout(resetList, 240);
      state.hints.timer = window.setTimeout(() => {
        if (!state.hints.open) {
          state.hints.open = true;
          show(suggestions(), true);
          search.setAttribute("aria-expanded", "true");
        }
        loadHints(false);
      }, 175);
    });

    search.addEventListener("keydown", (event) => {
      if (event.key === "Escape") {
        state.hints.controller?.abort();
        clearHints();
      } else if (event.key === "ArrowDown") {
        event.preventDefault();
        if (!state.hints.open) openHints();
        else changeHintHighlight(state.hints.index + 1);
      } else if (
        event.key === "ArrowUp" &&
        state.hints.open
      ) {
        event.preventDefault();
        changeHintHighlight(state.hints.index - 1);
      } else if (event.key === "Enter") {
        event.preventDefault();
        const choices = [
          ...suggestions().querySelectorAll("[data-rmd-hint-id]")
        ];
        const selected = choices[state.hints.index];
        if (state.hints.open && selected) selected.click();
        else {
          clearHints();
          resetList();
        }
      }
    });

    root.addEventListener("pointerdown", (event) => {
      if (!event.target.closest(".rmd-search-wrap")) {
        state.hints.controller?.abort();
        clearHints();
      }
    });

    clear.addEventListener("click", () => {
      search.value = "";
      clearTimeout(state.searchTimer);
      clearTimeout(state.hints.timer);
      show(clear, false);
      resetList();
      search.focus();
      openHints();
    });

    $("rmdStatus").addEventListener("change", (event) => {
      state.status = event.target.value;
      resetList();
    });
    $("rmdSort").addEventListener("change", (event) => {
      state.sort = event.target.value;
      resetList();
    });
    $("rmdRetry").addEventListener("click", () => {
      show($("rmdError"), false);
      loadNext();
    });
    $("rmdLoadMore").addEventListener("click", loadNext);

    root.addEventListener("click", (event) => {
      if (event.target.closest("[data-rmd-delete-close]")) {
        closeDelete();
        return;
      }
      const button = event.target.closest("[data-rmd-action]");
      if (!button) return;
      const item = state.rows.get(Number(button.dataset.id));
      if (!item) return;

      if (button.dataset.rmdAction === "delete") {
        askDelete(item);
      }
      if (button.dataset.rmdAction === "details") {
        const detail = $(`rmdDetail${item.id}`);
        if (!detail) return;
        show(detail, detail.hidden);
        button.setAttribute(
          "aria-expanded",
          String(!detail.hidden)
        );
      }
    });

    $("rmdDeleteConfirm")?.addEventListener(
      "click",
      deleteRecord
    );

    $("rmdActivityDetails").addEventListener("toggle", () => {
      if (
        $("rmdActivityDetails").open &&
        !state.audit.seen.size
      ) resetAudit();
    });

    $("rmdAuditMore").addEventListener("click", loadAudit);
    $("rmdAuditRetry").addEventListener("click", () => {
      show($("rmdAuditError"), false);
      loadAudit();
    });

    document.addEventListener("keydown", (event) => {
      const dialog = $("rmdDeleteModal");
      if (!dialog || dialog.hidden) return;

      if (event.key === "Escape") {
        closeDelete();
        return;
      }
      if (event.key !== "Tab") return;

      const controls = [
        ...dialog.querySelectorAll("button:not(:disabled)")
      ];
      if (!controls.length) return;

      if (
        event.shiftKey &&
        document.activeElement === controls[0]
      ) {
        event.preventDefault();
        controls.at(-1).focus();
      } else if (
        !event.shiftKey &&
        document.activeElement === controls.at(-1)
      ) {
        event.preventDefault();
        controls[0].focus();
      }
    });

    if ("IntersectionObserver" in window) {
      state.observer = new IntersectionObserver(
        (entries) => {
          if (
            entries.some((entry) => entry.isIntersecting) &&
            $("rmdError").hidden
          ) loadNext();
        },
        { rootMargin: "260px 0px" }
      );
      state.observer.observe($("rmdSentinel"));
    } else {
      show($("rmdLoadMore"), true);
    }

    const result = new URLSearchParams(
      window.location.search
    ).get("result");

    if (result === "created" || result === "updated") {
      toast(
        result === "created"
          ? "Record created successfully."
          : "Record updated successfully."
      );
      const next = new URL(window.location.href);
      next.searchParams.delete("result");
      window.history.replaceState({}, "", next.toString());
    }

    resetList();
  }

  // Create/Edit pages
  function updateInlineUnit() {
    const group = $("rmdInlineUnit");
    const select = $("rmdUnit");
    if (!group || !select) return;

    const adding = select.value === "__new__";
    show(group, adding);
    group.querySelectorAll("input").forEach((input) => {
      input.required = adding;
      if (!adding) input.value = "";
    });
  }

  function checkForm(form) {
    for (const select of form.querySelectorAll("select[required]")) {
      if (!select.value) {
        select.closest(".rmd-select")
          ?.querySelector(".rmd-select-button")
          ?.focus();
        throw new Error(
          `Please choose ${
            select.closest(".rmd-field")
              ?.querySelector("label")
              ?.textContent.trim() || "an option"
          }.`
        );
      }
    }

    if (!form.checkValidity()) {
      form.reportValidity();
      throw new Error(
        "Review the highlighted fields and numeric values."
      );
    }
  }

  function setupForm() {
    const form = $("rmdForm");
    if (!form) return;

    $("rmdUnit")?.addEventListener(
      "change",
      updateInlineUnit
    );
    updateInlineUnit();

    form.addEventListener("submit", async (event) => {
      event.preventDefault();

      const errorBox = $("rmdFormError");
      const submit = $("rmdSubmit");
      show(errorBox, false);

      try {
        checkForm(form);
      } catch (error) {
        errorBox.textContent = error.message;
        show(errorBox, true);
        toast(error.message, true);
        return;
      }

      submit.disabled = true;
      submit.setAttribute("aria-busy", "true");
      show(
        submit.querySelector(".rmd-button-spinner"),
        true
      );

      try {
        const body = new FormData(form);
        if (!root.dataset.recordId) body.delete("id");

        // Authenticated user and company are determined by Django.
        body.delete("created_by_username");
        body.delete("updated_by_username");
        body.delete("company");

        const result = await json(
          route("save/"),
          { method: "POST", body }
        );

        toast(result.message || "Changes saved successfully.");

        const target = new URL(
          root.dataset.listUrl,
          window.location.origin
        );
        target.searchParams.set(
          "result",
          root.dataset.recordId ? "updated" : "created"
        );
        window.location.assign(target.toString());
      } catch (error) {
        errorBox.textContent =
          error.message || "Unable to save record.";
        show(errorBox, true);
        toast(errorBox.textContent, true);
        errorBox.scrollIntoView({
          block: "nearest",
          behavior: preferReduced ? "auto" : "smooth"
        });
      } finally {
        submit.disabled = false;
        submit.removeAttribute("aria-busy");
        show(
          submit.querySelector(".rmd-button-spinner"),
          false
        );
      }
    });
  }

  if (mode === "list") setupList();
  else setupForm();

  window.addEventListener("pagehide", () => {
    clearTimeout(state.searchTimer);
    clearTimeout(state.hints.timer);
    clearTimeout(state.toastTimer);
    state.request?.abort();
    state.hints.controller?.abort();
    state.audit.controller?.abort();
    state.observer?.disconnect();
    tip.remove();
  }, { once: true });
})();
