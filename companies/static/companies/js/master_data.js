
(() => {
  "use strict";

  const root = document.getElementById("riceMasterData");
  if (!root || root.dataset.booted === "1") return;
  root.dataset.booted = "1";

  const get = (id) => root.querySelector(`#${id}`);

  const can = {
    create: root.dataset.create === "1",
    edit: root.dataset.edit === "1",
    delete: root.dataset.delete === "1"
  };

  const kinds = {
    categories: "Category / Item",
    products: "Product / Subitem",
    "sales-rates": "Sales Rate Information",
    "purchase-rates": "Purchase Rate Information",
    godowns: "Godown Information",
    suppliers: "Suppliers"
  };

  const booleanKeys = new Set([
    "is_bag",
    "is_card",
    "is_sale_item",
    "insert_card",
    "is_active"
  ]);

  const columns = {
    categories: [
      ["name", "Category / Item"],
      ["is_bag", "Bag?"],
      ["is_card", "Card?"],
      ["product_type", "Product type"],
      ["is_sale_item", "Sale item"],
      ["is_active", "Enabled"],
      ["created_by_username", "User"],
      ["created_at", "Entry date"]
    ],
    products: [
      ["name", "Product / Subitem"],
      ["code", "Short name / ID"],
      ["category_label", "Category / Item"],
      ["unit_label", "Unit"],
      ["purchase_rate", "Purchase rate"],
      ["sales_rate", "Sales rate"],
      ["created_by_username", "User"],
      ["created_at", "Entry date"]
    ],
    "sales-rates": [
      ["name", "Product / Subitem"],
      ["category_label", "Category"],
      ["unit_label", "Unit"],
      ["sales_rate", "Piece rate"],
      ["created_by_username", "User"],
      ["created_at", "Entry date"]
    ],
    "purchase-rates": [
      ["category_label", "Category / Item"],
      ["name", "Product / Subitem"],
      ["unit_label", "Unit"],
      ["purchase_rate", "Piece / Kg / Box"],
      ["code", "Short name"],
      ["created_by_username", "User"],
      ["created_at", "Entry date"]
    ],
    godowns: [
      ["number", "Godown No."],
      ["name", "Godown name"],
      ["incharge", "Incharge"],
      ["address", "Address"],
      ["created_by_username", "User"],
      ["created_at", "Entry date"]
    ],
    suppliers: [
      ["name", "Supplier"],
      ["phone", "Phone"],
      ["email", "Email"],
      ["is_active", "Enabled"],
      ["created_by_username", "User"],
      ["created_at", "Entry date"]
    ]
  };

  const formFields = {
    categories: [
      "name",
      "is_bag",
      "is_card",
      "product_type",
      "is_active",
      "is_sale_item",
      "description"
    ],
    products: [
      "category",
      "name",
      "code",
      "unit",
      "secondary_unit",
      "units_per_bag",
      "units_per_mon",
      "kg_weight",
      "minimum_price",
      "alert_quantity",
      "unit_project_name",
      "empty_bag_product",
      "insert_card",
      "bag_size",
      "purchase_rate",
      "sales_rate",
      "is_active"
    ],
    "sales-rates": ["sales_rate"],
    "purchase-rates": ["purchase_rate"],
    godowns: [
      "number",
      "name",
      "address",
      "incharge",
      "is_active"
    ],
    suppliers: [
      "name",
      "phone",
      "email",
      "address",
      "is_active"
    ]
  };

  const labels = {
    name: "Name",
    description: "Description",
    is_bag: "Bag?",
    is_card: "Card?",
    product_type: "Product type",
    is_active: "Enabled",
    is_sale_item: "Sale item",
    code: "Short name / ID",
    category: "Category / Item",
    unit: "Unit",
    secondary_unit: "Secondary unit",
    units_per_bag: "Unit / Bag",
    units_per_mon: "Unit / Mon",
    kg_weight: "Kg weight",
    minimum_price: "Minimum sales price",
    alert_quantity: "Alert quantity",
    unit_project_name: "Unit / Project name",
    empty_bag_product: "Empty bag",
    insert_card: "Insert card",
    bag_size: "Bag size",
    purchase_rate: "Purchase rate",
    sales_rate: "Sales rate",
    number: "Godown number",
    address: "Address",
    incharge: "Incharge",
    phone: "Phone",
    email: "Email"
  };

  const moneyKeys = new Set([
    "minimum_price",
    "purchase_rate",
    "sales_rate"
  ]);

  const decimalKeys = new Set([
    ...moneyKeys,
    "units_per_bag",
    "units_per_mon",
    "kg_weight",
    "alert_quantity",
    "bag_size"
  ]);

  const requiredFields = new Set([
    "name",
    "code",
    "category",
    "unit",
    "number"
  ]);

  const state = {
    kind: Object.hasOwn(kinds, root.dataset.initialKind)
      ? root.dataset.initialKind
      : "products",
    query: "",
    status: "all",
    page: 1,
    hasMore: true,
    loading: false,
    version: 0,
    controller: null,
    records: new Map(),
    lookups: {
      categories: [],
      units: [],
      products: []
    },
    timer: null,
    toastTimer: null,
    focus: null,
    current: null,
    loadObserver: null
  };

  const esc = (value) =>
    String(value ?? "").replace(/[&<>"']/g, (char) => ({
      "&": "&amp;",
      "<": "&lt;",
      ">": "&gt;",
      '"': "&quot;",
      "'": "&#39;"
    })[char]);

  const show = (node, yes) => {
    if (node) node.hidden = !yes;
  };

  const csrf = () =>
    root.querySelector(
      'input[name="csrfmiddlewaretoken"]'
    )?.value || "";

  const kindUrl = (tail = "", kind = state.kind) =>
    `${root.dataset.root}${kind}/${tail}`;

  const isRateKind = (kind = state.kind) =>
    kind === "sales-rates" ||
    kind === "purchase-rates";

  function display(item, key) {
    if (booleanKeys.has(key)) {
      return item[key] ? "Yes" : "No";
    }

    if (key === "product_type") {
      return item[key] === "sub"
        ? "Sub Product"
        : "Main Product";
    }

    if (key === "created_at") {
      if (!item[key]) return "—";

      const date = new Date(item[key]);

      return Number.isNaN(date.getTime())
        ? "—"
        : date.toLocaleDateString();
    }

    const value = item[key];

    return value == null || value === ""
      ? "—"
      : String(value);
  }

  function toast(message, isError = false) {
    const node = get("rmdToast");

    node.textContent = message;
    node.classList.toggle("error", isError);

    show(node, true);

    clearTimeout(state.toastTimer);

    state.toastTimer = setTimeout(
      () => show(node, false),
      3700
    );
  }

  function actions(item) {
    const id = Number(item.id);
    let html = "";

    if (can.edit) {
      html += `
        <button
          type="button"
          class="rmd-action"
          data-action="edit"
          data-id="${id}"
          aria-label="Edit record"
          title="Edit record"
        >✎</button>
      `;
    }

    if (can.delete && !isRateKind()) {
      html += `
        <button
          type="button"
          class="rmd-action danger"
          data-action="delete"
          data-id="${id}"
          aria-label="Delete record"
          title="Delete record"
        >✕</button>
      `;
    }

    return html || '<span class="rmd-muted">Read only</span>';
  }

  function render(item) {
    const pairs = columns[state.kind].map(
      ([key, title]) => [title, display(item, key)]
    );

    const tr = document.createElement("tr");
    tr.dataset.id = String(item.id);

    tr.innerHTML =
      pairs.map(
        ([, value]) => `<td>${esc(value)}</td>`
      ).join("") +
      `<td>${actions(item)}</td>`;

    get("rmdRows").append(tr);

    const card = document.createElement("article");

    card.className = "rmd-card";
    card.dataset.id = String(item.id);

    card.innerHTML = `
      <h3>${esc(item.name || item.number)}</h3>
      <div class="rmd-card-fields">
        ${pairs.map(([label, value]) => `
          <div class="rmd-card-field">
            <span>${esc(label)}</span>
            <span>${esc(value)}</span>
          </div>
        `).join("")}
      </div>
      <div class="rmd-card-actions">
        ${actions(item)}
      </div>
    `;

    get("rmdCards").append(card);
  }

  function reset(kind = state.kind) {
    if (!Object.hasOwn(kinds, kind)) return;

    state.kind = kind;
    state.version += 1;
    state.controller?.abort();
    state.controller = null;
    state.records.clear();

    state.page = 1;
    state.hasMore = true;
    state.loading = false;

    get("rmdRows").replaceChildren();
    get("rmdCards").replaceChildren();

    get("rmdHead").innerHTML = `
      <tr>
        ${columns[kind].map(([, title]) =>
          `<th scope="col">${esc(title)}</th>`
        ).join("")}
        <th scope="col">Actions</th>
      </tr>
    `;

    get("rmdHeading").textContent = kinds[kind];

    root.querySelectorAll("[data-kind]").forEach(
      (button) => {
        const selected =
          button.dataset.kind === kind;

        button.classList.toggle(
          "is-active",
          selected
        );

        button.setAttribute(
          "aria-pressed",
          String(selected)
        );
      }
    );

    show(
      get("rmdAdd"),
      can.create && !isRateKind()
    );

    show(get("rmdError"), false);
    show(get("rmdEmpty"), false);
    show(get("rmdEnd"), false);
    show(get("rmdLoading"), true);

    get("rmdCount").textContent = "Loading…";

    load();
  }

  async function load() {
    if (
      state.loading ||
      !state.hasMore ||
      state.page == null ||
      !get("rmdError").hidden
    ) {
      return;
    }

    state.loading = true;

    const version = state.version;
    const controller = new AbortController();

    state.controller = controller;
    show(get("rmdLoading"), true);

    const params = new URLSearchParams({
      page: String(state.page),
      q: state.query,
      status: state.status
    });

    try {
      const response = await fetch(
        kindUrl("data/") + "?" + params,
        {
          credentials: "same-origin",
          headers: {
            "X-Requested-With": "XMLHttpRequest"
          },
          signal: controller.signal
        }
      );

      if (!response.ok) {
        throw Error(
          `Unable to load records (${response.status}).`
        );
      }

      const data = await response.json();

      if (version !== state.version) return;

      if (!data.success) {
        throw Error(
          data.message || "Unable to load records."
        );
      }

      if (data.lookups) {
        state.lookups = data.lookups;
      }

      for (const item of data.items || []) {
        if (state.records.has(item.id)) continue;

        state.records.set(item.id, item);
        render(item);
      }

      state.hasMore = Boolean(data.has_more);
      state.page = data.next_page || null;

      get("rmdCount").textContent =
        `${Number(data.count || 0)} records`;

      show(
        get("rmdEmpty"),
        state.records.size === 0
      );

      show(
        get("rmdEnd"),
        !state.hasMore && state.records.size > 0
      );

      show(
        get("rmdLoadMore"),
        state.hasMore && !state.loadObserver
      );
    } catch (error) {
      if (
        error.name !== "AbortError" &&
        version === state.version
      ) {
        show(get("rmdError"), true);
        toast(error.message, true);
      }
    } finally {
      if (version === state.version) {
        state.loading = false;

        show(get("rmdLoading"), false);

        if (
          state.hasMore &&
          get("rmdError").hidden &&
          state.loadObserver &&
          get("rmdSentinel").getBoundingClientRect().top <
            window.innerHeight + 200
        ) {
          queueMicrotask(load);
        }
      }
    }
  }

  function fieldElement(key, item) {
    const wrapper = document.createElement("div");
    wrapper.className = "rmd-field";

    if (["description", "address"].includes(key)) {
      wrapper.classList.add("wide");
    }

    const label = document.createElement("label");

    label.textContent = labels[key] || key;

    const id = `rmd_field_${key}`;
    label.htmlFor = id;

    let control;

    if (booleanKeys.has(key)) {
      control = document.createElement("select");

      control.add(new Option("Yes", "true"));
      control.add(new Option("No", "false"));

      control.value = item
        ? item[key]
          ? "true"
          : "false"
        : ["is_active"].includes(key)
          ? "true"
          : "false";
    } else if (key === "product_type") {
      control = document.createElement("select");

      control.add(
        new Option("Main Product", "main")
      );

      control.add(
        new Option("Sub Product", "sub")
      );

      control.value = item?.[key] || "main";
    } else if (
      ["category", "unit", "empty_bag_product"]
        .includes(key)
    ) {
      control = document.createElement("select");

      control.add(
        new Option(
          `Select ${labels[key].toLowerCase()}`,
          ""
        )
      );

      const lookupKey =
        key === "category"
          ? "categories"
          : key === "unit"
            ? "units"
            : "products";

      const options =
        state.lookups[lookupKey] || [];

      options.forEach((option) =>
        control.add(
          new Option(
            option.code
              ? `${option.name} (${option.code})`
              : option.name,
            String(option.id)
          )
        )
      );

      const value = item?.[key];

      if (
        value &&
        !options.some(
          (option) =>
            String(option.id) === String(value)
        )
      ) {
        control.add(
          new Option(
            item[`${key}_label`] || "Existing",
            String(value)
          )
        );
      }

      if (key === "unit" && can.create) {
        control.add(
          new Option(
            "＋ Add new unit inline",
            "__new__"
          )
        );
      }

      control.value = value
        ? String(value)
        : "";
    } else if (
      ["description", "address"].includes(key)
    ) {
      control = document.createElement("textarea");
      control.rows = 3;
      control.value = item?.[key] || "";
    } else {
      control = document.createElement("input");

      control.type = decimalKeys.has(key)
        ? "number"
        : key === "email"
          ? "email"
          : "text";

      if (decimalKeys.has(key)) {
        control.min = "0";

        control.step = moneyKeys.has(key)
          ? "0.01"
          : "0.001";
      }

      const defaults = {
        units_per_bag: "1",
        units_per_mon: "40",
        sales_rate: "0",
        purchase_rate: "0"
      };

      control.value =
        item?.[key] ?? defaults[key] ?? "";
    }

    control.id = id;
    control.name = key;

    control.required =
      requiredFields.has(key) ||
      ["units_per_bag", "units_per_mon"].includes(key);

    wrapper.append(label, control);

    return wrapper;
  }

  function closeModal() {
    const modal = get("rmdModal");

    show(modal, false);
    document.body.style.overflow = "";

    state.focus?.focus?.();
  }

  function openModal(item = null) {
    if (item && !can.edit) return;
    if (!item && !can.create) return;
    if (isRateKind() && !item) return;

    state.focus = document.activeElement;
    state.current = item;

    get("rmdForm").reset();

    get("rmdModalTitle").textContent =
      `${item ? "Edit" : "New"} ${kinds[state.kind]}`;

    show(get("rmdFormError"), false);

    const container = get("rmdFields");
    container.replaceChildren();

    if (state.kind === "products") {
      const company = document.createElement("div");
      company.className = "rmd-field wide";

      const title = document.createElement("label");
      title.textContent = "Company name";

      const value = document.createElement("span");
      value.className = "rmd-readonly";
      value.textContent =
        root.dataset.company || "Company workspace";

      company.append(title, value);
      container.append(company);
    }

    formFields[state.kind].forEach(
      (key) =>
        container.append(fieldElement(key, item))
    );

    if (state.kind === "products" && can.create) {
      const unit = container.querySelector(
        '[name="unit"]'
      );

      const row = document.createElement("div");

      row.className = "rmd-inline-unit";
      row.hidden = true;

      row.innerHTML = `
        <label class="rmd-field">
          New unit name
          <input
            id="rmdNewUnitName"
            type="text"
            maxlength="80"
            placeholder="e.g. Bag"
          >
        </label>
        <label class="rmd-field">
          Unit symbol
          <input
            id="rmdNewUnitSymbol"
            type="text"
            maxlength="20"
            placeholder="e.g. bag"
          >
        </label>
      `;

      container.append(row);

      const toggle = () => {
        const needsUnit =
          unit.value === "__new__";

        show(row, needsUnit);

        row.querySelectorAll("input").forEach(
          (input) => {
            input.required = needsUnit;
          }
        );
      };

      unit.addEventListener("change", toggle);
      toggle();
    }

    if (item) {
      const audit = document.createElement("div");
      audit.className = "rmd-field wide";

      const label = document.createElement("label");
      label.textContent = "Entry information";

      const text = document.createElement("span");
      text.className = "rmd-readonly";

      text.textContent =
        `Created by: ${item.created_by_username || "Legacy record"}` +
        (
          item.updated_by_username
            ? ` · Last edited by: ${item.updated_by_username}`
            : ""
        );

      audit.append(label, text);
      container.append(audit);
    }

    show(get("rmdModal"), true);

    document.body.style.overflow = "hidden";

    container.querySelector(
      "input,select,textarea"
    )?.focus();
  }

  async function post(kind, data) {
    const response = await fetch(
      kindUrl("save/", kind),
      {
        method: "POST",
        credentials: "same-origin",
        headers: {
          "X-CSRFToken": csrf(),
          "X-Requested-With": "XMLHttpRequest"
        },
        body: data
      }
    );

    let payload;

    try {
      payload = await response.json();
    } catch {
      throw Error(
        "Server returned an invalid response."
      );
    }

    if (!response.ok || !payload.success) {
      const details = payload.errors
        ? Object.entries(payload.errors)
            .map(([field, errors]) =>
              `${field}: ${errors.map(
                (error) => error.message || error
              ).join(", ")}`
            ).join("\n")
        : "";

      throw Error(
        [
          payload.message || "Please check the form.",
          details
        ].filter(Boolean).join("\n")
      );
    }

    return payload;
  }

  async function ensureUnit(data) {
    if (
      state.kind !== "products" ||
      data.get("unit") !== "__new__"
    ) {
      return;
    }

    if (!can.create) {
      throw Error(
        "You do not have permission to create a unit."
      );
    }

    const name =
      get("rmdNewUnitName")?.value.trim();

    const symbol =
      get("rmdNewUnitSymbol")?.value.trim();

    if (!name || !symbol) {
      throw Error(
        "Enter a unit name and symbol."
      );
    }

    const unitData = new FormData();

    unitData.set("name", name);
    unitData.set("symbol", symbol);
    unitData.set("is_active", "true");

    const result = await post("units", unitData);
    const unit = result.item;

    state.lookups.units.push({
      id: unit.id,
      name: unit.name,
      symbol: unit.symbol
    });

    const select = get("rmd_field_unit");

    select.add(
      new Option(
        unit.name,
        String(unit.id)
      )
    );

    select.value = String(unit.id);
    data.set("unit", String(unit.id));
  }

  root.querySelectorAll("[data-kind]").forEach(
    (button) => {
      button.addEventListener("click", () => {
        if (state.kind === button.dataset.kind) {
          return;
        }

        get("rmdSearch").value = "";
        get("rmdStatus").value = "all";

        state.query = "";
        state.status = "all";

        reset(button.dataset.kind);
      });
    }
  );

  get("rmdSearch").addEventListener("input", () => {
    clearTimeout(state.timer);

    state.timer = setTimeout(() => {
      state.query = get("rmdSearch")
        .value.trim()
        .slice(0, 100);

      reset();
    }, 250);
  });

  get("rmdStatus").addEventListener(
    "change",
    () => {
      state.status = get("rmdStatus").value;
      reset();
    }
  );

  get("rmdRetry").addEventListener(
    "click",
    () => reset()
  );

  get("rmdLoadMore").addEventListener(
    "click",
    load
  );

  get("rmdAdd")?.addEventListener(
    "click",
    () => openModal()
  );

  root.addEventListener(
    "click",
    async (event) => {
      if (event.target.closest("[data-close]")) {
        closeModal();
        return;
      }

      const button =
        event.target.closest("[data-action]");

      if (!button) return;

      const item = state.records.get(
        Number(button.dataset.id)
      );

      if (!item) return;

      if (button.dataset.action === "edit") {
        openModal(item);
        return;
      }

      if (
        button.dataset.action !== "delete" ||
        !can.delete ||
        isRateKind()
      ) {
        return;
      }

      if (
        !window.confirm(
          `Delete ${item.name}? This cannot be undone.`
        )
      ) {
        return;
      }

      button.disabled = true;

      try {
        const response = await fetch(
          kindUrl(`${item.id}/delete/`),
          {
            method: "POST",
            credentials: "same-origin",
            headers: {
              "X-CSRFToken": csrf(),
              "X-Requested-With": "XMLHttpRequest"
            },
            body: new FormData()
          }
        );

        const result = await response.json();

        if (!response.ok || !result.success) {
          throw Error(
            result.message || "Unable to delete record."
          );
        }

        toast(result.message || "Record deleted.");
        reset();
      } catch (error) {
        toast(error.message, true);
        button.disabled = false;
      }
    }
  );

  get("rmdForm").addEventListener(
    "submit",
    async (event) => {
      event.preventDefault();

      const button = get("rmdSubmit");
      const error = get("rmdFormError");

      button.disabled = true;
      show(error, false);

      try {
        const data = new FormData(get("rmdForm"));

        if (state.current) {
          data.set(
            "id",
            String(state.current.id)
          );
        } else {
          data.delete("id");
        }

        await ensureUnit(data);

        const result = await post(
          state.kind,
          data
        );

        closeModal();

        toast(result.message || "Record saved.");

        reset();
      } catch (cause) {
        error.textContent = cause.message;
        show(error, true);
      } finally {
        button.disabled = false;
      }
    }
  );

  document.addEventListener(
    "keydown",
    (event) => {
      const modal = get("rmdModal");

      if (modal.hidden) return;

      if (event.key === "Escape") {
        closeModal();
        return;
      }

      if (event.key !== "Tab") return;

      const nodes = [
        ...modal.querySelectorAll(
          'button:not([disabled]), input:not([disabled]), select:not([disabled]), textarea:not([disabled])'
        )
      ].filter(
        (node) => node.getClientRects().length > 0
      );

      if (!nodes.length) return;

      const first = nodes[0];
      const last = nodes[nodes.length - 1];

      if (
        event.shiftKey &&
        document.activeElement === first
      ) {
        event.preventDefault();
        last.focus();
      } else if (
        !event.shiftKey &&
        document.activeElement === last
      ) {
        event.preventDefault();
        first.focus();
      }
    }
  );

  if ("IntersectionObserver" in window) {
    state.loadObserver = new IntersectionObserver(
      (entries) => {
        if (
          entries.some(
            (entry) => entry.isIntersecting
          )
        ) {
          load();
        }
      },
      {
        rootMargin: "250px"
      }
    );

    state.loadObserver.observe(
      get("rmdSentinel")
    );

    window.addEventListener(
      "pagehide",
      () => state.loadObserver?.disconnect(),
      { once: true }
    );
  }

  reset();
})();
