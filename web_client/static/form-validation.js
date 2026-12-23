(() => {
  "use strict";
  let serial = 0;
  const errors = new WeakMap();
  const pending = new Set();
  const isField = (field) => field instanceof HTMLInputElement || field instanceof HTMLTextAreaElement || field instanceof HTMLSelectElement;
  const labelFor = (field) => {
    const label = field.labels?.[0]?.cloneNode(true);
    label?.querySelectorAll("input, textarea, select, small, .field-error, .field-limit").forEach((node) => node.remove());
    return field.dataset.validationLabel || label?.textContent.trim().slice(0, 80) || field.name || "此项";
  };
  const reasonFor = (field) => {
    const validity = field.validity;
    if (validity.valueMissing) return "请填写此项";
    if (validity.badInput) return "请输入有效数字";
    if (validity.rangeOverflow) return `不能大于 ${field.max}`;
    if (validity.rangeUnderflow) return `不能小于 ${field.min}`;
    if (validity.stepMismatch) return field.step === "" || field.step === "1" ? "请输入整数" : `请按 ${field.step} 的步长填写`;
    if (validity.tooLong) return `最多 ${field.maxLength} 字，当前 ${field.value.length} 字`;
    if (validity.tooShort) return `至少 ${field.minLength} 字`;
    if (validity.typeMismatch) return field.type === "email" ? "请输入有效邮箱地址" : "请输入有效网址";
    if (validity.patternMismatch) return field.title || "格式不符合要求，请检查输入";
    return field.validationMessage || "请检查此项";
  };
  const feedbackFor = (form) => {
    let box = form.querySelector(":scope > [data-form-feedback]");
    if (!box) {
      box = document.createElement("div");
      box.className = "form-feedback";
      box.dataset.formFeedback = "1";
      box.setAttribute("role", "alert");
      box.tabIndex = -1;
      box.hidden = true;
      form.prepend(box);
    }
    return box;
  };
  const markField = (field, reason) => {
    if (!field.dataset.validationErrorId) field.dataset.validationErrorId = `field-error-${++serial}`;
    const id = field.dataset.validationErrorId;
    let node = document.getElementById(id);
    if (!node) {
      node = document.createElement("small");
      node.id = id;
      node.className = "field-error";
      field.insertAdjacentElement("afterend", node);
    }
    node.textContent = reason;
    field.setAttribute("aria-invalid", "true");
    field.setAttribute("aria-describedby", [...new Set((field.getAttribute("aria-describedby") || "").split(/\s+/).filter(Boolean).concat(id))].join(" "));
  };
  const clearField = (field) => {
    const id = field.dataset.validationErrorId;
    if (id) document.getElementById(id)?.remove();
    field.removeAttribute("aria-invalid");
    const described = (field.getAttribute("aria-describedby") || "").split(/\s+/).filter((item) => item && item !== id);
    if (described.length) field.setAttribute("aria-describedby", described.join(" "));
    else field.removeAttribute("aria-describedby");
  };
  const focusField = (field) => {
    field.dispatchEvent(new CustomEvent("portal:reveal-field", { bubbles: true }));
    for (let branch = field.closest("details"); branch; branch = branch.parentElement?.closest("details")) branch.open = true;
    const panel = field.closest("[data-group-section-panel]");
    if (panel?.hidden && panel.id) window.location.hash = panel.id;
    window.requestAnimationFrame(() => { field.focus({ preventScroll: true }); field.scrollIntoView({ block: "center", behavior: "auto" }); });
  };
  const showErrors = (form, entries, message = "") => {
    const box = feedbackFor(form);
    box.replaceChildren();
    const title = document.createElement("strong");
    title.textContent = "未保存";
    box.append(title);
    const list = document.createElement("ul");
    for (const [field, reason] of entries) {
      markField(field, reason);
      const item = document.createElement("li");
      const button = document.createElement("button");
      button.type = "button";
      button.textContent = `${labelFor(field)}：${reason}`;
      button.addEventListener("click", () => focusField(field));
      item.append(button); list.append(item);
    }
    if (entries.length) box.append(list);
    if (message) { const detail = document.createElement("p"); detail.textContent = message; box.append(detail); }
    const hint = document.createElement("p");
    hint.textContent = "填写内容已保留，修改后重新保存。";
    box.append(hint); box.hidden = false;
  };
  document.addEventListener("invalid", (event) => {
    const field = event.target;
    if (!isField(field) || !field.form) return;
    event.preventDefault();
    const form = field.form;
    const entries = errors.get(form) || new Map();
    entries.set(field, reasonFor(field)); errors.set(form, entries);
    if (pending.has(form)) return;
    pending.add(form);
    window.requestAnimationFrame(() => {
      pending.delete(form);
      showErrors(form, [...entries]);
      focusField(entries.keys().next().value);
    });
  }, true);
  const updateField = (event) => {
    const field = event.target;
    if (!isField(field) || !field.form) return;
    if (field.dataset.lengthError) { field.setCustomValidity(""); delete field.dataset.lengthError; }
    if (field.maxLength >= 0 && field.value.length > field.maxLength) {
      field.setCustomValidity(`最多 ${field.maxLength} 字，当前 ${field.value.length} 字`);
      field.dataset.lengthError = "1";
    }
    const entries = errors.get(field.form);
    if (entries?.has(field)) {
      if (field.validity.valid) { entries.delete(field); clearField(field); }
      else entries.set(field, reasonFor(field));
      if (entries.size) showErrors(field.form, [...entries]);
      else feedbackFor(field.form).hidden = true;
    }
  };
  document.addEventListener("input", updateField);
  document.addEventListener("change", updateField);
  document.addEventListener("focusin", (event) => {
    const field = event.target;
    if (!isField(field) || !field.form || field.type === "password") return;
    const range = field.type === "number" && (field.min !== "" || field.max !== "");
    if (!range && !(field.maxLength > 0)) return;
    let hint = field.parentElement.querySelector(".field-limit");
    if (!hint) { hint = document.createElement("small"); hint.className = "field-limit"; field.insertAdjacentElement("afterend", hint); }
    hint.textContent = range ? `允许范围：${field.min || "不限"}–${field.max || "不限"}${!field.step || field.step === "1" ? "，须为整数" : ""}` : `最多 ${field.maxLength} 字`;
  });
  const resetBusy = (form) => {
    delete form.dataset.busy; form.removeAttribute("aria-busy");
    form.querySelectorAll("button[data-busy='1']").forEach((button) => {
      button.disabled = false; delete button.dataset.busy; button.removeAttribute("aria-busy");
      if (button.dataset.originalMarkup !== undefined) button.innerHTML = button.dataset.originalMarkup;
    });
    form.querySelectorAll("[data-submit-proxy]").forEach((node) => node.remove());
    document.documentElement.classList.remove("is-navigating");
  };
  document.addEventListener("submit", async (event) => {
    const form = event.target;
    if (!(form instanceof HTMLFormElement) || event.defaultPrevented || !form.matches("[data-feature-form]")) return;
    const endpoint = new URL(form.action, window.location.href);
    if (endpoint.origin !== window.location.origin || !/\/groups\/[^/]+\/features\/[^/]+$/.test(endpoint.pathname)) return;
    event.preventDefault();
    if (form.dataset.saving === "1") return;
    form.dataset.saving = "1";
    form.querySelectorAll("[aria-invalid='true']").forEach(clearField);
    errors.delete(form); feedbackFor(form).hidden = true;
    const controller = new AbortController();
    const timer = window.setTimeout(() => controller.abort(), 30000);
    try {
      const response = await fetch(endpoint, { method: "POST", body: new FormData(form), credentials: "same-origin", headers: { Accept: "application/json" }, signal: controller.signal });
      if (response.redirected) throw new Error("登录或访问权限已变化，请确认登录状态后重试。");
      const data = await response.json().catch(() => ({}));
      if (!response.ok || data.status !== "ok") {
        const field = [...form.elements].find((item) => item.name === data.field && isField(item) && item.type !== "hidden");
        const message = typeof data.detail === "string" ? data.detail : `保存未完成（HTTP ${response.status}），请稍后重试。`;
        const entries = field ? [[field, message]] : [];
        errors.set(form, new Map(entries)); showErrors(form, entries, field ? "" : message);
        if (field) focusField(field); else { feedbackFor(form).focus(); feedbackFor(form).scrollIntoView({ block: "center" }); }
        return;
      }
      const target = new URL(data.redirect, window.location.href);
      if (target.origin !== window.location.origin) throw new Error("保存结果地址无效，请刷新查看状态。");
      form.dispatchEvent(new CustomEvent("portal:form-saved", { bubbles: true }));
      if (target.pathname === window.location.pathname && target.search === window.location.search) {
        // Assigning only the fragment keeps the old draft and password inputs.
        window.history.replaceState(null, "", target.href);
        window.location.reload();
      } else {
        window.location.assign(target.href);
      }
    } catch (error) {
      showErrors(form, [], error.name === "AbortError" ? "保存请求超时，当前内容已保留。请先查看配置状态再重试。" : error.message || "暂时无法连接服务器，请稍后重试。");
      feedbackFor(form).scrollIntoView({ block: "center" });
    } finally {
      window.clearTimeout(timer); delete form.dataset.saving; resetBusy(form);
    }
  });
  document.querySelectorAll("[data-rcon-test]").forEach((button) => {
    const form = button.form;
    const output = form.querySelector("[data-rcon-result]");
    let revision = 0;
    form.addEventListener("input", () => {
      revision++;
      output.textContent = "设置已更改，请重新测试。";
    });
    button.addEventListener("click", async () => {
      const current = revision;
      const body = new FormData(form);
      body.set("test_connection", "1");
      button.disabled = true;
      output.textContent = "正在读取游戏时间…";
      try {
        const response = await fetch(form.action, {
          method: "POST", body, credentials: "same-origin", redirect: "error",
          headers: { Accept: "application/json" }, signal: AbortSignal.timeout(20000)
        });
        const data = await response.json();
        if (revision === current) output.textContent = data.detail || "测试失败，请重新登录后重试。";
      } catch {
        if (revision === current) output.textContent = "测试未完成，请检查网络和登录状态。";
      } finally {
        button.disabled = false;
      }
    });
  });
})();
