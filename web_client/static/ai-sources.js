(() => {
  "use strict";
  document.querySelectorAll("[data-ai-sources]").forEach((panel) => {
    const form = panel.closest("form"); const input = panel.querySelector("[data-ai-sources-value]");
    const list = panel.querySelector("[data-ai-source-list]"); const template = panel.querySelector("template");
    let items;
    try { items = JSON.parse(input.value || "[]"); if (!Array.isArray(items)) return; } catch (_) { return; }
    const initial = structuredClone(items);
    const sync = (notify = true) => { input.value = JSON.stringify(items); if (notify) input.dispatchEvent(new Event("input", { bubbles: true })); };
    const render = (expanded = "") => {
      list.replaceChildren();
      if (!items.length) { const empty = document.createElement("p"); empty.className = "ai-empty"; empty.textContent = "还没有视频资料。"; list.append(empty); }
      items.forEach((item) => {
        const card = template.content.firstElementChild.cloneNode(true); card.open = item.id === expanded;
        const describe = () => {
          card.querySelector("[data-source-title]").textContent = item.title || "新视频资料";
          card.querySelector("[data-source-meta]").textContent = `${item.enabled ? "已启用" : "待核对"} · ${item.game_version || "尚未填写版本"}`;
          for (const name of ["notes", "game_version"]) card.querySelector(`[data-source-field=${name}]`).required = Boolean(item.enabled);
        };
        card.querySelectorAll("[data-source-field]").forEach((field) => {
          const key = field.dataset.sourceField;
          if (field.type === "checkbox") field.checked = Boolean(item[key]); else field.value = item[key] || "";
          field.addEventListener("input", () => {
            item[key] = field.type === "checkbox" ? field.checked : field.value;
            if (key === "url") { item.enabled = false; card.querySelector('[data-source-field="enabled"]').checked = false; }
            sync(); describe();
          });
        });
        card.querySelector("[data-ai-source-delete]").addEventListener("click", () => { items = items.filter((entry) => entry.id !== item.id); sync(); render(); });
        card.querySelector("[data-ai-source-inspect]").addEventListener("click", async (event) => {
          const button = event.currentTarget; const status = card.querySelector("[data-source-status]");
          const controller = new AbortController(); const timer = setTimeout(() => controller.abort(), 18000);
          button.disabled = true; status.textContent = "正在读取公开信息…";
          const originalUrl = item.url; const originalNotes = item.notes;
          const originalFields = { title: item.title, published_on: item.published_on, notes: item.notes };
          try {
            const data = new FormData(); data.set("csrf_token", form.querySelector("[name=csrf_token]").value); data.set("url", originalUrl || "");
            const response = await fetch(panel.dataset.inspectUrl, { method: "POST", body: data, credentials: "same-origin", redirect: "error", headers: { Accept: "application/json" }, signal: controller.signal });
            const value = await response.json(); if (!response.ok) throw new Error(value.detail || "读取未完成，请手动填写。");
            if (!items.includes(item) || item.url !== originalUrl) return;
            for (const key of ["title", "published_on", "notes"]) {
              if (!value[key] || item[key] !== originalFields[key] || (key === "notes" && originalNotes)) continue;
              item[key] = value[key]; card.querySelector(`[data-source-field=${key}]`).value = value[key];
            }
            item.url = value.url; card.querySelector("[data-source-field=url]").value = value.url;
            status.textContent = value.message; sync(); describe();
          } catch (error) { if (card.isConnected) status.textContent = error.name === "AbortError" ? "读取超时，请手动填写已核对要点。" : error.message; }
          finally { clearTimeout(timer); button.disabled = false; }
        });
        describe(); list.append(card);
      });
      panel.querySelector("[data-ai-source-add]").disabled = items.length >= 12 || Boolean(panel.closest("fieldset[disabled]"));
    };
    panel.querySelector("[data-ai-source-add]").addEventListener("click", () => {
      if (items.length >= 12) return;
      const id = `video_${crypto.randomUUID().replaceAll("-", "")}`;
      items.push({ id, title: "", url: "", topics: "", published_on: "", game_version: "", notes: "", enabled: false });
      sync(); render(id); list.lastElementChild.querySelector("input")?.focus();
    });
    form.addEventListener("submit", () => sync(false), { capture: true });
    form.addEventListener("reset", () => setTimeout(() => { items = structuredClone(initial); render(); sync(false); }, 0));
    render(); sync(false);
  });
})();
