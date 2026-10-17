
(() => {
  "use strict";
  const root = document.getElementById("erpInventory");
  if (!root || root.dataset.initialized === "1") return;
  root.dataset.initialized = "1";

  const el = (id) => root.querySelector(`#${id}`);
  const state = {
    tab: "balances",
    query: "",
    page: 1,
    loading: false,
    hasMore: true,
    generation: 0,
    controller: null,
    seen: new Set(),
    debounce: null,
    lastFocus: null,
    toastTimer: null
  };

  const escape = (value) =>
    String(value ?? "").replace(/[&<>"']/g, (char) => ({
      "&": "&amp;",
      "<": "&lt;",
      ">": "&gt;",
      '"': "&quot;",
      "'": "&#39;"
    })[char]);

  const visible = (node, yes) => {
    if (node) node.hidden = !yes;
  };

  const columns = {
    balances: [
      ["Godown", "godown"],
      ["Number", "godown_number"],
      ["Product", "product"],
      ["Code", "code"],
      ["Quantity", "quantity"],
      ["Unit", "unit"]
    ],
    movements: [
      ["Date", "date"],
      ["Type", "kind"],
      ["Reference", "reference"],
      ["Godown", "godown"],
      ["Product", "product"],
      ["Quantity change", "quantity"]
    ]
  };

  const dateText = (value) =>
    value ? new Date(value).toLocaleDateString() : "—";

  function toast(message, error = false) {
    const node = el("invToast");
    node.textContent = message;
    node.classList.toggle("error", error);
    visible(node, true);
    clearTimeout(state.toastTimer);
    state.toastTimer = setTimeout(
      () => visible(node, false),
      3700
    );
  }

  function render(item) {
    const pairs = columns[state.tab].map(
      ([label, key]) => [
        label,
        key === "date"
          ? dateText(item[key])
          : String(item[key] ?? "—")
      ]
    );

    const row = document.createElement("tr");
    row.innerHTML = pairs
      .map(([, value]) => `<td>${escape(value)}</td>`)
      .join("");
    el("invRows").append(row);

    const card = document.createElement("article");
    card.className = "inv-card";
    card.innerHTML = pairs
      .map(
        ([label, value]) =>
          `<div class="inv-card-line">
            <small>${escape(label)}</small>
            <span>${escape(value)}</span>
          </div>`
      )
      .join("");
    el("invCards").append(card);
  }

  function reset() {
    state.generation++;
    state.controller?.abort();
    state.page = 1;
    state.hasMore = true;
    state.loading = false;
    state.seen.clear();

    el("invRows").replaceChildren();
    el("invCards").replaceChildren();

    el("invThead").innerHTML =
      `<tr>${columns[state.tab]
        .map(([title]) => `<th>${escape(title)}</th>`)
        .join("")}</tr>`;

    el("invTitle").textContent =
      state.tab === "balances"
        ? "Current balances"
        : "Stock movements";

    el("invCount").textContent = "Loading...";
    visible(el("invError"), false);
    visible(el("invEmpty"), false);
    visible(el("invEnd"), false);
    load();
  }

  async function load() {
    if (
      state.loading ||
      !state.hasMore ||
      state.page === null ||
      !el("invError").hidden
    ) return;

    state.loading = true;
    const generation = state.generation;
    const controller = new AbortController();
    state.controller = controller;
    visible(el("invLoading"), true);

    try {
      const source =
        state.tab === "balances"
          ? root.dataset.balances
          : root.dataset.movements;

      const params = new URLSearchParams({
        page: String(state.page),
        q: state.query
      });

      const response = await fetch(
        `${source}?${params}`,
        {
          credentials: "same-origin",
          signal: controller.signal,
          headers: {
            "X-Requested-With": "XMLHttpRequest"
          }
        }
      );

      if (!response.ok) {
        throw Error(
          `Inventory could not be loaded (${response.status}).`
        );
      }

      const body = await response.json();
      if (generation !== state.generation) return;

      if (!body.success) {
        throw Error(
          body.message || "Inventory request failed."
        );
      }

      for (const item of body.items || []) {
        if (state.seen.has(item.id)) continue;
        state.seen.add(item.id);
        render(item);
      }

      state.hasMore = Boolean(body.has_more);
      state.page = body.next_page ?? null;

      el("invCount").textContent =
        `${Number(body.count || 0)} records`;

      visible(el("invEmpty"), state.seen.size === 0);
      visible(
        el("invEnd"),
        !state.hasMore && state.seen.size > 0
      );
    } catch (error) {
      if (
        error.name !== "AbortError" &&
        generation === state.generation
      ) {
        visible(el("invError"), true);
        toast(error.message, true);
      }
    } finally {
      if (generation === state.generation) {
        state.loading = false;
        visible(el("invLoading"), false);

        if (
          state.hasMore &&
          el("invError").hidden &&
          el("invSentinel").getBoundingClientRect().top <
            window.innerHeight + 250
        ) {
          queueMicrotask(load);
        }
      }
    }
  }

  root.querySelectorAll("[data-inv-tab]").forEach(
    (button) => {
      button.addEventListener("click", () => {
        if (button.dataset.invTab === state.tab) return;

        state.tab = button.dataset.invTab;

        root.querySelectorAll("[data-inv-tab]").forEach(
          (tab) => {
            const selected = tab === button;
            tab.classList.toggle("active", selected);
            tab.setAttribute(
              "aria-selected",
              String(selected)
            );
          }
        );

        reset();
      });
    }
  );

  el("invSearch").addEventListener("input", () => {
    clearTimeout(state.debounce);
    state.debounce = setTimeout(() => {
      state.query = el("invSearch")
        .value.trim()
        .slice(0, 100);
      reset();
    }, 250);
  });

  el("invRetry").addEventListener("click", reset);

  const modal = el("invModal");

  function closeModal() {
    if (!modal) return;
    visible(modal, false);
    document.body.style.overflow = "";
    state.lastFocus?.focus?.();
  }

  if (modal) {
    root.querySelectorAll("[data-inv-close]").forEach(
      (button) =>
        button.addEventListener("click", closeModal)
    );

    el("invReceiveOpen").addEventListener(
      "click",
      async () => {
        state.lastFocus = document.activeElement;

        const select = el("invPurchase");
        const help = el("invReceiveHelp");

        select.replaceChildren(
          new Option("Loading confirmed purchases...", "")
        );

        el("invPost").disabled = true;
        visible(modal, true);
        document.body.style.overflow = "hidden";

        try {
          const response = await fetch(
            root.dataset.receivable,
            { credentials: "same-origin" }
          );

          if (!response.ok) {
            throw Error(
              "Unable to load confirmed purchases."
            );
          }

          const body = await response.json();

          if (!body.success) {
            throw Error(
              body.message || "Unable to load purchases."
            );
          }

          select.replaceChildren(
            new Option("Choose a purchase", "")
          );

          for (const item of body.items || []) {
            select.add(
              new Option(
                `${item.number} — ${item.supplier} / ${item.godown} (${item.lines} lines)`,
                String(item.id)
              )
            );
          }

          help.textContent = body.items?.length
            ? "Only unreceived confirmed purchases are shown."
            : "No confirmed purchases are waiting for receipt.";

          el("invPost").disabled = !body.items?.length;
        } catch (error) {
          help.textContent = error.message;

          select.replaceChildren(
            new Option("Unable to load", "")
          );

          toast(error.message, true);
        }

        select.focus();
      }
    );

    el("invPost").addEventListener(
      "click",
      async () => {
        const id = el("invPurchase").value;

        if (!id || !/^\d+$/.test(id)) {
          return toast("Select a purchase first.", true);
        }

        if (
          !window.confirm(
            "Receive all lines of this purchase into its godown? This posts inventory and cannot be repeated."
          )
        ) {
          return;
        }

        const button = el("invPost");
        button.disabled = true;

        try {
          const csrf = root.querySelector(
            'input[name="csrfmiddlewaretoken"]'
          )?.value || "";

          const response = await fetch(
            `${root.dataset.root}purchases/${id}/receive/`,
            {
              method: "POST",
              credentials: "same-origin",
              headers: {
                "X-CSRFToken": csrf,
                "X-Requested-With": "XMLHttpRequest"
              },
              body: new FormData()
            }
          );

          const body = await response.json();

          if (!response.ok || !body.success) {
            throw Error(
              body.message || "Stock receipt failed."
            );
          }

          closeModal();
          toast(body.message || "Stock received.");
          reset();
        } catch (error) {
          toast(error.message, true);
          button.disabled = false;
        }
      }
    );

    document.addEventListener(
      "keydown",
      (event) => {
        if (
          event.key === "Escape" &&
          !modal.hidden
        ) {
          closeModal();
        }
      }
    );
  }

  if ("IntersectionObserver" in window) {
    const observer = new IntersectionObserver(
      (entries) => {
        if (
          entries.some((entry) => entry.isIntersecting)
        ) {
          load();
        }
      },
      { rootMargin: "250px" }
    );

    observer.observe(el("invSentinel"));

    window.addEventListener(
      "pagehide",
      () => observer.disconnect(),
      { once: true }
    );
  }

  reset();
})();
