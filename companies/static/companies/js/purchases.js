
(() => {
  "use strict";

  const root = document.getElementById("erpPurchases");

  if (!root || root.dataset.ready === "1") return;

  root.dataset.ready = "1";

  const $ = (id) => root.querySelector(`#${id}`);

  const state = {
    status: "all",
    query: "",
    page: 1,
    hasMore: true,
    loading: false,
    request: null,
    generation: 0,
    rows: new Map(),
    lookups: null,
    editing: null,
    debounce: null,
    focus: null
  };

  const can = {
    create: root.dataset.create === "1",
    edit: root.dataset.edit === "1",
    delete: root.dataset.delete === "1"
  };

  const esc = (value) =>
    String(value ?? "").replace(/[&<>"']/g, (c) => ({
      "&": "&amp;",
      "<": "&lt;",
      ">": "&gt;",
      '"': "&quot;",
      "'": "&#39;"
    })[c]);

  const show = (element, visible) => {
    element.hidden = !visible;
  };

  const csrf = () =>
    root.querySelector(
      'input[name="csrfmiddlewaretoken"]'
    )?.value || "";

  const money = (value) =>
    (Number(value) || 0).toLocaleString(undefined, {
      minimumFractionDigits: 2,
      maximumFractionDigits: 2
    });

  let toastTimer;

  function toast(message) {
    const box = $("epToast");

    box.textContent = message;
    box.hidden = false;

    clearTimeout(toastTimer);

    toastTimer = setTimeout(
      () => show(box, false),
      3600
    );
  }

  function actions(row) {
    const id = Number(row.id);

    const buttons = [
      `<button type="button"
        class="ep-icon"
        data-action="view"
        data-id="${id}"
        title="View purchase">View</button>`
    ];

    if (row.status === "draft" && can.edit) {
      buttons.push(
        `<button type="button"
          class="ep-icon"
          data-action="edit"
          data-id="${id}"
          title="Edit draft">Edit</button>`
      );

      buttons.push(
        `<button type="button"
          class="ep-icon"
          data-action="confirm"
          data-id="${id}"
          title="Confirm purchase">Confirm</button>`
      );
    }

    if (row.status === "draft" && can.delete) {
      buttons.push(
        `<button type="button"
          class="ep-icon danger"
          data-action="cancel"
          data-id="${id}"
          title="Cancel draft">Cancel</button>`
      );
    }

    return `<div class="ep-actions">
      ${buttons.join("")}
    </div>`;
  }

  function render(row) {
    const fields = [
      ["Date", row.purchase_date],
      ["Supplier", row.supplier_name],
      ["Godown", row.godown_name],
      ["Total", money(row.total)],
      ["Status", row.status]
    ];

    const tableRow = document.createElement("tr");

    tableRow.innerHTML = `
      <td>${esc(row.number)}</td>
      <td>${esc(row.purchase_date)}</td>
      <td>${esc(row.supplier_name)}</td>
      <td>${esc(row.godown_name)}</td>
      <td>${money(row.total)}</td>
      <td>
        <span class="ep-pill ${esc(row.status)}">
          ${esc(row.status)}
        </span>
      </td>
      <td>${actions(row)}</td>
    `;

    $("epRows").append(tableRow);

    const card = document.createElement("article");

    card.className = "ep-mobile-card";

    card.innerHTML = `
      <div class="ep-mobile-title">
        <strong>${esc(row.number)}</strong>
        <span class="ep-pill ${esc(row.status)}">
          ${esc(row.status)}
        </span>
      </div>

      <div class="ep-mobile-fields">
        ${fields.map(([label, value]) => `
          <div>
            <small>${esc(label)}</small>
            <span>${esc(value)}</span>
          </div>
        `).join("")}
      </div>

      <div class="ep-mobile-actions">
        ${actions(row)}
      </div>
    `;

    $("epCards").append(card);
  }

  function reset() {
    state.generation++;

    state.request?.abort();
    state.request = null;

    state.rows.clear();
    state.page = 1;
    state.hasMore = true;
    state.loading = false;

    $("epRows").replaceChildren();
    $("epCards").replaceChildren();

    show($("epEmpty"), false);
    show($("epError"), false);
    show($("epEnd"), false);
    show($("epLoading"), true);

    load();
  }

  async function load() {
    if (
      state.loading ||
      !state.hasMore ||
      !state.page
    ) {
      return;
    }

    state.loading = true;

    const generation = state.generation;
    const request = new AbortController();

    state.request = request;

    show($("epLoading"), true);
    show($("epError"), false);

    const params = new URLSearchParams({
      page: String(state.page),
      status: state.status,
      q: state.query
    });

    try {
      const response = await fetch(
        `${root.dataset.list}?${params}`,
        {
          credentials: "same-origin",
          headers: {
            "X-Requested-With": "XMLHttpRequest"
          },
          signal: request.signal
        }
      );

      if (!response.ok) {
        throw Error(
          `Unable to load purchases (${response.status}).`
        );
      }

      const payload = await response.json();

      if (generation !== state.generation) return;

      if (!payload.success) {
        throw Error(
          payload.message || "Unable to load purchases."
        );
      }

      (payload.items || []).forEach((item) => {
        if (state.rows.has(item.id)) return;

        state.rows.set(item.id, item);
        render(item);
      });

      $("epCount").textContent =
        `${Number(payload.count || 0)} purchases`;

      if (
        state.status === "all" &&
        !state.query
      ) {
        $("epAllCount").textContent = String(
          payload.count || 0
        );
      }

      state.hasMore = Boolean(payload.has_more);
      state.page = payload.next_page || null;

      show(
        $("epEmpty"),
        state.rows.size === 0
      );

      show(
        $("epEnd"),
        !state.hasMore && state.rows.size > 0
      );
    } catch (error) {
      if (
        error.name !== "AbortError" &&
        generation === state.generation
      ) {
        show($("epError"), true);
      }
    } finally {
      if (generation === state.generation) {
        state.loading = false;

        show($("epLoading"), false);

        if (
          state.hasMore &&
          $("epError").hidden &&
          $("epSentinel").getBoundingClientRect().top <
            innerHeight + 250
        ) {
          queueMicrotask(load);
        }
      }
    }
  }

  async function json(url, options = {}) {
    const response = await fetch(url, {
      credentials: "same-origin",
      headers: {
        "X-Requested-With": "XMLHttpRequest",
        ...(options.method === "POST"
          ? { "X-CSRFToken": csrf() }
          : {})
      },
      ...options
    });

    let payload;

    try {
      payload = await response.json();
    } catch {
      throw Error(
        "Server returned an invalid response."
      );
    }

    if (!response.ok || !payload.success) {
      throw Error(
        payload.message || "Request failed."
      );
    }

    return payload;
  }

  async function loadLookups() {
    if (state.lookups) {
      return state.lookups;
    }

    const payload = await json(
      root.dataset.lookups
    );

    state.lookups = payload.lookups;

    return state.lookups;
  }

  const options = (rows, label) => `
    <option value="">
      Select ${esc(label)}
    </option>

    ${rows.map((row) => `
      <option value="${Number(row.id)}">
        ${esc(row.name)}
        ${row.code ? ` (${esc(row.code)})` : ""}
      </option>
    `).join("")}
  `;

  function addLine(item = null) {
    const line = document.createElement("div");

    line.className = "ep-line";

    line.innerHTML = `
      <label>
        Product
        <select class="ep-product" required>
          ${options(state.lookups.products, "product")}
        </select>
      </label>

      <label>
        Quantity
        <input
          class="ep-quantity"
          type="number"
          min="0.001"
          step="0.001"
          required
          value="${esc(item?.quantity ?? 1)}"
        >
      </label>

      <label>
        Rate
        <input
          class="ep-rate"
          type="number"
          min="0.01"
          step="0.01"
          required
          value="${esc(item?.rate ?? 0.01)}"
        >
      </label>

      <label>
        Line total
        <span class="ep-line-total">
          0.00
        </span>
      </label>

      <button
        class="ep-remove"
        type="button"
        title="Remove item"
        aria-label="Remove item"
      >
        ×
      </button>
    `;

    $("epLines").append(line);

    const productSelect =
      line.querySelector(".ep-product");

    if (item) {
      productSelect.value = String(item.product);
    }

    line.querySelector(".ep-remove")
      .addEventListener("click", () => {
        line.remove();
        calculate();
      });

    productSelect.addEventListener(
      "change",
      () => {
        const product = state.lookups.products.find(
          (entry) =>
            String(entry.id) === productSelect.value
        );

        if (product) {
          line.querySelector(".ep-rate").value =
            product.rate;
        }

        calculate();
      }
    );

    line.querySelectorAll("input")
      .forEach((input) => {
        input.addEventListener(
          "input",
          calculate
        );
      });

    calculate();
  }

  function calculate() {
    let total = 0;

    $("epLines")
      .querySelectorAll(".ep-line")
      .forEach((line) => {
        const quantity = Number(
          line.querySelector(".ep-quantity").value
        );

        const rate = Number(
          line.querySelector(".ep-rate").value
        );

        const amount =
          Number.isFinite(quantity * rate) &&
          quantity > 0 &&
          rate > 0
            ? Math.round(
                (quantity * rate + Number.EPSILON) *
                100
              ) / 100
            : 0;

        line.querySelector(
          ".ep-line-total"
        ).textContent = money(amount);

        total += amount;
      });

    $("epGrandTotal").textContent = money(total);
  }

  function closeModal() {
    show($("epModal"), false);

    document.body.style.overflow = "";

    state.focus?.focus?.();
  }

  async function openModal(
    row = null,
    viewOnly = false
  ) {
    try {
      await loadLookups();

      const details = row
        ? (
            await json(
              root.dataset.root + row.id + "/"
            )
          ).purchase
        : null;

      state.editing =
        !viewOnly && details
          ? details.id
          : null;

      state.focus = document.activeElement;

      $("epForm").reset();
      $("epLines").replaceChildren();

      $("epDate").value =
        details?.purchase_date ||
        new Date().toLocaleDateString("en-CA");

      $("epSupplier").innerHTML = options(
        state.lookups.suppliers,
        "supplier"
      );

      $("epGodown").innerHTML = options(
        state.lookups.godowns,
        "godown"
      );

      if (details) {
        $("epSupplier").value =
          String(details.supplier);

        $("epGodown").value =
          String(details.godown);

        $("epReference").value =
          details.reference;

        $("epNotes").value =
          details.notes;

        details.items.forEach(addLine);
      } else {
        addLine();
      }

      $("epModalTitle").textContent =
        viewOnly
          ? `View ${details.number}`
          : details
            ? `Edit ${details.number}`
            : "New purchase draft";

      $("epFormError").hidden = true;

      $("epSave").hidden = viewOnly;
      $("epAddLine").hidden = viewOnly;

      $("epForm")
        .querySelectorAll(
          "input,select,textarea,.ep-remove"
        )
        .forEach((input) => {
          input.disabled = viewOnly;
        });

      show($("epModal"), true);

      document.body.style.overflow = "hidden";

      $("epDate").focus();
    } catch (error) {
      toast(error.message);
    }
  }

  root.querySelectorAll("[data-ep-status]")
    .forEach((button) => {
      button.addEventListener("click", () => {
        state.status =
          button.dataset.epStatus;

        root.querySelectorAll("[data-ep-status]")
          .forEach((item) => {
            item.classList.toggle(
              "active",
              item === button
            );
          });

        reset();
      });
    });

  $("epSearch").addEventListener(
    "input",
    () => {
      clearTimeout(state.debounce);

      state.debounce = setTimeout(() => {
        state.query = $("epSearch")
          .value.trim()
          .slice(0, 100);

        reset();
      }, 250);
    }
  );

  $("epRetry").addEventListener(
    "click",
    load
  );

  $("epNew")?.addEventListener(
    "click",
    () => openModal()
  );

  $("epAddLine").addEventListener(
    "click",
    () => addLine()
  );

  root.addEventListener(
    "click",
    async (event) => {
      if (
        event.target.closest(
          "[data-ep-close]"
        )
      ) {
        closeModal();
        return;
      }

      const button =
        event.target.closest(
          "[data-action]"
        );

      if (!button) return;

      const row = state.rows.get(
        Number(button.dataset.id)
      );

      if (!row) return;

      if (button.dataset.action === "view") {
        return openModal(row, true);
      }

      if (button.dataset.action === "edit") {
        return openModal(row);
      }

      const operation =
        button.dataset.action;

      if (
        !["confirm", "cancel"].includes(
          operation
        )
      ) {
        return;
      }

      if (
        !window.confirm(
          `${
            operation === "confirm"
              ? "Confirm"
              : "Cancel"
          } ${row.number}? This cannot be undone.`
        )
      ) {
        return;
      }

      button.disabled = true;

      try {
        const result = await json(
          `${root.dataset.root}${row.id}/${operation}/`,
          {
            method: "POST",
            body: new FormData()
          }
        );

        toast(result.message);
        reset();
      } catch (error) {
        toast(error.message);
        button.disabled = false;
      }
    }
  );

  $("epForm").addEventListener(
    "submit",
    async (event) => {
      event.preventDefault();

      const lines = Array.from(
        $("epLines").querySelectorAll(
          ".ep-line"
        )
      );

      if (!lines.length) {
        $("epFormError").textContent =
          "Add at least one purchase item.";

        show($("epFormError"), true);
        return;
      }

      const data = new FormData(
        $("epForm")
      );

      data.set(
        "id",
        state.editing || ""
      );

      data.set(
        "items",
        JSON.stringify(
          lines.map((line) => ({
            product:
              line.querySelector(
                ".ep-product"
              ).value,

            quantity:
              line.querySelector(
                ".ep-quantity"
              ).value,

            rate:
              line.querySelector(
                ".ep-rate"
              ).value
          }))
        )
      );

      $("epSave").disabled = true;

      show($("epFormError"), false);

      try {
        const result = await json(
          root.dataset.save,
          {
            method: "POST",
            body: data
          }
        );

        closeModal();
        toast(result.message);
        reset();
      } catch (error) {
        $("epFormError").textContent =
          error.message;

        show($("epFormError"), true);
      } finally {
        $("epSave").disabled = false;
      }
    }
  );

  document.addEventListener(
    "keydown",
    (event) => {
      if (
        event.key === "Escape" &&
        !$("epModal").hidden
      ) {
        closeModal();
      }
    }
  );

  if ("IntersectionObserver" in window) {
    const observer = new IntersectionObserver(
      (entries) => {
        if (
          entries.some(
            (entry) => entry.isIntersecting
          ) &&
          $("epError").hidden
        ) {
          load();
        }
      },
      {
        rootMargin: "250px"
      }
    );

    observer.observe(
      $("epSentinel")
    );

    window.addEventListener(
      "pagehide",
      () => observer.disconnect(),
      { once: true }
    );
  }

  reset();
})();
