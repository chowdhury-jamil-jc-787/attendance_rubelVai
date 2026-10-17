
(function () {
  "use strict";
  const root = document.getElementById("companyAccessCenter");
  if (!root || root.dataset.initialized === "yes") return;
  root.dataset.initialized = "yes";

  const byId = (id) => root.querySelector("#" + id);
  const table = byId("acTableBody"), mobile = byId("acMobileResults");
  const tabs = Array.from(root.querySelectorAll("[data-ac-tab]"));
  const search = byId("acSearch"), status = byId("acStatus"), count = byId("acResultTotal");
  const loading = byId("acLoading"), empty = byId("acEmpty"), errorPanel = byId("acError");
  const end = byId("acEnd"), sentinel = byId("acSentinel"), toast = byId("acToast");
  const memberModal = byId("acMemberModal"), roleModal = byId("acRoleModal");
  const canManageMembers = root.dataset.manageMembers === "1";
  const canManageRoles = root.dataset.manageRoles === "1";
  const isPlatformAdmin = root.dataset.platformAdmin === "1";
  const state = {
    mode: tabs.find((tab) => tab.classList.contains("is-active"))?.dataset.acTab || "members",
    query: "", status: "all", nextPage: 1, hasMore: true, isLoading: false,
    version: 0, controller: null, records: new Map(), timer: 0, toastTimer: 0,
    userTimer: 0, userController: null, lastFocused: null,
  };
  const safe = (value) => String(value == null ? "" : value).replace(/[&<>"']/g, (char) => ({"&":"&amp;","<":"&lt;",">":"&gt;",'"':"&quot;","'":"&#39;"}[char]));
  const icon = (name) => name === "edit"
    ? '<svg viewBox="0 0 24 24" fill="none"><path d="M4 20h5L20 9l-5-5L4 15v5ZM12.5 6.5l5 5" stroke="currentColor" stroke-width="1.8" stroke-linejoin="round"/></svg>'
    : '<svg viewBox="0 0 24 24" fill="none"><path d="M5 7h14M9 7V5h6v2m-8 0 .8 13h8.4L17 7M10 11v6m4-6v6" stroke="currentColor" stroke-width="1.8" stroke-linecap="round" stroke-linejoin="round"/></svg>';

  function actionButtons(record) {
    const kind = state.mode;
    const canEdit = kind === "members" ? canManageMembers : canManageRoles && (!record.is_system || isPlatformAdmin);
    const canDelete = kind === "roles" && canManageRoles && !record.is_system;
    let html = '<div class="ac-icon-actions">';
    if (canEdit) html += `<button type="button" class="ac-icon-btn" title="Edit ${kind === "roles" ? "role" : "membership"}" aria-label="Edit" data-action="edit" data-id="${Number(record.id)}">${icon("edit")}</button>`;
    if (canDelete) html += `<button type="button" class="ac-icon-btn danger" title="Delete role" aria-label="Delete role" data-action="delete" data-id="${Number(record.id)}">${icon("delete")}</button>`;
    return html + (canEdit || canDelete ? "" : '<span class="ac-muted">Read only</span>') + "</div>";
  }
  function cells(record) {
    if (state.mode === "members") {
      const name = record.name || record.username;
      return {
        title: name,
        subtitle: "@" + record.username,
        fields: [
          ["Email", record.email || "Not provided"],
          ["Company role", record.role_name],
          ["Status", record.is_active && record.user_is_active ? "Active" : "Inactive"],
          ["Username", record.username],
        ],
      };
    }
    return {
      title: record.name,
      subtitle: record.code,
      fields: [
        ["Role code", record.code],
        ["Members", String(record.member_count || 0)],
        ["Type", record.is_system ? "Standard role" : "Custom role"],
        ["Description", record.description || "Not provided"],
      ],
    };
  }
  function desktopRow(record) {
    const info = cells(record), badge = state.mode === "members" ? (record.is_active && record.user_is_active) : record.is_system;
    const third = state.mode === "members"
      ? `<td><span class="ac-muted">${safe(record.role_name)}</span></td>`
      : `<td><span class="ac-muted">${Number(record.member_count || 0)}</span></td>`;
    return `<tr data-record="${Number(record.id)}"><td><div class="ac-item-main"><strong>${safe(info.title)}</strong><small>${safe(info.subtitle)}</small></div></td><td><span class="ac-muted">${safe(state.mode === "members" ? record.email || "Not provided" : record.code)}</span></td>${third}<td><span class="ac-pill ${badge ? "" : "inactive"}">${safe(state.mode === "members" ? (badge ? "Active" : "Inactive") : (badge ? "Standard" : "Custom"))}</span></td><td>${actionButtons(record)}</td></tr>`;
  }
  function mobileCard(record) {
    const info = cells(record);
    return `<article class="ac-mobile-card" data-record="${Number(record.id)}"><div class="ac-mobile-card-title"><strong>${safe(info.title)}</strong><span class="ac-muted">${safe(info.subtitle)}</span></div><div class="ac-mobile-fields">${info.fields.map(([label, value]) => `<div class="ac-mobile-field"><small>${safe(label)}</small><span>${safe(value)}</span></div>`).join("")}</div><div class="ac-mobile-actions">${actionButtons(record)}</div></article>`;
  }
  function showState(target, visible) { target.classList.toggle("is-visible", Boolean(visible)); }
  function setTableHeaders() {
    byId("acTableHeader").innerHTML = state.mode === "members"
      ? "<th>Member</th><th>Email</th><th>Company role</th><th>Status</th><th>Actions</th>"
      : "<th>Role</th><th>Code</th><th>Members</th><th>Type</th><th>Actions</th>";
    status.hidden = state.mode !== "members";
    search.placeholder = state.mode === "members" ? "Search members, users or roles..." : "Search roles or codes...";
  }
  function resetList() {
    state.version += 1;
    if (state.controller) state.controller.abort();
    state.controller = null;
    state.records.clear();
    state.nextPage = 1;
    state.hasMore = true;
    state.isLoading = false;
    table.replaceChildren();
    mobile.replaceChildren();
    count.textContent = "0 results";
    showState(empty, false);
    showState(errorPanel, false);
    showState(end, false);
    showState(loading, true);
    loadNext();
  }
  async function loadNext() {
    if (state.isLoading || !state.hasMore || state.nextPage == null) return;
    state.isLoading = true;
    const version = state.version;
    const page = state.nextPage;
    const params = new URLSearchParams({page: String(page)});
    if (state.query) params.set("q", state.query);
    if (state.mode === "members") params.set("status", state.status);
    const controller = new AbortController();
    state.controller = controller;
    showState(loading, true);
    showState(errorPanel, false);
    try {
      const url = (state.mode === "members" ? root.dataset.membersUrl : root.dataset.rolesUrl) + "?" + params.toString();
      const response = await fetch(url, {credentials:"same-origin", headers:{"X-Requested-With":"XMLHttpRequest"}, signal:controller.signal});
      if (!response.ok) throw Error("Unable to load records (" + response.status + ").");
      const result = await response.json();
      if (version !== state.version) return;
      if (!result.success) throw Error(result.message || "Unable to load records.");
      const items = Array.isArray(result[state.mode]) ? result[state.mode] : [];
      const unique = items.filter((item) => {
        if (state.records.has(item.id)) return false;
        state.records.set(item.id, item);
        return true;
      });
      table.insertAdjacentHTML("beforeend", unique.map(desktopRow).join(""));
      mobile.insertAdjacentHTML("beforeend", unique.map(mobileCard).join(""));
      count.textContent = `${Number(result.filtered_count || 0)} results`;
      state.hasMore = Boolean(result.has_more);
      state.nextPage = result.next_page || null;
      showState(empty, state.records.size === 0);
      showState(end, !state.hasMore && state.records.size > 0);
    } catch (err) {
      if (err.name !== "AbortError" && version === state.version) {
        showState(errorPanel, true);
        state.hasMore = false;
        toastMessage(err.message || "Unable to load data.", true);
      }
    } finally {
      if (version === state.version) {
        state.isLoading = false;
        showState(loading, false);
        if (state.hasMore && state.records.size &&
            sentinel.getBoundingClientRect().top < window.innerHeight + 250) {
          // Fill exceptionally tall viewports without waiting for another
          // observer entry. Page/cursor guards prevent duplicate requests.
          Promise.resolve().then(loadNext);
        }
      }
    }
  }
  function toastMessage(message, isError = false) {
    clearTimeout(state.toastTimer);
    toast.textContent = message;
    toast.classList.toggle("error", Boolean(isError));
    toast.classList.add("is-visible");
    state.toastTimer = setTimeout(() => toast.classList.remove("is-visible"), 3600);
  }
  function csrf() { return root.querySelector('input[name="csrfmiddlewaretoken"]')?.value || ""; }
  async function sendForm(url, data) {
    const response = await fetch(url, {
      method:"POST",credentials:"same-origin",
      headers:{"X-CSRFToken":csrf(),"X-Requested-With":"XMLHttpRequest"},
      body:data,
    });
    let result;
    try { result = await response.json(); } catch (_) { throw Error("The server returned an invalid response."); }
    if (!response.ok || !result.success) {
      let message = result.message || "Unable to save changes.";
      if (result.errors) message += "\n" + Object.values(result.errors).flat().join("\n");
      throw Error(message);
    }
    return result;
  }
  function openModal(modal) {
    state.lastFocused = document.activeElement;
    modal.hidden = false;
    document.body.style.overflow = "hidden";
    modal.querySelector("input:not([type=hidden]),select,button")?.focus();
  }
  function closeModal(modal) {
    modal.hidden = true;
    if (memberModal.hidden && roleModal.hidden) document.body.style.overflow = "";
    state.lastFocused?.focus?.();
  }
  root.addEventListener("click", (event) => {
    const closer = event.target.closest("[data-ac-close]");
    if (closer) {
      const modal = closer.closest(".ac-modal");
      if (modal) closeModal(modal);
      return;
    }
    const action = event.target.closest("[data-action]");
    if (!action) return;
    const record = state.records.get(Number(action.dataset.id));
    if (!record) return;
    if (action.dataset.action === "edit") {
      if (state.mode === "members") editMember(record);
      else editRole(record);
    } else if (action.dataset.action === "delete") {
      confirmDelete(record);
    }
  });
  document.addEventListener("keydown", (event) => {
    if (event.key === "Escape") {
      if (!memberModal.hidden) closeModal(memberModal);
      if (!roleModal.hidden) closeModal(roleModal);
    }
    if (event.key !== "Tab") return;
    const active = !roleModal.hidden ? roleModal : !memberModal.hidden ? memberModal : null;
    if (!active) return;
    const candidates = Array.from(active.querySelectorAll('button:not(:disabled),input:not(:disabled),select:not(:disabled),textarea:not(:disabled),[tabindex="0"]')).filter(el => el.offsetParent !== null);
    if (!candidates.length) return;
    const first = candidates[0], last = candidates[candidates.length - 1];
    if (event.shiftKey && document.activeElement === first) { event.preventDefault(); last.focus(); }
    else if (!event.shiftKey && document.activeElement === last) { event.preventDefault(); first.focus(); }
  });

  let currentEditMember = null;
  function editMember(record = null) {
    if (!canManageMembers) return;
    currentEditMember = record;
    byId("acMemberForm").reset();
    byId("acMemberError").hidden = true;
    byId("acMemberId").value = record?.id || "";
    byId("acUserId").value = record?.user_id || "";
    byId("acMemberRole").value = record?.role_id || "";
    byId("acMemberStatus").value = record ? (record.is_active ? "1" : "0") : "1";
    byId("acMemberModalTitle").textContent = record ? "Edit company membership" : "Assign existing user";
    byId("acMemberUserPicker").hidden = Boolean(record);
    const selected = byId("acMemberSelected");
    selected.hidden = !record;
    selected.textContent = record ? `${record.name || record.username} (@${record.username})` : "";
    byId("acUserSuggestions").hidden = true;
    byId("acUserSearch").value = "";
    openModal(memberModal);
  }
  byId("acAddMember")?.addEventListener("click", () => editMember());
  byId("acMemberForm").addEventListener("submit", async (event) => {
    event.preventDefault();
    const button = byId("acMemberSubmit"), errorBox = byId("acMemberError");
    const data = new FormData(byId("acMemberForm"));
    const url = currentEditMember
      ? root.dataset.memberUpdateTemplate.replace("999999999", String(currentEditMember.id))
      : root.dataset.memberCreateUrl;
    button.disabled = true; errorBox.hidden = true;
    try {
      const result = await sendForm(url, data);
      closeModal(memberModal);
      toastMessage(result.message || "Membership saved.");
      resetList();
    } catch (error) {
      errorBox.textContent = error.message;
      errorBox.hidden = false;
    } finally { button.disabled = false; }
  });

  async function findUsers() {
    const query = byId("acUserSearch").value.trim();
    const box = byId("acUserSuggestions");
    byId("acUserId").value = "";
    if (state.userController) state.userController.abort();
    if (query.length < 2) { box.hidden = true; box.replaceChildren(); return; }
    const controller = new AbortController();
    state.userController = controller;
    try {
      const result = await fetch(root.dataset.userUrl + "?q=" + encodeURIComponent(query), {credentials:"same-origin",headers:{"X-Requested-With":"XMLHttpRequest"},signal:controller.signal});
      if (!result.ok) throw Error("Search failed.");
      const body = await result.json();
      if (controller !== state.userController) return;
      box.replaceChildren();
      const matches = Array.isArray(body.users) ? body.users : [];
      matches.forEach((user) => {
        const button = document.createElement("button");
        button.type = "button";
        button.className = "ac-user-option";
        const label = document.createElement("strong");
        label.textContent = user.name || user.username;
        const sub = document.createElement("small");
        sub.textContent = "@" + user.username + (user.email ? " / " + user.email : "");
        button.append(label, sub);
        button.addEventListener("click", () => {
          byId("acUserId").value = String(user.id);
          byId("acUserSearch").value = user.name || user.username;
          box.hidden = true;
        });
        box.append(button);
      });
      if (!matches.length) {
        const emptyOption = document.createElement("small");
        emptyOption.textContent = "No available users found.";
        box.append(emptyOption);
      }
      box.hidden = false;
    } catch (err) {
      if (err.name !== "AbortError") toastMessage("User search failed.", true);
    }
  }
  byId("acUserSearch").addEventListener("input", () => {
    clearTimeout(state.userTimer);
    state.userTimer = setTimeout(findUsers, 230);
  });

  let currentEditRole = null;
  function editRole(record = null) {
    if (!canManageRoles || (record?.is_system && !isPlatformAdmin)) return;
    currentEditRole = record;
    byId("acRoleForm").reset();
    byId("acRoleError").hidden = true;
    byId("acRoleId").value = record?.id || "";
    byId("acRoleName").value = record?.name || "";
    byId("acRoleCode").value = record?.code || "";
    byId("acRoleCode").readOnly = Boolean(record?.is_system);
    byId("acRoleDescription").value = record?.description || "";
    const permissionSet = new Set(record?.permissions || []);
    root.querySelectorAll("[data-ac-permission]").forEach((input) => { input.checked = permissionSet.has(input.value); });
    const grants = record?.module_permissions || {};
    root.querySelectorAll("[data-ac-module]").forEach((input) => {
      input.checked = Array.isArray(grants[input.dataset.acModule]) && grants[input.dataset.acModule].includes(input.value);
    });
    byId("acRoleModalTitle").textContent = record ? "Edit company role" : "Create company role";
    openModal(roleModal);
  }
  byId("acAddRole")?.addEventListener("click", () => editRole());
  root.querySelectorAll("[data-ac-module]").forEach((input) => input.addEventListener("change", () => {
    if (!input.checked || input.value === "view") return;
    const row = Array.from(root.querySelectorAll("[data-ac-module]")).find((other) => other.dataset.acModule === input.dataset.acModule && other.value === "view");
    if (row) row.checked = true;
  }));
  byId("acRoleForm").addEventListener("submit", async (event) => {
    event.preventDefault();
    const data = new FormData(byId("acRoleForm"));
    const permissions = Array.from(root.querySelectorAll("[data-ac-permission]:checked"), (input) => input.value);
    const modulePermissions = {};
    root.querySelectorAll("[data-ac-module]:checked").forEach((input) => {
      const key = input.dataset.acModule;
      (modulePermissions[key] ||= []).push(input.value);
    });
    data.set("permissions", JSON.stringify(permissions));
    data.set("module_permissions", JSON.stringify(modulePermissions));
    const url = currentEditRole
      ? root.dataset.roleUpdateTemplate.replace("999999999", String(currentEditRole.id))
      : root.dataset.roleCreateUrl;
    const button = byId("acRoleSubmit"), errorBox = byId("acRoleError");
    button.disabled = true; errorBox.hidden = true;
    try {
      const result = await sendForm(url, data);
      closeModal(roleModal);
      const select = byId("acMemberRole");
      let option = select.querySelector('option[value="' + String(result.role.id) + '"]');
      if (!option) { option = new Option(result.role.name, String(result.role.id)); select.add(option); }
      else option.textContent = result.role.name;
      toastMessage(result.message || "Role saved.");
      if (state.mode === "roles") resetList();
    } catch (error) {
      errorBox.textContent = error.message;
      errorBox.hidden = false;
    } finally { button.disabled = false; }
  });

  function confirmDelete(role) {
    if (!canManageRoles || role.is_system) return;
    const layer = document.createElement("div");
    layer.className = "ac-modal";
    layer.setAttribute("role", "dialog");
    layer.setAttribute("aria-modal", "true");
    const backdrop = document.createElement("div");
    backdrop.className = "ac-backdrop";
    const panel = document.createElement("section");
    panel.className = "ac-modal-panel";
    const heading = document.createElement("div");
    heading.className = "ac-modal-head";
    const title = document.createElement("h2");
    title.textContent = "Delete company role?";
    heading.append(title);
    const body = document.createElement("div");
    body.className = "ac-modal-body";
    const message = document.createElement("p");
    message.textContent = `Delete ${role.name}? Roles assigned to members cannot be deleted.`;
    body.append(message);
    const actions = document.createElement("div");
    actions.className = "ac-modal-actions";
    const cancel = document.createElement("button");
    cancel.className = "ac-button ac-button-muted";
    cancel.textContent = "Cancel";
    const confirm = document.createElement("button");
    confirm.className = "ac-button ac-button-primary";
    confirm.textContent = "Delete role";
    actions.append(cancel, confirm);
    panel.append(heading, body, actions);
    layer.append(backdrop, panel);
    root.append(layer);
    const close = () => { layer.remove(); document.body.style.overflow = ""; };
    backdrop.addEventListener("click", close);
    cancel.addEventListener("click", close);
    confirm.addEventListener("click", async () => {
      confirm.disabled = true;
      try {
        const url = root.dataset.roleDeleteTemplate.replace("999999999", String(role.id));
        const result = await sendForm(url, new FormData());
        const option = byId("acMemberRole").querySelector('option[value="' + String(role.id) + '"]');
        option?.remove();
        toastMessage(result.message || "Role deleted.");
        close();
        resetList();
      } catch (error) { toastMessage(error.message, true); confirm.disabled = false; }
    });
    document.body.style.overflow = "hidden";
    cancel.focus();
  }

  tabs.forEach((tab) => tab.addEventListener("click", () => {
    if (state.mode === tab.dataset.acTab) return;
    state.mode = tab.dataset.acTab;
    tabs.forEach((item) => {
      const current = item === tab;
      item.classList.toggle("is-active", current);
      item.setAttribute("aria-selected", String(current));
    });
    search.value = "";
    status.value = "all";
    state.query = "";
    state.status = "all";
    setTableHeaders();
    resetList();
  }));
  search.addEventListener("input", () => {
    clearTimeout(state.timer);
    state.timer = setTimeout(() => { state.query = search.value.trim(); resetList(); }, 220);
  });
  status.addEventListener("change", () => { state.status = status.value; resetList(); });
  byId("acRetry").addEventListener("click", () => { state.hasMore = true; state.nextPage ||= 1; loadNext(); });
  if ("IntersectionObserver" in window) {
    const observer = new IntersectionObserver((entries) => {
      if (entries.some((entry) => entry.isIntersecting)) loadNext();
    }, {rootMargin:"250px 0px", threshold:0});
    observer.observe(sentinel);
    window.addEventListener("pagehide", () => observer.disconnect(), {once:true});
  }
  setTableHeaders();
  resetList();
})();
