
(() => {
  "use strict";

  const KINDS = new Set([
    "categories", "products", "sales-rates", "purchase-rates", "godowns", "suppliers"
  ]);

  const TRUE_FIELDS = new Set([
    "is_active", "is_bag", "is_card", "is_sale_item", "insert_bag", "insert_card"
  ]);

  const PRICE_FIELDS = new Set([
    "purchase_rate", "sales_rate", "purchase_rate_bag", "sales_rate_bag", "minimum_price"
  ]);

  const COLUMNS = {
    categories: [
      ["name", "Category / Item"],
      ["description", "Description"],
      ["is_bag", "Bag?"],
      ["is_card", "Card?"],
      ["product_type", "Product Type"],
      ["interest_rate", "Interest Rate"],
      ["report_type_sl", "Report Type SL"],
      ["is_sale_item", "Sale Item"],
      ["is_active", "Enabled"],
      ["created_by_username", "Created By"],
      ["updated_by_username", "Last Edited By"],
      ["created_at", "Entry Date"]
    ],
    products: [
      ["name", "Product"],
      ["code", "Short ID"],
      ["category_label", "Category"],
      ["additional_category_label", "Additional Category"],
      ["unit_label", "Unit"],
      ["secondary_unit", "Secondary Unit"],
      ["units_per_bag", "Unit / Bag"],
      ["units_per_mon", "Unit / Mon"],
      ["kg_weight", "Kg Weight"],
      ["bag_size", "Bag Size"],
      ["minimum_price", "Minimum Price"],
      ["alert_quantity", "Alert Qty"],
      ["unit_project_name", "Unit / Project"],
      ["empty_bag_product_label", "Empty Bag"],
      ["insert_bag", "Insert Bag"],
      ["insert_card", "Insert Card"],
      ["purchase_rate_bag", "Purchase Rate Bag"],
      ["sales_rate_bag", "Sales Rate Bag"],
      ["purchase_rate", "Purchase Rate"],
      ["sales_rate", "Sales Rate"],
      ["is_active", "Enabled"],
      ["created_by_username", "Created By"],
      ["updated_by_username", "Last Edited By"],
      ["created_at", "Entry Date"]
    ],
    "sales-rates": [
      ["name", "Product"],
      ["code", "Short ID"],
      ["category_label", "Category"],
      ["unit_label", "Unit"],
      ["sales_rate", "Sales Rate"],
      ["created_by_username", "Created By"],
      ["updated_by_username", "Last Edited By"]
    ],
    "purchase-rates": [
      ["name", "Product"],
      ["code", "Short ID"],
      ["category_label", "Category"],
      ["unit_label", "Unit"],
      ["purchase_rate", "Purchase Rate"],
      ["created_by_username", "Created By"],
      ["updated_by_username", "Last Edited By"]
    ],
    godowns: [
      ["number", "Godown No."],
      ["name", "Godown"],
      ["incharge", "Incharge"],
      ["address", "Address"],
      ["is_active", "Enabled"],
      ["created_by_username", "Created By"],
      ["updated_by_username", "Last Edited By"],
      ["created_at", "Entry Date"]
    ],
    suppliers: [
      ["name", "Supplier"],
      ["phone", "Phone"],
      ["email", "Email"],
      ["address", "Address"],
      ["is_active", "Enabled"],
      ["created_by_username", "Created By"],
      ["updated_by_username", "Last Edited By"],
      ["created_at", "Entry Date"]
    ]
  };

  const HEADERS = {
    categories: [
      "Category / Item", "Product Type", "Status", "Created By"
    ],
    products: [
      "Product / ID", "Category / Unit", "Status", "Created By"
    ],
    "sales-rates": [
      "Product / ID", "Category", "Unit", "Sales Rate", "Created By"
    ],
    "purchase-rates": [
      "Product / ID", "Category", "Unit", "Purchase Rate", "Created By"
    ],
    godowns: [
      "Godown", "Location", "Incharge", "Status", "Created By"
    ],
    suppliers: [
      "Supplier", "Contact", "Status", "Created By"
    ]
  };

  const ICONS = {
    view: '<svg viewBox="0 0 24 24" fill="none" aria-hidden="true"><path d="M2 12s3.7-7 10-7 10 7 10 7-3.7 7-10 7-10-7-10-7Z"/><circle cx="12" cy="12" r="3"/></svg>',
    edit: '<svg viewBox="0 0 24 24" fill="none" aria-hidden="true"><path d="M4 20h5L20 9l-5-5L4 15v5Zm9-14 5 5"/></svg>',
    delete: '<svg viewBox="0 0 24 24" fill="none" aria-hidden="true"><path d="M4 7h16M9 7V4h6v3m-9 0 .8 13h10.4L18 7M10 11v6m4-6v6"/></svg>',
    chevron: '<svg viewBox="0 0 24 24" fill="none" aria-hidden="true"><path d="m6 9 6 6 6-6"/></svg>'
  };

  const escapeHTML = (value) => String(value ?? "")
    .replace(/[&<>"']/g, (char) => ({
      "&": "&amp;",
      "<": "&lt;",
      ">": "&gt;",
      '"': "&quot;",
      "'": "&#39;"
    })[char]);

  const isValidId = (id) =>
    Number.isSafeInteger(Number(id)) && Number(id) > 0;

  const show = (node, visible) => {
    if (node) node.hidden = !visible;
  };

  function boot() {
    const root = document.getElementById("riceMasterData");

    if (!root || root.dataset.booted === "1") return;

    const kind = root.dataset.kind;
    const mode = root.dataset.mode;

    if (!KINDS.has(kind) || !["list", "form"].includes(mode)) {
      return;
    }

    root.dataset.booted = "1";
    root.dataset.scriptVersion = "master-register-20261207-r2";

    const $ = (id) => root.querySelector(`#${id}`);
    const base = root.dataset.root || "";
    const route = (path) => `${base}${kind}/${path}`;
    const ratePage =
      kind === "sales-rates" || kind === "purchase-rates";

    const can = {
      create: root.dataset.create === "1",
      edit: root.dataset.edit === "1",
      delete: root.dataset.delete === "1"
    };

    const state = {
      query: "",
      status: "all",
      sort: "name",
      page: 1,
      hasMore: true,
      loading: false,
      generation: 0,
      controller: null,
      items: new Map(),
      observer: null,
      dropdown: null,
      editing: false,
      deleting: null,
      suggestionTimer: 0,
      toastTimer: 0,
      toastLast: "",
      suggestionController: null,
      suggestionGeneration: 0,
      suggestionOpen: false,
      suggestionPage: 1,
      suggestionHasMore: true,
      suggestionLoading: false,
      suggestionError: "",
      suggestionQuery: "",
      suggestions: new Map(),
      suggestionIndex: -1,
      auditPage: 1,
      auditStarted: false,
      auditObserver: null,
      auditHasMore: true,
      auditLoading: false,
      auditGeneration: 0,
      auditController: null,
      auditItems: new Set(),
      previousFocus: null,
      previousOverflow: "",
      viewPreviousFocus: null,
      viewPreviousOverflow: "",
      viewLocked: false,
      outsideSearch: null,
      suggestionResize: null,
      modalKeydown: null
    };

    const csrf = () =>
      root.querySelector('[name="csrfmiddlewaretoken"]')?.value || "";

    const prettyDate = (raw, full = false) => {
      if (!raw) return "—";

      const date = new Date(raw);

      if (!Number.isFinite(date.getTime())) return "—";

      return full
        ? date.toLocaleString()
        : date.toLocaleDateString();
    };

    const valueText = (item, key) => {
      if (TRUE_FIELDS.has(key)) {
        if (item[key] == null) return "—";
        return item[key] ? "Yes" : "No";
      }

      if (key === "product_type") {
        return item[key] === "sub"
          ? "Sub Product"
          : "Main Product";
      }

      if (key === "created_at") {
        return prettyDate(item[key]);
      }

      const value = item[key];

      if (value === "" || value == null) return "—";

      if (key === "interest_rate") {
        const n = Number(value);
        return Number.isFinite(n)
          ? `${n.toFixed(4)}%`
          : "—";
      }

      if (PRICE_FIELDS.has(key)) {
        const n = Number(value);
        return Number.isFinite(n)
          ? n.toFixed(2)
          : "—";
      }

      return String(value);
    };

    // Attach submission before optional UI enhancements.
    if (mode === "form") {
      const form = $("rmdForm");

      if (form) {
        form.noValidate = true;
        form.addEventListener("submit", submitForm, {
          capture: true
        });
      }
    }

    function toast(message, error = false) {
      let host = $("rmdToast");

      if (!host) {
        host = document.createElement("div");
        host.id = "rmdToast";
        root.append(host);
      }

      clearTimeout(state.toastTimer);

      const marker = document.createElement("span");
      marker.className = "rmd-toast-symbol";
      marker.textContent = error ? "!" : "✓";

      const copy = document.createElement("span");
      copy.className = "rmd-toast-copy";

      const title = document.createElement("strong");
      title.textContent = error
        ? "Unable to complete"
        : "Success";

      const description = document.createElement("span");
      description.textContent = message;

      const close = document.createElement("button");
      close.type = "button";
      close.className = "rmd-toast-close";
      close.textContent = "×";
      close.setAttribute("aria-label", "Dismiss notification");

      close.addEventListener("click", () => show(host, false));

      copy.append(title, description);
      host.replaceChildren(marker, copy, close);

      host.classList.toggle("is-error", error);
      host.setAttribute("role", error ? "alert" : "status");
      host.setAttribute(
        "aria-live",
        error ? "assertive" : "polite"
      );

      Object.assign(host.style, {
        position: "fixed",
        top: window.innerWidth <= 760
          ? "10px"
          : "18px",
        right: window.innerWidth <= 760
          ? "10px"
          : "18px",
        left: "auto",
        bottom: "auto",
        zIndex: "2147482000"
      });

      show(host, true);

      state.toastTimer = setTimeout(() => {
        // Never let an older timer dismiss a newer popup toast.
        if (host.contains(description)) {
          show(host, false);
        }
      }, error ? 6500 : 4000);
    }

    async function apiJSON(endpoint, options = {}) {
      const method = (options.method || "GET").toUpperCase();
      const { headers: extraHeaders, ...rest } = options;

      let response;

      try {
        response = await fetch(endpoint, {
          credentials: "same-origin",
          ...rest,
          headers: {
            "X-Requested-With": "XMLHttpRequest",
            ...(method !== "GET"
              ? { "X-CSRFToken": csrf() }
              : {}),
            ...(extraHeaders || {})
          }
        });
      } catch (error) {
        if (error.name === "AbortError") throw error;

        throw new Error(
          "Network error. Check your connection and try again."
        );
      }

      const raw = await response.text();

      let result;

      try {
        result = JSON.parse(raw);
      } catch {
        if (response.status === 403) {
          throw new Error(
            "Access denied or session expired. Sign in again, then retry."
          );
        }

        if (response.status === 404) {
          throw new Error(
            "The save endpoint was not found. Verify your Django routes."
          );
        }

        if (response.status >= 500) {
          throw new Error(
            "A server error occurred. Check the Django terminal traceback."
          );
        }

        throw new Error(
          `Unexpected server response (${response.status}).`
        );
      }

      if (!response.ok || !result.success) {
        const error = new Error(
          result.message || `Request failed (${response.status}).`
        );

        error.fields = result.errors || {};
        error.status = response.status;

        throw error;
      }

      return result;
    }

    function clearFieldErrors(form) {
      if (!form) return;

      form.querySelectorAll(".rmd-field.has-error").forEach(
        (field) => field.classList.remove("has-error")
      );

      form.querySelectorAll(".rmd-field-error-message").forEach(
        (message) => message.remove()
      );

      form.querySelectorAll('[aria-invalid="true"]').forEach(
        (control) => control.removeAttribute("aria-invalid")
      );

      show($("rmdFormError"), false);
    }

    function focusField(control) {
      const button = control?.closest(".rmd-select")
        ?.querySelector(".rmd-select-button");

      if (button) {
        button.focus();
      } else {
        control?.focus?.();
      }
    }

    function markField(form, name, message) {
      const control = Array.from(form.elements).find(
        (el) => el.name === name
      );

      if (!control) return null;

      const field =
        control.closest(".rmd-field") ||
        control.closest(".rmd-inline-unit");

      if (field) {
        field.classList.add("has-error");

        if (!field.querySelector(".rmd-field-error-message")) {
          const inline = document.createElement("span");
          inline.className = "rmd-field-error-message";
          inline.textContent = message;
          field.append(inline);
        }
      }

      control.setAttribute("aria-invalid", "true");
      return control;
    }

    function explainErrors(form, message, fields = {}) {
      const summary = $("rmdFormError");
      const messages = [];
      let first = null;

      for (const [name, raw] of Object.entries(fields)) {
        const values = Array.isArray(raw)
          ? raw
          : [raw];

        for (const item of values) {
          const detail = String(
            item?.message || item || "Invalid value"
          );

          messages.push(
            `${name.replace(/_/g, " ")}: ${detail}`
          );

          const control = markField(form, name, detail);

          if (!first && control) first = control;
        }
      }

      if (summary) {
        summary.textContent = [
          message,
          ...messages
        ].filter(Boolean).join("\n");

        show(summary, true);
      }

      toast(
        [
          message,
          ...messages.slice(0, 2)
        ].filter(Boolean).join("\n"),
        true
      );

      if (first) {
        focusField(first);
      } else {
        summary?.scrollIntoView({
          behavior: "auto",
          block: "nearest"
        });
      }
    }

    function validateForm(form) {
      const errors = {};

      for (const control of Array.from(form.elements)) {
        if (
          !control.name ||
          control.disabled ||
          control.type === "hidden"
        ) {
          continue;
        }

        if (control.validity.valid) continue;

        let message =
          control.validationMessage ||
          "Please enter a valid value.";

        if (control.validity.valueMissing) {
          message = "This field is required.";
        }

        if (control.validity.rangeUnderflow) {
          message = `Minimum value is ${control.min}.`;
        }

        if (control.validity.rangeOverflow) {
          message = `Maximum value is ${control.max}.`;
        }

        errors[control.name] = [message];
      }

      const unit = $("rmdUnit");

      if (unit?.value === "__new__") {
        for (const [id, name] of [
          ["rmdNewUnitName", "new_unit_name"],
          ["rmdNewUnitSymbol", "new_unit_symbol"]
        ]) {
          if (!($(id)?.value || "").trim()) {
            errors[name] = [
              "Complete the new unit details, or select an existing unit."
            ];
          }
        }
      }

      if (Object.keys(errors).length) {
        explainErrors(
          form,
          "Please correct the highlighted fields before submitting.",
          errors
        );

        return false;
      }

      return true;
    }

    // The Empty Bag popup owns its Add/Edit/Delete/Select behavior.
    // It dispatches a native change event after updating the select.
    // The main script only synchronizes the custom dropdown and notice.
    function initEmptyBagSelection() {
      if (mode !== "form" || kind !== "products") return;

      const select = $("rmdEmptyBag");
      const notice = $("rmdBagSelectionNotice");
      const picker = $("rmdBagPicker");

      if (!select) return;

      let lastValue = select.value;
      let lastLabel = (
        select.selectedOptions[0]?.textContent || ""
      ).trim();

      function update(announce = false) {
        const currentValue = select.value;
        const currentLabel = (
          select.selectedOptions[0]?.textContent || ""
        ).trim();

        const changed = currentValue !== lastValue;
        const renamed = currentLabel !== lastLabel;
        const hasValue = Boolean(currentValue);
        const fromPopup = Boolean(
          picker && !picker.hidden
        );

        lastValue = currentValue;
        lastLabel = currentLabel;

        if (notice) {
          notice.textContent =
            announce && renamed && !changed
              ? `Empty Bag updated: ${currentLabel}. This product's selected bag is unchanged.`
              : hasValue
                ? `Selected: ${currentLabel}. Click Submit Product / Apply Changes to save this relationship.`
                : "No Empty Bag selected. Submit the product to save this change.";

          if (announce && (changed || renamed)) {
            show(notice, true);
          }
        }

        if (announce && changed) {
          const field = select.closest(".rmd-field");

          if (field?.classList.contains("has-error")) {
            field.classList.remove("has-error");

            field.querySelector(
              ".rmd-field-error-message"
            )?.remove();

            select.removeAttribute("aria-invalid");
          }

          // The popup shows its own CRUD success/error messages.
          // Avoid a second notification replacing the popup message.
          if (!fromPopup) {
            toast(
              hasValue
                ? `Selected ${currentLabel}. Submit the product to save this Empty Bag.`
                : "Empty Bag selection cleared. Submit the product to save.",
              false
            );
          }
        }
      }

      select.addEventListener(
        "change",
        () => update(true)
      );

      update(false);

      const pickerError = $("rmdBagError");

      if (
        pickerError &&
        typeof MutationObserver !== "undefined"
      ) {
        const observer = new MutationObserver(() => {
          if (
            !pickerError.hidden &&
            picker &&
            !picker.hidden
          ) {
            const detail = $("rmdBagErrorText")
              ?.textContent?.trim();

            toast(
              detail || "Unable to load Empty Bags.",
              true
            );
          }
        });

        observer.observe(pickerError, {
          attributes: true,
          attributeFilter: ["hidden"]
        });

        state.bagErrorObserver = observer;
      }
    }

    function announceServerError() {
      if (mode !== "form") return;

      const host = $("rmdToast");

      if (
        !host ||
        host.hidden ||
        !host.classList.contains("is-error")
      ) {
        return;
      }

      const message =
        host.querySelector(".rmd-toast-copy span")
          ?.textContent?.trim() ||
        $("rmdFormError")?.textContent?.trim();

      if (message) {
        toast(message, true);
      }
    }

    function saving(button, busy) {
      if (!button) return;

      button.disabled = busy;

      if (busy) {
        button.setAttribute("aria-busy", "true");
      } else {
        button.removeAttribute("aria-busy");
      }

      show(
        button.querySelector(".rmd-button-spinner"),
        busy
      );
    }

    async function submitForm(event) {
      event.preventDefault();
      event.stopPropagation();

      const form = $("rmdForm");

      if (!form) return;

      const button = $("rmdSubmit");

      if (button?.disabled) return;

      clearFieldErrors(form);

      if (!validateForm(form)) return;

      const body = new FormData(form);

      if (!root.dataset.recordId) {
        body.delete("id");
      }

      body.delete("company");
      body.delete("created_by_username");
      body.delete("updated_by_username");

      saving(button, true);

      try {
        const result = await apiJSON(
          form.action || route("save/"),
          {
            method: "POST",
            body
          }
        );

        toast(
          result.message || "Record saved successfully."
        );

        const next = new URL(
          root.dataset.listUrl || "./",
          window.location.origin
        );

        next.searchParams.set(
          "result",
          root.dataset.recordId
            ? "updated"
            : "created"
        );

        window.location.assign(next.toString());
      } catch (error) {
        explainErrors(
          form,
          error.message || "Unable to save record.",
          error.fields || {}
        );
      } finally {
        saving(button, false);
      }
    }

    function updateInlineUnit() {
      const unit = $("rmdUnit");
      const panel = $("rmdInlineUnit");

      if (!unit || !panel) return;

      const active = unit.value === "__new__";

      show(panel, active);

      panel.querySelectorAll("input").forEach((input) => {
        input.required = active;

        if (!active) {
          input.value = "";
        }
      });

      const note = $("rmdUnitMessage");

      if (active && note) {
        note.textContent =
          "Submit new unit first, or submit the product to save both together.";
      }
    }

    async function submitNewUnit() {
      const unitSelect = $("rmdUnit");
      const name = $("rmdNewUnitName");
      const symbol = $("rmdNewUnitSymbol");
      const button = $("rmdAddUnit");

      if (
        !button ||
        !unitSelect ||
        unitSelect.value !== "__new__"
      ) {
        return;
      }

      const form = $("rmdForm");

      clearFieldErrors(form);

      const errors = {};

      if (!name?.value.trim()) {
        errors.new_unit_name = [
          "Unit name is required."
        ];
      }

      if (!symbol?.value.trim()) {
        errors.new_unit_symbol = [
          "Unit symbol is required."
        ];
      }

      if (Object.keys(errors).length) {
        explainErrors(
          form,
          "Complete both unit fields before submitting.",
          errors
        );

        return;
      }

      saving(button, true);

      try {
        const body = new FormData();

        body.set(
          "name",
          name.value.trim()
        );

        body.set(
          "symbol",
          symbol.value.trim()
        );

        body.set(
          "is_active",
          "true"
        );

        const result = await apiJSON(
          `${base}units/save/`,
          {
            method: "POST",
            body
          }
        );

        if (!isValidId(result.item?.id)) {
          throw new Error(
            "Unit saved but the server did not return its ID. Reload the page."
          );
        }

        const item = result.item;

        unitSelect.add(
          new Option(
            `${item.name} (${item.symbol || ""})`,
            String(item.id)
          )
        );

        unitSelect.value = String(item.id);

        unitSelect.dispatchEvent(
          new Event("change", {
            bubbles: true
          })
        );

        name.value = "";
        symbol.value = "";

        const note = $("rmdUnitMessage");

        if (note) {
          note.textContent =
            `Unit ${item.name} saved and selected. You can now submit the product.`;
        }

        toast(
          result.message || "New unit created successfully."
        );
      } catch (error) {
        explainErrors(
          form,
          error.message || "Unable to create unit.",
          error.fields || {}
        );
      } finally {
        saving(button, false);
      }
    }

    function enhanceSelect(select, index) {
      if (select.dataset.enhanced === "1") return;

      select.dataset.enhanced = "1";

      const wrapper = document.createElement("div");
      wrapper.className = "rmd-select";

      select.before(wrapper);
      wrapper.append(select);

      select.classList.add("rmd-native-select");
      select.tabIndex = -1;
      select.setAttribute("aria-hidden", "true");

      const button = document.createElement("button");
      button.type = "button";
      button.className = "rmd-select-button";
      button.setAttribute("role", "combobox");
      button.setAttribute("aria-expanded", "false");
      button.setAttribute("aria-haspopup", "listbox");

      const label = document.createElement("span");
      label.className = "rmd-select-caption";

      const caret = document.createElement("span");
      caret.innerHTML = ICONS.chevron;

      button.append(label, caret);
      wrapper.append(button);

      const panel = document.createElement("div");
      panel.className = "rmd-select-panel";
      panel.hidden = true;

      let filter = null;

      if (select.dataset.rmdSearchable !== "false") {
        filter = document.createElement("input");
        filter.type = "search";
        filter.className = "rmd-select-search";
        filter.placeholder = "Search options...";

        filter.setAttribute(
          "aria-label",
          "Search dropdown options"
        );

        panel.append(filter);
      }

      const list = document.createElement("div");
      list.className = "rmd-select-options";
      list.id = `rmdSelectChoices${index}`;
      list.setAttribute("role", "listbox");

      panel.append(list);
      wrapper.append(panel);

      button.setAttribute("aria-controls", list.id);

      let indexNow = 0;

      const choices = () => [
        ...list.querySelectorAll("[data-select-value]")
      ];

      function sync() {
        label.textContent =
          select.selectedOptions[0]
            ?.textContent?.trim() || "Select";

        label.title = label.textContent;
        button.disabled = select.disabled;
      }

      function close(focusButton = false) {
        show(panel, false);
        button.setAttribute("aria-expanded", "false");

        if (state.dropdown?.wrapper === wrapper) {
          state.dropdown = null;
        }

        if (focusButton) {
          button.focus();
        }
      }

      function highlight(next) {
        const items = choices();

        if (!items.length) return;

        indexNow = (
          next + items.length
        ) % items.length;

        items.forEach((item, i) => {
          item.classList.toggle(
            "is-highlighted",
            i === indexNow
          );
        });

        items[indexNow].scrollIntoView({
          block: "nearest"
        });
      }

      function render(filterText = "") {
        list.replaceChildren();

        const search = filterText
          .trim()
          .toLocaleLowerCase();

        const matches = [...select.options].filter(
          (option) =>
            !option.disabled &&
            option.textContent
              .toLocaleLowerCase()
              .includes(search)
        );

        matches.forEach((option) => {
          const item = document.createElement("button");

          item.type = "button";
          item.className = "rmd-option";
          item.dataset.selectValue = option.value;
          item.setAttribute("role", "option");

          item.setAttribute(
            "aria-selected",
            String(option.value === select.value)
          );

          item.textContent =
            option.textContent.trim();

          if (option.value === select.value) {
            item.classList.add("is-selected");
          }

          item.addEventListener("click", () => {
            select.value = option.value;

            select.dispatchEvent(
              new Event("change", {
                bubbles: true
              })
            );

            sync();
            close(true);
          });

          list.append(item);
        });

        if (!matches.length) {
          const empty = document.createElement("div");

          empty.className = "rmd-option-empty";
          empty.textContent = "No matching options";

          list.append(empty);
        }

        indexNow = Math.max(
          0,
          matches.findIndex(
            (item) => item.value === select.value
          )
        );

        highlight(indexNow);
      }

      function open() {
        state.dropdown?.close();

        state.dropdown = {
          wrapper,
          close
        };

        show(panel, true);

        button.setAttribute(
          "aria-expanded",
          "true"
        );

        if (filter) {
          filter.value = "";
        }

        render();
        (filter || button).focus();
      }

      button.addEventListener(
        "click",
        () => panel.hidden
          ? open()
          : close()
      );

      filter?.addEventListener(
        "input",
        () => render(filter.value)
      );

      select.addEventListener("change", sync);

      wrapper.addEventListener("keydown", (event) => {
        if (
          event.key === "Escape" &&
          !panel.hidden
        ) {
          event.preventDefault();
          close(true);
        } else if (
          event.key === "ArrowDown" ||
          event.key === "ArrowUp"
        ) {
          event.preventDefault();

          if (panel.hidden) {
            open();
          } else {
            highlight(
              indexNow +
              (event.key === "ArrowDown" ? 1 : -1)
            );
          }
        } else if (
          event.key === "Enter" &&
          !panel.hidden
        ) {
          event.preventDefault();
          choices()[indexNow]?.click();
        } else if (
          event.key === "Tab" &&
          !panel.hidden
        ) {
          close();
        }
      });

      if (select.id) {
        const inputLabel = [
          ...root.querySelectorAll("label[for]")
        ].find(
          (element) => element.htmlFor === select.id
        );

        inputLabel?.addEventListener("click", (event) => {
          event.preventDefault();
          button.focus();
        });
      }

      sync();
    }

    function statusMarkup(active) {
      return `
        <span class="rmd-status${active ? "" : " is-off"}">
          ${active ? "Active" : "Inactive"}
        </span>
      `;
    }

    function editURL(id) {
      return (
        root.dataset.editUrl || ""
      ).replace(
        "999999999",
        String(id)
      );
    }

    function actions(item, mobile = false) {
      const id = Number(item.id);
      const tooltip = (label) => `data-tooltip="${label}" aria-label="${label}"${root.classList.contains("rmd-list-glass") ? "" : ` title="${label}"`}`;
      let html = `
        <button type="button" class="rmd-icon-btn" data-rmd-action="details"
          data-id="${id}" ${tooltip("View record")} aria-haspopup="dialog" aria-controls="rmdViewModal">
          ${ICONS.view}
        </button>`;
      if (can.edit) {
        html += `<a class="rmd-icon-btn" href="${escapeHTML(editURL(id))}"
          hx-boost="false" ${tooltip("Edit record")}>${ICONS.edit}</a>`;
      }
      if (can.delete && !ratePage) {
        html += `<button class="rmd-icon-btn is-danger" type="button"
          data-rmd-action="delete" data-id="${id}" ${tooltip("Delete record")}
          aria-haspopup="dialog">${ICONS.delete}</button>`;
      }
      return `<div class="${mobile ? "rmd-card-actions" : "rmd-row-actions"}">${html}</div>`;
    }

    function cells(item) {
      const name = escapeHTML(item.name || "—");
      const code = escapeHTML(item.code || "");

      const author = escapeHTML(
        item.created_by_username || "Legacy record"
      );

      const title = `
        <strong class="rmd-row-title">
          ${name}
        </strong>
        ${
          code
            ? `<small class="rmd-row-subtitle">${code}</small>`
            : ""
        }
      `;

      if (kind === "categories") {
        return [
          title,
          escapeHTML(valueText(item, "product_type")),
          statusMarkup(item.is_active),
          author
        ];
      }

      if (kind === "products") {
        return [
          title,
          `
            ${escapeHTML(item.category_label || "—")}
            <small class="rmd-row-subtitle">
              ${escapeHTML(item.unit_label || "—")}
            </small>
          `,
          statusMarkup(item.is_active),
          author
        ];
      }

      if (ratePage) {
        return [
          title,
          escapeHTML(item.category_label || "—"),
          escapeHTML(item.unit_label || "—"),
          escapeHTML(
            valueText(
              item,
              kind === "sales-rates"
                ? "sales_rate"
                : "purchase_rate"
            )
          ),
          author
        ];
      }

      if (kind === "godowns") {
        return [
          escapeHTML(item.number || "—") +
            `
              <small class="rmd-row-subtitle">
                ${name}
              </small>
            `,
          escapeHTML(item.address || "—"),
          escapeHTML(item.incharge || "—"),
          statusMarkup(item.is_active),
          author
        ];
      }

      return [
        title,
        `
          ${escapeHTML(item.phone || "—")}
          <small class="rmd-row-subtitle">
            ${escapeHTML(item.email || "")}
          </small>
        `,
        statusMarkup(item.is_active),
        author
      ];
    }

    function detailMarkup(item) {
      return COLUMNS[kind].map(
        ([key, label]) => `
          <div class="rmd-detail-field">
            <dt>${escapeHTML(label)}</dt>
            <dd>${escapeHTML(valueText(item, key))}</dd>
          </div>
        `
      ).join("");
    }

    function renderRecord(item, serial) {
      const id = Number(item.id);
      const values = cells(item);
      const row = document.createElement("tr");
      row.dataset.recordId = String(id);
      row.innerHTML = `<td class="rmd-sl-cell">${serial}</td>` +
        values.map((value) => `<td>${value}</td>`).join("") +
        `<td>${actions(item)}</td>`;
      $("rmdRows").append(row);

      // The card displays all desktop fields. The View dialog exposes the
      // remaining record fields without a second expandable row or card.
      const card = document.createElement("article");
      card.className = "rmd-card";
      card.dataset.recordId = String(id);
      const code = item.code || item.number || "";
      const fields = HEADERS[kind].slice(1).map((label, index) => {
        if (label === "Status") return ""; // already visible in the card header
        return `<div><dt>${escapeHTML(label)}</dt><dd>${values[index + 1]}</dd></div>`;
      }).join("");
      card.innerHTML = `
        <div class="rmd-card-head">
          <div class="min-w-0">
            <small>SL No. ${serial}</small>
            <strong>${escapeHTML(item.name || "—")}</strong>
            ${code ? `<small>${escapeHTML(code)}</small>` : ""}
          </div>
          ${item.is_active == null ? "" : statusMarkup(item.is_active)}
        </div>
        <dl class="rmd-card-fields">${fields}</dl>
        ${actions(item, true)}`;
      $("rmdCards").append(card);
    }

    function updateSearchButtons() {
      const input = $("rmdSearch");
      if (!input) return;
      const pending = input.value.trim().slice(0, 100);
      show($("rmdClearSearch"), Boolean(input.value));
      const searchButton = $("rmdSearchButton");
      const resetButton = $("rmdResetSearch");
      if (searchButton) searchButton.disabled = false;
      if (resetButton) resetButton.disabled = false;
      input.dataset.filterPending = String(pending !== state.query);
    }

    // Only a deliberate search/reset commits a new query. Internal refreshes
    // (for example after deletion) keep the last applied filter.
    function applySearch(query = $("rmdSearch").value) {
      closeSuggestions();
      state.query = String(query).trim().slice(0, 100);
      updateSearchButtons();
      resetList();
    }

    function resetList() {
      state.generation++;
      state.controller?.abort();
      state.controller = null;
      state.loading = false;
      state.page = 1;
      state.hasMore = true;
      state.items.clear();
      $("rmdRows").replaceChildren();
      $("rmdCards").replaceChildren();
      $("rmdHead").innerHTML = `<tr>${["SL No.", ...HEADERS[kind], "Actions"].map(
        (title, i) => `<th scope="col"${i === 0 ? ' class="rmd-sl-cell"' : ""}>${escapeHTML(title)}</th>`
      ).join("")}</tr>`;
      if ($("rmdCount")) $("rmdCount").hidden = true;
      show($("rmdEmpty"), false);
      show($("rmdError"), false);
      show($("rmdEnd"), false);
      show($("rmdLoadMore"), false);
      show($("rmdLoading"), true);
      loadNext();
    }

    async function loadNext() {
      if (
        !root.isConnected ||
        state.loading ||
        !state.hasMore ||
        !state.page ||
        !$("rmdError").hidden
      ) {
        return;
      }

      state.loading = true;

      const token = state.generation;
      const page = state.page;
      const controller = new AbortController();

      state.controller = controller;
      show($("rmdLoading"), true);

      try {
        const params = new URLSearchParams({
          q: state.query,
          status: state.status,
          sort: state.sort,
          page: String(page)
        });

        const payload = await apiJSON(
          `${route("data/")}?${params}`,
          {
            signal: controller.signal
          }
        );

        if (token !== state.generation) return;

        if (!Array.isArray(payload.items)) {
          throw new Error(
            "Invalid register response."
          );
        }

        for (const item of payload.items) {
          if (
            !isValidId(item.id) ||
            state.items.has(Number(item.id))
          ) {
            continue;
          }

          state.items.set(
            Number(item.id),
            item
          );

          renderRecord(item, state.items.size);
        }

        state.hasMore = Boolean(payload.has_more);

        const next = Number(payload.next_page);

        state.page =
          state.hasMore &&
          Number.isSafeInteger(next) &&
          next > page
            ? next
            : null;

        if (!state.page) state.hasMore = false;


        show(
          $("rmdEmpty"),
          state.items.size === 0
        );

        show(
          $("rmdEnd"),
          !state.hasMore && state.items.size > 0
        );

        show(
          $("rmdLoadMore"),
          state.hasMore && !state.observer
        );
      } catch (error) {
        if (
          token === state.generation &&
          error.name !== "AbortError"
        ) {
          show($("rmdError"), true);

          toast(
            error.message || "Unable to load records.",
            true
          );
        }
      } finally {
        if (token === state.generation) {
          state.loading = false;

          show($("rmdLoading"), false);

          if (
            root.isConnected &&
            state.hasMore &&
            state.observer &&
            $("rmdError").hidden &&
            $("rmdSentinel").getBoundingClientRect().top <
              window.innerHeight + 250
          ) {
            queueMicrotask(loadNext);
          }
        }
      }
    }

    function closeSuggestions() {
      clearTimeout(state.suggestionTimer);
      state.suggestionOpen = false;
      state.suggestionGeneration++;
      state.suggestionController?.abort();
      state.suggestionController = null;
      state.suggestionLoading = false;
      state.suggestionIndex = -1;
      show($("rmdSuggestions"), false);
      const search = $("rmdSearch");
      search?.setAttribute("aria-expanded", "false");
      search?.removeAttribute("aria-activedescendant");
    }

    function highlightSuggestion(index, scroll = true) {
      const options = [...$("rmdSuggestions").querySelectorAll("[data-suggestion-id]")];
      state.suggestionIndex = options.length ? Math.max(-1, Math.min(index, options.length - 1)) : -1;
      options.forEach((option, i) => {
        const active = i === state.suggestionIndex;
        option.classList.toggle("is-highlighted", active);
        option.setAttribute("aria-selected", String(active));
      });
      const chosen = options[state.suggestionIndex];
      if (chosen) {
        $("rmdSearch").setAttribute("aria-activedescendant", chosen.id);
        if (scroll) chosen.scrollIntoView({ block: "nearest" });
      } else {
        $("rmdSearch").removeAttribute("aria-activedescendant");
      }
    }

    function renderSuggestions() {
      const host = $("rmdSuggestions");
      if (!host || !state.suggestionOpen) return;
      const top = host.scrollTop;
      const fragment = document.createDocumentFragment();
      const caption = document.createElement("div");
      caption.className = "rmd-suggestions-caption";
      caption.setAttribute("role", "presentation");
      caption.textContent = state.suggestionQuery ? "Matching records · Select, then Search" : "Available records · Select, then Search";
      fragment.append(caption);
      for (const item of state.suggestions.values()) {
        const button = document.createElement("button");
        button.type = "button";
        button.className = "rmd-suggestion";
        button.dataset.suggestionId = String(item.id);
        button.id = `rmdSuggestion${Number(item.id)}`;
        button.setAttribute("role", "option");
        button.setAttribute("aria-selected", "false");
        button.tabIndex = -1;
        const title = document.createElement("strong");
        title.textContent = item.name || item.number || "Record";
        const subtitle = document.createElement("small");
        subtitle.textContent = [item.code || item.number, item.category_label, item.created_by_username].filter(Boolean).join(" · ") || "Master Data";
        button.append(title, subtitle);
        // Keep input focus while selecting an option with a pointer.
        button.addEventListener("mousedown", (event) => event.preventDefault());
        button.addEventListener("click", () => {
          $("rmdSearch").value = item.name || item.number || "";
          updateSearchButtons();
          closeSuggestions();
        });
        fragment.append(button);
      }
      if (state.suggestionLoading) {
        const loading = document.createElement("div");
        loading.className = "rmd-suggestion-loading";
        loading.setAttribute("role", "status");
        loading.textContent = "Loading suggestions…";
        fragment.append(loading);
      } else if (state.suggestionError) {
        const error = document.createElement("div");
        error.className = "rmd-suggestion-empty";
        error.textContent = state.suggestionError;
        const retry = document.createElement("button");
        retry.type = "button";
        retry.className = "rmd-suggestion-footer-btn";
        retry.textContent = "Retry";
        retry.addEventListener("mousedown", (event) => event.preventDefault());
        retry.addEventListener("click", () => loadSuggestions());
        fragment.append(error, retry);
      } else if (!state.suggestions.size) {
        const empty = document.createElement("p");
        empty.className = "rmd-suggestion-empty";
        empty.textContent = "No matching records";
        fragment.append(empty);
      }
      if (state.suggestionHasMore && !state.suggestionLoading && !state.suggestionError) {
        const more = document.createElement("button");
        more.type = "button";
        more.className = "rmd-suggestion-footer-btn";
        more.textContent = "Load more results";
        more.addEventListener("mousedown", (event) => event.preventDefault());
        more.addEventListener("click", () => loadSuggestions(true));
        fragment.append(more);
      }
      host.replaceChildren(fragment);
      host.scrollTop = top;
      host.setAttribute("aria-busy", String(state.suggestionLoading));
      highlightSuggestion(state.suggestionIndex, false);
    }

    function prepareSuggestions() {
      state.suggestionGeneration++;
      state.suggestionController?.abort();
      state.suggestionController = null;
      state.suggestionQuery = $("rmdSearch").value.trim().slice(0, 100);
      state.suggestions.clear();
      state.suggestionPage = 1;
      state.suggestionHasMore = true;
      state.suggestionLoading = false;
      state.suggestionError = "";
      state.suggestionIndex = -1;
      $("rmdSuggestions").scrollTop = 0;
    }

    async function loadSuggestions(append = false) {
      if (!state.suggestionOpen || !root.isConnected) return;
      if (!append) prepareSuggestions();
      if (state.suggestionLoading || !state.suggestionHasMore || !state.suggestionPage || state.suggestionError) return;
      const token = state.suggestionGeneration;
      const page = state.suggestionPage;
      const query = state.suggestionQuery;
      state.suggestionLoading = true;
      const controller = new AbortController();
      state.suggestionController = controller;
      renderSuggestions();
      try {
        // Reuse the existing paginated list API; the dedicated suggestions
        // endpoint does not return all records for an empty search.
        const params = new URLSearchParams({ page: String(page), q: query, status: "all", sort: "name" });
        const result = await apiJSON(`${route("data/")}?${params}`, { signal: controller.signal });
        if (token !== state.suggestionGeneration || !state.suggestionOpen || $("rmdSearch").value.trim().slice(0, 100) !== query) return;
        if (!Array.isArray(result.items)) throw new Error("Invalid suggestions response.");
        for (const item of result.items) {
          if (isValidId(item.id)) state.suggestions.set(Number(item.id), item);
        }
        const next = Number(result.next_page);
        state.suggestionPage = result.has_more && Number.isSafeInteger(next) && next > page ? next : null;
        state.suggestionHasMore = Boolean(state.suggestionPage);
      } catch (error) {
        if (error.name !== "AbortError" && token === state.suggestionGeneration) {
          state.suggestionError = error.message || "Unable to load suggestions.";
        }
      } finally {
        if (token === state.suggestionGeneration) {
          state.suggestionLoading = false;
          renderSuggestions();
        }
      }
    }

    // On small screens the search buttons stack below the input. Open the
    // dropdown below both controls so Search and Reset remain clickable.
    function positionSuggestions() {
      const host = $("rmdSuggestions");
      const wrap = $("rmdSearch")?.closest(".rmd-search-wrap");
      const controls = root.querySelector(".rmd-search-actions");
      if (!host || !wrap || !controls) return;
      const inputRect = wrap.getBoundingClientRect();
      const actionRect = controls.getBoundingClientRect();
      const stacked = actionRect.top >= inputRect.bottom - 2;
      host.style.top = stacked ? `${Math.max(0, actionRect.bottom - inputRect.top) + 6}px` : "";
    }

    function openSuggestions() {
      if (state.suggestionOpen) return;
      state.suggestionOpen = true;
      positionSuggestions();
      show($("rmdSuggestions"), true);
      $("rmdSearch").setAttribute("aria-expanded", "true");
      loadSuggestions();
    }

    function scheduleSuggestions() {
      clearTimeout(state.suggestionTimer);
      state.suggestionOpen = true;
      positionSuggestions();
      show($("rmdSuggestions"), true);
      $("rmdSearch").setAttribute("aria-expanded", "true");
      prepareSuggestions();
      state.suggestionLoading = true;
      renderSuggestions();
      state.suggestionTimer = setTimeout(() => {
        if (state.suggestionOpen) loadSuggestions();
      }, 210);
    }

    function auditFields(names) {
      if (!Array.isArray(names) || !names.length) {
        return "—";
      }

      return `
        <details class="rmd-audit-changes">
          <summary>
            ${names.length} field${names.length === 1 ? "" : "s"} changed
          </summary>

          <div class="rmd-audit-tags">
            ${names.map(
              (field) => `
                <span class="rmd-audit-tag">
                  ${escapeHTML(field.replace(/_/g, " "))}
                </span>
              `
            ).join("")}
          </div>
        </details>
      `;
    }

    function renderAudit(event) {
      const date = new Date(event.date);

      const stamp = Number.isFinite(date.getTime())
        ? `
          <time class="rmd-audit-time">
            <strong>
              ${escapeHTML(date.toLocaleDateString())}
            </strong>
            <span>
              ${escapeHTML(date.toLocaleTimeString())}
            </span>
          </time>
        `
        : "—";

      const action = escapeHTML(
        event.action || "—"
      );

      const record = escapeHTML(
        event.record_label || "—"
      );

      const username = escapeHTML(
        event.username || "—"
      );

      const changes = auditFields(
        event.changed_fields
      );

      const row = document.createElement("tr");

      row.innerHTML = `
        <td>${action}</td>
        <td>${record}</td>
        <td>${username}</td>
        <td>${changes}</td>
        <td>${stamp}</td>
      `;

      $("rmdAuditRows")?.append(row);

      const card = document.createElement("article");

      card.className = "rmd-card rmd-audit-card";

      card.innerHTML = `
        <div class="rmd-card-head">
          <strong>${record}</strong>
          <span>${action}</span>
        </div>

        <dl class="rmd-card-fields">
          <div>
            <dt>User</dt>
            <dd>${username}</dd>
          </div>
          <div>
            <dt>When</dt>
            <dd>${stamp}</dd>
          </div>
        </dl>

        ${changes}
      `;

      $("rmdAuditCards").append(card);
    }

    function resetAudit() {
      state.auditGeneration++;
      state.auditController?.abort();

      state.auditStarted = false;
      state.auditPage = 1;
      state.auditHasMore = true;
      state.auditLoading = false;
      state.auditItems.clear();

      $("rmdAuditRows")?.replaceChildren();
      $("rmdAuditCards").replaceChildren();

      show($("rmdAuditError"), false);
      show($("rmdAuditMore"), false);
      show($("rmdAuditEmpty"), false);
      show($("rmdAuditEnd"), false);
      show($("rmdAuditLoading"), false);

      if ($("rmdActivityDetails")?.open) {
        loadAudit();
      }
    }

    async function loadAudit() {
      if (
        !root.isConnected ||
        !root.dataset.audit ||
        !$("rmdActivityDetails")?.open ||
        !$("rmdAuditError")?.hidden ||
        state.auditLoading ||
        !state.auditHasMore ||
        !state.auditPage
      ) {
        return;
      }

      state.auditLoading = true;
      state.auditStarted = true;

      const token = state.auditGeneration;
      const page = state.auditPage;
      const controller = new AbortController();

      state.auditController = controller;

      show($("rmdAuditLoading"), true);

      try {
        const params = new URLSearchParams({
          kind,
          page: String(page)
        });

        const data = await apiJSON(
          `${root.dataset.audit}?${params}`,
          {
            signal: controller.signal
          }
        );

        if (token !== state.auditGeneration) return;

        if (!Array.isArray(data.items)) throw new Error("Invalid activity response.");
        for (const item of data.items) {
          if (
            !isValidId(item.id) ||
            state.auditItems.has(Number(item.id))
          ) {
            continue;
          }

          state.auditItems.add(Number(item.id));
          renderAudit(item);
        }

        state.auditHasMore =
          Boolean(data.has_more);

        const next = Number(data.next_page);

        state.auditPage =
          state.auditHasMore &&
          Number.isSafeInteger(next) &&
          next > page
            ? next
            : null;

        if (!state.auditPage) {
          state.auditHasMore = false;
        }

        show(
          $("rmdAuditEmpty"),
          state.auditItems.size === 0
        );

        show(
          $("rmdAuditMore"),
          state.auditHasMore
        );
        show($("rmdAuditEnd"), !state.auditHasMore && state.auditItems.size > 0);
      } catch (error) {
        if (
          token === state.auditGeneration &&
          error.name !== "AbortError"
        ) {
          show($("rmdAuditError"), true);

          toast(
            error.message || "Unable to load activity.",
            true
          );
        }
      } finally {
        if (token === state.auditGeneration) {
          state.auditLoading = false;
          show($("rmdAuditLoading"), false);
          const sentinel = $("rmdAuditSentinel");
          if (state.auditObserver && state.auditHasMore && $("rmdActivityDetails")?.open &&
              $("rmdAuditError")?.hidden && sentinel &&
              sentinel.getBoundingClientRect().top < window.innerHeight + 250) {
            queueMicrotask(loadAudit);
          }
        }
      }
    }

    function openView(item, trigger) {
      const modal = $("rmdViewModal");
      const fields = $("rmdViewFields");
      if (!modal || !fields) {
        toast("The updated Master Data template is required to view record details.", true);
        return;
      }
      if (modal.open || state.deleting) return;
      $("rmdViewTitle").textContent = item.name || item.number || "Record details";
      $("rmdViewSubtitle").textContent = [$("rmdListTitle")?.textContent?.trim(), item.code || item.number, root.dataset.company].filter(Boolean).join(" · ");
      fields.innerHTML = detailMarkup(item);
      const edit = $("rmdViewEdit");
      if (edit) {
        if (can.edit && editURL(item.id)) edit.href = editURL(item.id);
        show(edit, can.edit && Boolean(editURL(item.id)));
      }
      state.viewPreviousFocus = trigger || document.activeElement;
      state.viewPreviousOverflow = document.body.style.overflow;
      if (typeof modal.showModal !== "function") {
        toast("Record details require a browser with dialog support.", true);
        return;
      }
      modal.showModal();
      state.viewLocked = true;
      document.body.style.overflow = "hidden";
      modal.querySelector("[data-rmd-view-close]")?.focus();
    }

    function releaseView() {
      if (!state.viewLocked) return;
      state.viewLocked = false;
      document.body.style.overflow = state.viewPreviousOverflow;
      if (state.viewPreviousFocus?.isConnected) state.viewPreviousFocus.focus({ preventScroll: true });
      state.viewPreviousFocus = null;
    }

    function initView() {
      const modal = $("rmdViewModal");
      if (!modal) return;
      modal.addEventListener("close", releaseView);
      modal.addEventListener("click", (event) => {
        if (event.target !== modal) return;
        const rect = modal.getBoundingClientRect();
        if (event.clientX < rect.left || event.clientX > rect.right || event.clientY < rect.top || event.clientY > rect.bottom) modal.close();
      });
    }

    function closeDelete(force = false) {
      if (!state.deleting || (!force && $("rmdDeleteConfirm")?.disabled)) return;
      show($("rmdDeleteModal"), false);
      document.body.style.overflow = state.previousOverflow;
      state.deleting = null;
      show($("rmdDeleteError"), false);
      state.previousFocus?.focus?.({ preventScroll: true });
      state.previousFocus = null;
    }

    function askDelete(item) {
      if (!can.delete || ratePage || !$("rmdDeleteModal") || state.deleting || $("rmdViewModal")?.open) return;
      state.deleting = item;
      state.previousFocus = document.activeElement;
      state.previousOverflow = document.body.style.overflow;
      $("rmdDeleteMessage").textContent = `Delete “${item.name || item.number}”? Username and record details remain in Activity History.`;
      show($("rmdDeleteError"), false);
      show($("rmdDeleteModal"), true);
      document.body.style.overflow = "hidden";
      $("rmdDeleteModal").querySelector(".rmd-modal-actions [data-rmd-delete-close]")?.focus();
    }

    async function deleteRecord() {
      if (!state.deleting) return;

      const button = $("rmdDeleteConfirm");
      if (button?.disabled) return;

      saving(button, true);

      try {
        const response = await apiJSON(
          route(`${Number(state.deleting.id)}/delete/`),
          {
            method: "POST",
            body: new FormData()
          }
        );

        closeDelete(true);

        toast(
          response.message || "Record deleted successfully."
        );

        resetList();
        resetAudit();
      } catch (error) {
        $("rmdDeleteError").textContent = error.message;

        show($("rmdDeleteError"), true);

        toast(error.message, true);
      } finally {
        saving(button, false);
      }
    }

    function initList() {
      const search = $("rmdSearch");
      const clear = $("rmdClearSearch");
      const host = $("rmdSuggestions");
      if (!search || !host) return;
      initView();
      updateSearchButtons();
      search.addEventListener("focus", openSuggestions);
      search.addEventListener("click", openSuggestions);
      search.addEventListener("input", () => {
        updateSearchButtons();
        scheduleSuggestions();
      });
      search.addEventListener("keydown", (event) => {
        if (event.isComposing) return;
        if (event.key === "Escape") {
          event.preventDefault();
          closeSuggestions();
          return;
        }
        if (event.key === "Tab") {
          closeSuggestions();
          return;
        }
        if (event.key === "Enter") {
          event.preventDefault();
          const chosen = state.suggestionOpen ? host.querySelectorAll("[data-suggestion-id]")[state.suggestionIndex] : null;
          if (chosen) chosen.click();
          else applySearch(); // Keyboard equivalent of clicking Search.
          return;
        }
        if (event.key === "ArrowDown" || event.key === "ArrowUp") {
          event.preventDefault();
          if (!state.suggestionOpen) { openSuggestions(); return; }
          const options = host.querySelectorAll("[data-suggestion-id]");
          if (!options.length) return;
          if (event.key === "ArrowDown" && state.suggestionIndex === options.length - 1 && state.suggestionHasMore) {
            loadSuggestions(true);
            return;
          }
          const next = state.suggestionIndex < 0 ? (event.key === "ArrowDown" ? 0 : options.length - 1) :
            (state.suggestionIndex + (event.key === "ArrowDown" ? 1 : -1) + options.length) % options.length;
          highlightSuggestion(next);
        }
      });
      clear?.addEventListener("click", () => {
        search.value = "";
        updateSearchButtons();
        if (document.activeElement !== search) search.focus();
        scheduleSuggestions(); // Clearing text does not clear the applied filter.
      });
      $("rmdSearchButton")?.addEventListener("click", () => applySearch());
      $("rmdResetSearch")?.addEventListener("click", () => {
        search.value = "";
        applySearch("");
      });
      state.outsideSearch = (event) => {
        if (!event.target.closest?.(".rmd-search-wrap") || !root.contains(event.target)) closeSuggestions();
      };
      document.addEventListener("pointerdown", state.outsideSearch);
      if ("ResizeObserver" in window) {
        state.suggestionResize = new ResizeObserver(() => {
          if (state.suggestionOpen) positionSuggestions();
        });
        const toolbar = search.closest(".rmd-search-toolbar");
        if (toolbar) state.suggestionResize.observe(toolbar);
      }
      host.addEventListener("scroll", () => {
        if (state.suggestionOpen && !state.suggestionLoading && !state.suggestionError && state.suggestionHasMore &&
            host.scrollHeight - host.clientHeight - host.scrollTop < 90) loadSuggestions(true);
      }, { passive: true });
      // Legacy templates can still use their existing optional controls.
      $("rmdStatus")?.addEventListener("change", (event) => {
        state.status = event.target.value;
        resetList();
      });
      $("rmdSort")?.addEventListener("change", (event) => {
        state.sort = event.target.value;
        resetList();
      });
      $("rmdRetry")?.addEventListener("click", () => {
        show($("rmdError"), false);
        loadNext();
      });
      $("rmdLoadMore")?.addEventListener("click", loadNext);
      root.addEventListener("click", (event) => {
        if (event.target.closest("[data-rmd-delete-close]")) {
          closeDelete();
          return;
        }
        const button = event.target.closest("[data-rmd-action]");
        if (!button) return;
        const item = state.items.get(Number(button.dataset.id));
        if (!item) return;
        if (button.dataset.rmdAction === "delete") askDelete(item);
        else if (button.dataset.rmdAction === "details") openView(item, button);
      });
      $("rmdDeleteConfirm")?.addEventListener("click", deleteRecord);
      state.modalKeydown = (event) => {
        if (!state.deleting || !$("rmdDeleteModal") || $("rmdDeleteModal").hidden) return;
        if (event.key === "Escape") {
          event.preventDefault();
          closeDelete();
        } else if (event.key === "Tab") {
          const items = [...$("rmdDeleteModal").querySelectorAll("button:not([disabled]), a[href]")];
          if (!items.length) { event.preventDefault(); return; }
          const first = items[0], last = items[items.length - 1];
          if (event.shiftKey && (document.activeElement === first || !items.includes(document.activeElement))) {
            event.preventDefault(); last.focus();
          } else if (!event.shiftKey && (document.activeElement === last || !items.includes(document.activeElement))) {
            event.preventDefault(); first.focus();
          }
        }
      };
      document.addEventListener("keydown", state.modalKeydown);
      $("rmdActivityDetails")?.addEventListener("toggle", () => {
        if ($("rmdActivityDetails").open) {
          if (!state.auditStarted) loadAudit();
          else if (state.auditObserver && state.auditHasMore && $("rmdAuditError")?.hidden &&
            $("rmdAuditSentinel")?.getBoundingClientRect().top < window.innerHeight + 250) loadAudit();
        }
      });
      $("rmdAuditMore")?.addEventListener("click", loadAudit);
      $("rmdAuditRetry")?.addEventListener("click", () => {
        show($("rmdAuditError"), false);
        loadAudit();
      });
      if ("IntersectionObserver" in window) {
        state.observer = new IntersectionObserver((entries) => {
          if (root.isConnected && entries.some((entry) => entry.isIntersecting)) loadNext();
        }, { rootMargin: "250px" });
        state.observer.observe($("rmdSentinel"));
        if ($("rmdAuditSentinel")) {
          state.auditObserver = new IntersectionObserver((entries) => {
            if (entries.some((entry) => entry.isIntersecting)) loadAudit();
          }, { rootMargin: "250px" });
          state.auditObserver.observe($("rmdAuditSentinel"));
        }
      }
      const result = new URLSearchParams(window.location.search).get("result");
      if (["created", "updated"].includes(result)) {
        toast(result === "created" ? "Record created successfully." : "Record updated successfully.");
        const current = new URL(window.location.href);
        current.searchParams.delete("result");
        history.replaceState({}, "", current.toString());
      }
      state.query = search.value.trim().slice(0, 100);
      resetList();
      if ($("rmdActivityDetails")?.open) loadAudit();
    }

    root.querySelectorAll(
      "select[data-rmd-select]"
    ).forEach(
      (select, i) => enhanceSelect(
        select,
        i + 1
      )
    );

    document.addEventListener(
      "pointerdown",
      (event) => {
        if (
          state.dropdown &&
          !state.dropdown.wrapper.contains(
            event.target
          )
        ) {
          state.dropdown.close();
        }
      }
    );

    if (mode === "form") {
      $("rmdUnit")?.addEventListener(
        "change",
        updateInlineUnit
      );

      $("rmdAddUnit")?.addEventListener(
        "click",
        submitNewUnit
      );

      updateInlineUnit();
      initEmptyBagSelection();
      announceServerError();

      $("rmdForm")?.addEventListener(
        "input",
        (event) => {
          const field = event.target.closest(
            ".rmd-field"
          );

          if (
            field?.classList.contains("has-error")
          ) {
            field.classList.remove("has-error");

            field.querySelector(
              ".rmd-field-error-message"
            )?.remove();

            event.target.removeAttribute(
              "aria-invalid"
            );
          }
        }
      );
    } else {
      initList();
    }

    window.addEventListener("pagehide", () => {
      clearTimeout(state.suggestionTimer);
      clearTimeout(state.toastTimer);

      state.controller?.abort();
      state.suggestionController?.abort();
      state.auditController?.abort();

      state.observer?.disconnect();
      state.auditObserver?.disconnect();
      state.suggestionResize?.disconnect();
      if (state.outsideSearch) document.removeEventListener("pointerdown", state.outsideSearch);
      if (state.modalKeydown) document.removeEventListener("keydown", state.modalKeydown);
      releaseView();
      if (state.deleting) closeDelete(true);
      state.bagErrorObserver?.disconnect();
    }, {
      once: true
    });
  }

  function safeBoot() {
    try {
      boot();
    } catch (error) {
      console.error(
        "Master Data failed to initialize:",
        error
      );

      const root = document.getElementById(
        "riceMasterData"
      );

      const box = root?.querySelector(
        "#rmdFormError"
      );

      if (box) {
        box.textContent =
          "An interface script failed to initialize. The form can still " +
          "be submitted securely using the Submit button.";

        box.hidden = false;
      }
    }
  }

  if (document.readyState === "loading") {
    document.addEventListener(
      "DOMContentLoaded",
      safeBoot,
      {
        once: true
      }
    );
  } else {
    safeBoot();
  }

  document.addEventListener(
    "htmx:afterSwap",
    safeBoot
  );
})();
