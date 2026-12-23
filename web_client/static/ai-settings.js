(() => {
  "use strict";
  document.querySelectorAll("[data-ai-settings]").forEach((form) => {
    const roleInput = form.querySelector("[data-ai-personas-value]");
    const connectionInput = form.querySelector("[data-ai-connections-value]");
    const roleDefault = form.querySelector("[data-ai-persona-default]");
    const connectionDefault = form.querySelector("[data-ai-connection-default]");
    const tabs = [...form.querySelectorAll("[data-ai-tab]")];
    let roles, connections, presets;
    try {
      roles = JSON.parse(roleInput.value || "[]");
      connections = JSON.parse(connectionInput.value || "[]");
      presets = JSON.parse(form.querySelector("[data-ai-persona-presets]").textContent);
      if (!Array.isArray(roles) || !Array.isArray(connections)) return;
    } catch (_) { return; }
    const initial = { roles: structuredClone(roles), connections: structuredClone(connections), role: roleDefault.value, connection: connectionDefault.value };
    const selectTab = (name, focus = false) => {
      tabs.forEach((button) => {
        const selected = button.dataset.aiTab === name;
        button.setAttribute("aria-selected", String(selected));
        button.tabIndex = selected ? 0 : -1;
        if (selected && focus) button.focus();
      });
      form.querySelectorAll("[data-ai-page]").forEach((page) => { page.hidden = page.dataset.aiPage !== name; });
      try { sessionStorage.setItem(`ai-tab:${location.pathname}`, name); } catch (_) { /* Optional navigation memory. */ }
    };
    let remembered;
    try { remembered = sessionStorage.getItem(`ai-tab:${location.pathname}`); } catch (_) { /* Storage can be disabled. */ }
    selectTab(tabs.some((tab) => tab.dataset.aiTab === remembered) ? remembered : "roles");
    tabs.forEach((button, index) => {
      button.addEventListener("click", () => selectTab(button.dataset.aiTab));
      button.addEventListener("keydown", (event) => {
        let target;
        if (event.key === "ArrowRight") target = tabs[(index + 1) % tabs.length];
        if (event.key === "ArrowLeft") target = tabs[(index + tabs.length - 1) % tabs.length];
        if (event.key === "Home") target = tabs[0];
        if (event.key === "End") target = tabs.at(-1);
        if (target) { event.preventDefault(); selectTab(target.dataset.aiTab, true); }
      });
    });
    form.addEventListener("portal:reveal-field", (event) => {
      const page = event.target.closest("[data-ai-page]");
      if (page) selectTab(page.dataset.aiPage);
      if (event.target.type === "hidden") {
        const card = page?.querySelector(".ai-saved-card");
        if (card) { card.open = true; card.querySelector("input,select,textarea")?.focus(); }
      }
    });
    const notify = (input) => input.dispatchEvent(new Event("input", { bubbles: true }));
    const sync = () => {
      roleInput.value = JSON.stringify(roles);
      connectionInput.value = JSON.stringify(connections);
    };
    const options = (select, items, defaultLabel) => {
      const value = select.value;
      select.replaceChildren(new Option(defaultLabel, ""));
      items.forEach((item) => select.add(new Option(item.name || "未命名", item.id)));
      select.value = items.some((item) => item.id === value) ? value : "";
    };
    const connectionName = (id) => connections.find((item) => item.id === id)?.name || "默认接口";
    const updateRoleTitles = () => {
      form.querySelectorAll("[data-ai-persona-list] > details").forEach((card, index) => {
        const role = roles[index];
        card.querySelector("[data-item-title]").textContent = role.name || "新角色";
        card.querySelector("[data-item-meta]").textContent = `${connectionName(role.connection_id)} · ${role.model || "使用接口模型"}`;
      });
    };
    const refreshChoices = () => {
      options(roleDefault, roles, "默认助手");
      options(connectionDefault, connections, "原有接口");
      form.querySelectorAll("[data-persona-field=connection_id]").forEach((select) => options(select, connections, "跟随默认接口"));
      updateRoleTitles();
    };
    const notice = document.createElement("p"); notice.className = "field-error"; notice.setAttribute("role", "alert"); notice.hidden = true;
    connectionDefault.parentElement.after(notice);
    const render = (kind, expanded = "") => {
      const isRole = kind === "persona";
      const items = isRole ? roles : connections;
      const list = form.querySelector(`[data-ai-${kind}-list]`);
      const template = form.querySelector(`[data-ai-${kind}-template]`);
      list.replaceChildren();
      if (!items.length) {
        const empty = document.createElement("p"); empty.className = "ai-empty";
        empty.textContent = isRole ? "还没有角色，添加后可在群里切换。" : "可添加不同服务商的接口，再为角色选择。";
        list.append(empty);
      }
      items.forEach((item) => {
        const card = template.content.firstElementChild.cloneNode(true);
        card.open = item.id === expanded;
        const title = card.querySelector("[data-item-title]");
        const meta = card.querySelector("[data-item-meta]");
        const describe = () => {
          title.textContent = item.name || (isRole ? "新角色" : "新接口");
          meta.textContent = isRole ? `${connectionName(item.connection_id)} · ${item.model || "使用接口模型"}` : `${item.api_type} · ${item.model || "尚未填写模型"}`;
        };
        card.querySelectorAll(`[data-${isRole ? "persona" : "connection"}-field]`).forEach((field) => {
          const key = isRole ? field.dataset.personaField : field.dataset.connectionField;
          if (key === "connection_id") options(field, connections, "跟随默认接口");
          if (field.type === "checkbox") field.checked = Boolean(item[key]);
          else field.value = item[key] || "";
          if (key === "api_key") field.placeholder = item.api_key_configured ? "已保存，留空保留" : "本地无鉴权服务可留空";
          field.addEventListener("input", () => {
            item[key] = field.type === "checkbox" ? field.checked : field.value;
            sync(); describe(); refreshChoices(); notify(isRole ? roleInput : connectionInput);
          });
        });
        card.querySelector("[data-connection-preset]")?.addEventListener("change", (event) => {
          const option = event.target.selectedOptions[0];
          if (!option.dataset.apiType) return;
          for (const [key, value] of [["api_type", option.dataset.apiType], ["base_url", option.dataset.apiUrl]]) {
            const field = card.querySelector(`[data-connection-field=${key}]`);
            field.value = value; field.dispatchEvent(new Event("input", { bubbles: true }));
          }
        });
        card.querySelector(`[data-ai-${kind}-delete]`).addEventListener("click", () => {
          if (!isRole) {
            const used = roles.filter((role) => role.connection_id === item.id);
            if (used.length || connectionDefault.value === item.id) {
              notice.textContent = used.length ? `请先修改角色使用的接口：${used.map((role) => role.name).join("、")}` : "请先选择其他默认接口。";
              notice.hidden = false; return;
            }
          }
          notice.hidden = true;
          if (isRole) roles = roles.filter((role) => role.id !== item.id);
          else connections = connections.filter((connection) => connection.id !== item.id);
          sync(); render(kind); refreshChoices(); notify(isRole ? roleInput : connectionInput);
        });
        card.addEventListener("toggle", () => {
          if (card.open) list.querySelectorAll(":scope > details").forEach((other) => { if (other !== card) other.open = false; });
        });
        describe(); list.append(card);
      });
      form.querySelectorAll(`[data-ai-${kind}-add]${isRole ? ", [data-ai-persona-apply]" : ""}`).forEach((button) => { button.disabled = items.length >= 12 || Boolean(button.closest("fieldset[disabled]")); });
      form.querySelector("[data-ai-role-count]").textContent = `(${roles.length}/12)`;
    };
    const add = (kind, preset = {}) => {
      const isRole = kind === "persona";
      const items = isRole ? roles : connections;
      if (items.length >= 12) return;
      const id = `${kind}_${crypto.randomUUID().replaceAll("-", "")}`;
      items.push(isRole ? { id, name: "", model: "", system_prompt: "", connection_id: "", ...preset } : { id, name: "", api_type: "ollama", base_url: "http://127.0.0.1:11434", model: "", api_key: "" });
      sync(); render(kind, id); refreshChoices(); notify(isRole ? roleInput : connectionInput);
      form.querySelector(`[data-ai-${kind}-list] > details:last-child input`)?.focus();
    };
    form.querySelector("[data-ai-persona-add]").addEventListener("click", () => add("persona"));
    form.querySelector("[data-ai-connection-add]").addEventListener("click", () => add("connection"));
    form.querySelector("[data-ai-persona-apply]").addEventListener("click", () => {
      const value = form.querySelector("[data-ai-persona-preset]").value;
      const preset = value === "" ? null : presets[Number(value)];
      if (preset && !roles.some((role) => role.name === preset.name)) { const { id, ...fields } = preset; add("persona", fields); }
    });
    connectionDefault.addEventListener("change", updateRoleTitles);
    form.addEventListener("submit", sync, { capture: true });
    form.addEventListener("reset", () => setTimeout(() => {
      roles = structuredClone(initial.roles); connections = structuredClone(initial.connections);
      render("persona"); render("connection"); refreshChoices();
      roleDefault.value = initial.role; connectionDefault.value = initial.connection; sync();
    }, 0));
    render("persona"); render("connection"); refreshChoices(); sync();
  });
})();
