(() => {
  "use strict";
  if (!document.body.dataset.workspace) return;

  const sidebar = document.getElementById("workspace-sidebar");
  const toggles = [...document.querySelectorAll("[data-navigation-toggle]")];
  const backdrop = document.querySelector(".navigation-backdrop");
  const mobile = window.matchMedia("(max-width: 900px)");
  const closeNavigation = (restoreFocus = false) => {
    document.body.classList.remove("navigation-open");
    toggles.forEach((button) => button.setAttribute("aria-expanded", "false"));
    if (backdrop) backdrop.hidden = true;
    if (restoreFocus) document.querySelector(".navigation-toggle")?.focus();
  };
  toggles.forEach((button) => button.addEventListener("click", () => {
    if (!sidebar || !mobile.matches) return;
    if (document.body.classList.contains("navigation-open")) {
      closeNavigation(true);
      return;
    }
    document.body.classList.add("navigation-open");
    toggles.forEach((toggle) => toggle.setAttribute("aria-expanded", "true"));
    if (backdrop) backdrop.hidden = false;
    const activeLink = [...sidebar.querySelectorAll("a[aria-current='page']")]
      .find((link) => link.getClientRects().length);
    (activeLink || sidebar.querySelector("a[href]"))?.focus();
  }));
  sidebar?.addEventListener("click", (event) => {
    if (event.target.closest("a[href]")) closeNavigation();
  });
  document.addEventListener("keydown", (event) => {
    if (!document.body.classList.contains("navigation-open")) return;
    if (event.key === "Escape") {
      event.preventDefault();
      closeNavigation(true);
    } else if (event.key === "Tab" && sidebar) {
      const controls = [...sidebar.querySelectorAll("a[href], button, summary, input, select")]
        .filter((element) => !element.disabled && element.getClientRects().length);
      const first = controls[0];
      const last = controls.at(-1);
      if (event.shiftKey && document.activeElement === first) {
        event.preventDefault();
        last?.focus();
      } else if (!event.shiftKey && document.activeElement === last) {
        event.preventDefault();
        first?.focus();
      }
    }
  });
  mobile.addEventListener("change", () => closeNavigation());

  if (!document.querySelector(".app-layout")) return;
  const indicator = document.querySelector("[data-draft-indicator]");
  const forms = [...document.querySelectorAll(".page form[method='post']")]
    .filter((form) => !form.matches("[data-no-draft]"));
  const snapshot = (form) => JSON.stringify([...new FormData(form)].filter(
    ([name]) => name !== "csrf_token"
  ).map(([name, value]) => [name, value instanceof File
    ? (value.name ? [value.name, value.size, value.lastModified] : []) : value]));
  const initial = new Map(forms.map((form) => [form, snapshot(form)]));
  let submittedForm = null;
  const dirtyForms = () => forms.filter((form) =>
    form.isConnected && !form.closest(".gift-dialog:not([open])") && snapshot(form) !== initial.get(form)
  );
  const updateDraftStatus = () => {
    if (indicator) indicator.hidden = dirtyForms().length === 0;
  };
  forms.forEach((form) => {
    form.addEventListener("input", updateDraftStatus);
    form.addEventListener("change", updateDraftStatus);
    form.addEventListener("reset", () => queueMicrotask(updateDraftStatus));
  });
  document.addEventListener("portal:gift-dialog-loaded", (event) => {
    // Product and card editors populate their forms from the selected inventory row.
    for (const form of event.target.querySelectorAll("form")) {
      if (initial.has(form)) initial.set(form, snapshot(form));
    }
    updateDraftStatus();
  });
  document.addEventListener("portal:form-saved", (event) => {
    if (!initial.has(event.target)) return;
    initial.set(event.target, snapshot(event.target));
    updateDraftStatus();
  });
  document.addEventListener("click", (event) => {
    if (!event.target.closest("[data-gift-inventory] a[href]")) queueMicrotask(updateDraftStatus);
  });
  document.addEventListener("submit", (event) => {
    queueMicrotask(() => {
      submittedForm = !event.defaultPrevented && event.target.method?.toLowerCase() === "post"
        ? event.target : null;
    });
  });
  window.addEventListener("beforeunload", (event) => {
    if (dirtyForms().some((form) => form !== submittedForm)) {
      event.preventDefault();
      event.returnValue = "";
      document.documentElement.classList.remove("is-navigating");
      document.querySelectorAll("a[data-busy='1']").forEach((link) => {
        delete link.dataset.busy;
        link.removeAttribute("aria-busy");
      });
      if (submittedForm) {
        delete submittedForm.dataset.busy;
        submittedForm.removeAttribute("aria-busy");
        submittedForm.querySelectorAll("button[data-busy='1']").forEach((button) => {
          button.disabled = false;
          delete button.dataset.busy;
          button.removeAttribute("aria-busy");
          if (button.dataset.originalMarkup !== undefined) button.innerHTML = button.dataset.originalMarkup;
        });
        submittedForm.querySelectorAll("[data-submit-proxy]").forEach((element) => element.remove());
      }
      submittedForm = null;
    }
  });
  window.addEventListener("pageshow", (event) => {
    submittedForm = null;
    if (!event.persisted) return;
    document.documentElement.classList.remove("is-navigating");
    document.querySelectorAll("[data-busy='1']").forEach((element) => {
      delete element.dataset.busy;
      element.removeAttribute("aria-busy");
      if (element instanceof HTMLButtonElement) {
        element.disabled = false;
        if (element.dataset.originalMarkup !== undefined) element.innerHTML = element.dataset.originalMarkup;
        else if (element.dataset.originalLabel) element.textContent = element.dataset.originalLabel;
      }
    });
    document.querySelectorAll("[data-submit-proxy]").forEach((element) => element.remove());
    closeNavigation();
    updateDraftStatus();
  });

  document.querySelectorAll("[data-table-filter]").forEach((input) => {
    const table = document.getElementById(input.dataset.tableFilter);
    if (!table) return;
    const rows = [...table.querySelectorAll("tbody tr[data-search]")];
    const empty = table.querySelector("[data-filter-empty]");
    const count = document.querySelector(`[data-filter-count='${table.id}']`);
    input.addEventListener("input", () => {
      const query = input.value.trim().toLocaleLowerCase();
      let visible = 0;
      rows.forEach((row) => {
        row.hidden = !row.dataset.search.toLocaleLowerCase().includes(query);
        if (!row.hidden) visible += 1;
      });
      if (empty) empty.hidden = visible !== 0;
      if (count) count.textContent = `${visible} / ${rows.length}`;
    });
  });
})();
