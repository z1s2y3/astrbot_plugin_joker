(() => {
  "use strict";

  // The server stores only approved local image endpoints in these data
  // attributes.  Validate them again before using them in CSS so a future
  // template change cannot turn a background preference into an external URL
  // fetch or a CSS injection point.
  const validThemeAssetUrl = (value) => {
    if (!value) return "";
    try {
      const url = new URL(value, window.location.origin);
      return url.origin === window.location.origin
        && /^\/theme\/assets\/\d+$/.test(url.pathname)
        ? url.pathname
        : "";
    } catch (_) {
      return "";
    }
  };

  const applyPortalAppearance = () => {
    const body = document.body;
    const background = document.querySelector(".theme-background");
    if (!body || !background) return;
    const requestedMode = body.dataset.themeMode || "auto";
    const mode = ["auto", "day", "night"].includes(requestedMode)
      ? requestedMode
      : "auto";
    const hour = new Date().getHours();
    const period = mode === "auto" ? (hour >= 6 && hour < 18 ? "day" : "night") : mode;
    const dayUrl = validThemeAssetUrl(body.dataset.themeDay);
    const nightUrl = validThemeAssetUrl(body.dataset.themeNight);
    // If a customer selected only one image, keep it visible in both periods
    // instead of unexpectedly falling back to the built-in background.
    const imageUrl = period === "day" ? (dayUrl || nightUrl) : (nightUrl || dayUrl);

    document.documentElement.dataset.themePeriod = period;
    if (imageUrl) {
      background.style.backgroundImage = `url("${imageUrl}")`;
      body.classList.add("has-theme-background");
    } else {
      background.style.removeProperty("background-image");
      body.classList.remove("has-theme-background");
    }
  };

  applyPortalAppearance();
  // Keep an already-open dashboard in sync when local time crosses the
  // day/night boundary; this has no server request and does not affect bot
  // synchronization.
  window.setInterval(applyPortalAppearance, 60 * 1000);

  document.querySelectorAll("[data-clear-member-prefix]").forEach((button) => {
    button.addEventListener("click", () => {
      const form = button.closest("form");
      const input = form?.querySelector("[name='member_name_prefix']");
      if (!input) return;
      input.value = "";
      input.dispatchEvent(new Event("input", { bubbles: true }));
      input.focus();
    });
  });

  const bindBulkSelection = (formSelector, checkboxSelector, inputSelector, submitSelector) => {
    document.querySelectorAll(formSelector).forEach((form) => {
      if (!(form instanceof HTMLFormElement)) return;
      const inputContainer = form.querySelector(inputSelector);
      const submit = form.querySelector(submitSelector);
      const checkboxes = Array.from(document.querySelectorAll(checkboxSelector))
        .filter((item) => item instanceof HTMLInputElement);
      const sync = () => {
        const selected = checkboxes
          .filter((item) => item.checked && item.value)
          .map((item) => item.value);
        if (inputContainer instanceof HTMLElement) {
          inputContainer.replaceChildren();
          selected.forEach((userId) => {
            const input = document.createElement("input");
            input.type = "hidden";
            input.name = "user_id";
            input.value = userId;
            inputContainer.append(input);
          });
        }
        if (submit instanceof HTMLButtonElement) submit.disabled = selected.length === 0;
      };
      checkboxes.forEach((checkbox) => checkbox.addEventListener("change", sync));
      sync();
    });
  };
  bindBulkSelection(
    "[data-blacklist-bulk-form]",
    "[data-blacklist-select]",
    "[data-blacklist-bulk-inputs]",
    "[data-blacklist-bulk-submit]",
  );
  bindBulkSelection(
    "[data-global-blacklist-bulk-form]",
    "[data-global-blacklist-select]",
    "[data-global-blacklist-bulk-inputs]",
    "[data-global-blacklist-bulk-submit]",
  );

  // Keep navigation server-rendered (so CSRF and flash messages remain
  // reliable), but make slow network hops obvious and prevent duplicate form
  // submissions when a reverse proxy takes a moment to respond.
  const showBusy = (element, label) => {
    if (!element || element.dataset.busy === "1") return;
    document.documentElement.classList.add("is-navigating");
    element.dataset.busy = "1";
    element.setAttribute("aria-busy", "true");
    if (element.tagName === "BUTTON") {
      element.dataset.originalMarkup = element.innerHTML;
      element.dataset.originalLabel = element.textContent || "";
      element.textContent = label || "处理中…";
      element.disabled = true;
    }
  };

  document.addEventListener("click", (event) => {
    const link = event.target.closest("a[href]");
    if (!link || event.defaultPrevented || link.target === "_blank") return;
    if (link.origin !== window.location.origin || link.href.includes("#")) return;
    showBusy(link, "加载中…");
  }, { capture: true });

  const giftDeleteDialog = document.getElementById("gift-delete-dialog");
  let approvedGiftDelete = null;
  giftDeleteDialog?.addEventListener("close", () => {
    if (giftDeleteDialog.open) return;
    giftDeleteDialog.querySelector("#gift-delete-target").textContent = "";
    giftDeleteDialog.querySelector("[data-gift-confirm-delete]").onclick = null;
  });
  function askGiftDelete(form, submitter) {
    if (!giftDeleteDialog || giftDeleteDialog.open || submitter?.disabled || form.dataset.busy === "1") return;
    let detail = form.dataset.giftTarget;
    if (form.id === "gift-bulk-delete") {
      const count = new FormData(form).getAll("selected_card").length;
      if (!count) return;
      detail = "删除所选的 " + count + " 张卡密？";
    }
    giftDeleteDialog.querySelector("#gift-delete-title").textContent = form.dataset.giftDelete;
    giftDeleteDialog.querySelector("#gift-delete-target").textContent = detail;
    giftDeleteDialog.querySelector("[data-gift-confirm-delete]").onclick = () => {
      if (!giftDeleteDialog.open) return;
      giftDeleteDialog.close();
      if (!form.isConnected || submitter?.disabled) return;
      approvedGiftDelete = form;
      try {
        form.requestSubmit(submitter);
      } finally {
        approvedGiftDelete = null;
      }
    };
    giftDeleteDialog.showModal();
  }

  document.addEventListener("submit", (event) => {
    const form = event.target;
    if (!(form instanceof HTMLFormElement)) return;
    if (form.hasAttribute("data-gift-delete") && approvedGiftDelete !== form) {
      event.preventDefault();
      event.stopImmediatePropagation();
      askGiftDelete(form, event.submitter || form.querySelector("button[type=submit]"));
      return;
    }
    if (form.matches("[data-sync-refresh-form], [data-bunker-form], [data-gift-card-delete]")) return;
    const submitter = event.submitter || form.querySelector("button[type=submit]");
    const confirmation = submitter?.dataset.confirm || form.dataset.confirm;
    if (confirmation && !window.confirm(confirmation)) {
      event.preventDefault();
      return;
    }
    // A second Enter/click can arrive before the first navigation unloads the
    // page.  Returning alone would still let that second native submit pass
    // through, so explicitly cancel it to keep retry-safe saves single-shot.
    if (form.dataset.busy === "1") {
      event.preventDefault();
      return;
    }
    form.dataset.busy = "1";
    form.setAttribute("aria-busy", "true");
    // Disabled submit buttons are excluded from native form serialization.
    // Preserve a clicked button's name/value (for example lottery
    // operation=update/delete) in a hidden control before showing the busy
    // state, otherwise the server receives an empty operation.
    if (submitter?.name && submitter.value) {
      const hasHiddenValue = Array.from(form.elements).some((element) => (
        element !== submitter && element.type === "hidden" && element.name === submitter.name
      ));
      if (!hasHiddenValue) {
        const proxy = document.createElement("input");
        proxy.type = "hidden";
        proxy.name = submitter.name;
        proxy.value = submitter.value;
        proxy.dataset.submitProxy = "1";
        form.appendChild(proxy);
      }
    }
    showBusy(submitter, submitter?.dataset.busyLabel || "提交中…");
  }, { capture: true });

  document.querySelectorAll("[data-generate-sync-token]").forEach((button) => {
    button.addEventListener("click", () => {
      const input = button.closest("label")?.querySelector("[data-sync-token-input]");
      if (!(input instanceof HTMLInputElement)) return;
      if (!window.crypto?.getRandomValues) {
        button.textContent = "请手动填写";
        return;
      }
      const bytes = new Uint8Array(36);
      window.crypto.getRandomValues(bytes);
      input.value = Array.from(bytes, (value) => value.toString(16).padStart(2, "0")).join("");
      input.type = "text";
      input.focus();
      button.textContent = "已生成";
      window.setTimeout(() => { button.textContent = "生成随机令牌"; }, 1800);
    });
  });

  // Dashboard anchors share the /user route, so server-side path matching
  // would otherwise keep highlighting “我的群组” after clicking “同步状态”.
  // Keep anchor state local to this page and leave group-page navigation
  // independent.
  const dashboardAnchorLinks = Array.from(
    document.querySelectorAll("[data-dashboard-nav]")
  ).filter((link) => link instanceof HTMLAnchorElement);
  if (dashboardAnchorLinks.length) {
    const syncDashboardNavigation = () => {
      const hash = window.location.hash.replace(/^#/, "");
      const selected = hash
        ? dashboardAnchorLinks.find(
          (link) => link.dataset.dashboardAnchor === hash
        )
        : dashboardAnchorLinks.find(
          (link) => link.dataset.dashboardNav === "groups"
        );
      dashboardAnchorLinks.forEach((link) => {
        const active = link === selected;
        link.classList.toggle("active", active);
        if (active) link.setAttribute("aria-current", "page");
        else link.removeAttribute("aria-current");
      });
    };
    window.addEventListener("hashchange", syncDashboardNavigation);
    dashboardAnchorLinks.forEach((link) => {
      link.addEventListener("click", () => {
        window.setTimeout(syncDashboardNavigation, 0);
      });
    });
    syncDashboardNavigation();
  }

  // A group page has one independent panel for every management function.
  // Navigation only changes the visible panel and never sends a request.  A
  // draft stays in its form when the user changes panels; the native POST form remains
  // the only persistence boundary, so Windows receives a new revision only
  // after the matching Save button is submitted.
  const groupWorkspace = document.querySelector("[data-group-workspace]");
  if (groupWorkspace instanceof HTMLElement) {
    const panels = Array.from(
      groupWorkspace.querySelectorAll("[data-group-section-panel]")
    ).filter((panel) => panel instanceof HTMLElement);
    const switches = Array.from(
      document.querySelectorAll("[data-group-section-switch]")
    ).filter((link) => link instanceof HTMLAnchorElement);
    const draftForms = Array.from(document.querySelectorAll(
      "form[data-group-draft-form], form[data-feature-form], form[data-timed-task-form], " +
      "form[data-reply-form], form[data-sub-admin-form], form[data-player-reply-form]"
    )).filter((form, index, all) => (
      form instanceof HTMLFormElement && all.indexOf(form) === index
    ));

    const panelForKey = (key) => panels.find(
      (panel) => panel.dataset.groupSectionPanel === key
    ) || null;

    const firstFeaturePanel = () => panels.find(
      (panel) => panel.id.startsWith("feature-")
    ) || null;

    // Management endpoints used these anchors before the corresponding
    // feature switches were merged into their dedicated panels.  Preserve
    // old post-save redirects and bookmarked links while using one panel per
    // group-management function.
    const legacySectionAliases = {
      "timed-messages": "feature-timed_message",
      "auto-replies": "feature-reply",
      "sub-admins": "feature-sub_admin",
      "player-replies": "feature-player_reply",
    };
    const normalizedKey = (requestedKey) => {
      const key = legacySectionAliases[requestedKey] || requestedKey;
      if (key === "feature-settings") {
        return firstFeaturePanel()?.dataset.groupSectionPanel || "group-overview";
      }
      return panelForKey(key) ? key : "group-overview";
    };

    const revealDetails = (element) => {
      for (let branch = element?.closest("details"); branch; branch = branch.parentElement?.closest("details")) {
        branch.open = true;
      }
    };

    const showSection = (requestedKey) => {
      const key = normalizedKey(requestedKey);
      const next = panelForKey(key) || panels[0] || null;
      if (!(next instanceof HTMLElement)) return null;
      panels.forEach((panel) => {
        const selected = panel === next;
        panel.hidden = !selected;
        panel.setAttribute("aria-hidden", selected ? "false" : "true");
      });
      // Keep only the active category expanded, including after a save or a deep link.
      const navigation = document.querySelector(".group-nav-compact");
      navigation?.querySelectorAll(".group-nav-category").forEach((category) => {
        const selected = [...category.querySelectorAll("a")].some(
          (link) => link.dataset.groupSectionSwitch === key
        );
        category.open = selected;
        category.querySelectorAll(".group-nav-subcategory").forEach((subcategory) => {
          subcategory.open = selected && [...subcategory.querySelectorAll("a")].some(
            (link) => link.dataset.groupSectionSwitch === key
          );
        });
      });
      switches.forEach((link) => {
        const selected = link.dataset.groupSectionSwitch === key;
        link.classList.toggle("active", selected);
        if (selected) {
          link.setAttribute("aria-current", "page");
          link.setAttribute("aria-controls", next.id);
        } else {
          link.removeAttribute("aria-current");
        }
      });
      next.dispatchEvent(new Event("portal:section-show"));
      return next;
    };

    draftForms.forEach((form) => {
      const markDirty = () => { form.dataset.dirty = "1"; };
      form.addEventListener("input", markDirty);
      form.addEventListener("change", markDirty);
      form.addEventListener("reset", () => { form.dataset.dirty = "0"; });
    });

    const hashKey = () => {
      const raw = window.location.hash.replace(/^#/, "");
      if (!raw) return "group-overview";
      try {
        return decodeURIComponent(raw);
      } catch (_) {
        return raw;
      }
    };

    const selectFromHash = () => {
      const requestedKey = hashKey();
      const directAnchor = document.getElementById(requestedKey);
      const ownerPanel = directAnchor?.closest("[data-group-section-panel]");
      const next = showSection(ownerPanel?.dataset.groupSectionPanel || requestedKey);
      if (
        directAnchor instanceof HTMLElement
        && ownerPanel instanceof HTMLElement
        && directAnchor !== ownerPanel
      ) {
        revealDetails(directAnchor);
        window.setTimeout(() => directAnchor.scrollIntoView({ block: "start" }), 0);
        return;
      }
      if (next && hashKey() !== next.dataset.groupSectionPanel) {
        history.replaceState(null, "", `#${encodeURIComponent(next.dataset.groupSectionPanel)}`);
      }
    };

    switches.forEach((link) => {
      link.addEventListener("click", (event) => {
        event.preventDefault();
        const key = link.dataset.groupSectionSwitch || "group-overview";
        const next = showSection(key);
        if (!next) return;
        history.replaceState(null, "", `#${encodeURIComponent(key)}`);
        next.scrollIntoView({ block: "start" });
      });
    });

    const featureSearch = groupWorkspace.querySelector("[data-feature-search]");
    const directory = groupWorkspace.querySelector("[data-feature-directory]");
    if (featureSearch && directory) {
      const empty = groupWorkspace.querySelector("[data-feature-empty]");
      const commandLink = directory.querySelector('[href="#group-commands"]');
      if (commandLink) {
        commandLink.dataset.keywords = [...groupWorkspace.querySelectorAll("#group-commands code")]
          .map((command) => command.textContent).join(" ");
      }
      const filterDirectory = () => {
        const query = featureSearch.value.trim().toLowerCase();
        for (const domain of directory.querySelectorAll(".directory-domain")) {
          const domainTitle = domain.querySelector(":scope > h3")?.textContent || "";
          for (const section of domain.querySelectorAll(".directory-section")) {
            const sectionTitle = section.querySelector("h4")?.textContent || "";
            const links = [...section.querySelectorAll("a")];
            for (const link of links) {
              const label = link.querySelector("span")?.textContent || "";
              const keywords = [domainTitle, sectionTitle, label, link.title, link.dataset.keywords]
                .join(" ").toLowerCase();
              link.hidden = !keywords.includes(query);
            }
            section.hidden = links.every((link) => link.hidden);
          }
          domain.hidden = [...domain.querySelectorAll(".directory-section")]
            .every((section) => section.hidden);
        }
        empty.hidden = !!directory.querySelector("a:not([hidden])");
      };
      featureSearch.addEventListener("input", filterDirectory);
      filterDirectory();
    }

    const audit = groupWorkspace.querySelector("#feature-audit");
    const approval = audit?.querySelector("select[name='approval_mode']");
    if (approval) {
      const syncApproval = () => {
        audit.querySelector("[data-steamid-help]").hidden = approval.value !== "steamid";
        audit.querySelector("[data-math-setting]").hidden = approval.value !== "math";
      };
      approval.addEventListener("change", syncApproval);
      syncApproval();
    }

    groupWorkspace.querySelectorAll("[data-command-filters]").forEach((commandFilters) => {
      const commandPanel = commandFilters.closest(".group-command-summary");
      const search = commandFilters.querySelector("[data-command-search]");
      const enabledOnly = commandFilters.querySelector("[data-command-enabled]");
      const cards = commandPanel.querySelectorAll(".command-group-card");
      const updateCommands = () => {
        const query = search.value.trim().toLowerCase();
        let count = 0;
        cards.forEach((card) => {
          const title = card.querySelector("h3").textContent.toLowerCase();
          let visible = 0;
          card.querySelectorAll(".command-list-item").forEach((row) => {
            row.hidden = (enabledOnly.checked && row.classList.contains("is-disabled"))
              || !(title.includes(query) || row.textContent.toLowerCase().includes(query));
            if (!row.hidden) visible++;
          });
          card.hidden = visible === 0;
          count += visible;
        });
        commandFilters.querySelector("[data-command-count]").textContent = count + " 条指令";
        commandPanel.querySelector("[data-command-empty]").hidden = count !== 0;
      };
      commandFilters.hidden = false;
      commandFilters.addEventListener("input", updateCommands);
      updateCommands();
    });

    window.addEventListener("hashchange", selectFromHash);
    // The mobile CSS hides non-overview panels until the controller has
    // selected one, avoiding a flash of the full configuration page while
    // deferred JavaScript is loading.
    groupWorkspace.dataset.panelReady = "1";
    selectFromHash();
    // A form save reloads the page with the old scroll position and a new status message.
    if (document.querySelector(".page > .flash") && panelForKey(hashKey())) {
      window.addEventListener("pageshow", () => {
        requestAnimationFrame(() => window.scrollTo({ top: 0, behavior: "instant" }));
      }, { once: true });
    }
  }

  // The lottery feature keeps award rows in a small, dedicated form rather
  // than expanding the generic feature schema.  This preserves compatibility
  // with older clients while making name/probability/stock/enabled editable in
  // one table.  The action form is populated only when a row button is
  // clicked, so unsaved edits never leak into a generic feature save.
  document.querySelectorAll("[data-lottery-awards]").forEach((editor) => {
    if (!(editor instanceof HTMLElement)) return;
    const actionForm = editor.querySelector("form[data-lottery-award-action-form]");
    if (!(actionForm instanceof HTMLFormElement)) return;
    const setValue = (key, value) => {
      const field = actionForm.querySelector(`[name="${key}"]`);
      if (field) field.value = value == null ? "" : String(value);
    };
    const submitAction = (operation, row) => {
      setValue("operation", operation);
      setValue("award_id", row?.dataset.awardId || "");
      if (row) {
        setValue("name", row.querySelector('[name="name"]')?.value || "");
        setValue("probability", row.querySelector('[name="probability"]')?.value || "0");
        setValue("stock", row.querySelector('[name="stock"]')?.value || "0");
        setValue("enabled", row.querySelector('[name="enabled"]')?.checked ? "true" : "false");
      }
      actionForm.requestSubmit();
    };
    editor.querySelectorAll("[data-lottery-award-row]").forEach((row) => {
      if (!(row instanceof HTMLElement)) return;
      row.querySelector("[data-lottery-award-update]")?.addEventListener("click", () => submitAction("update", row));
      row.querySelector("[data-lottery-award-delete]")?.addEventListener("click", () => {
        if (window.confirm("确定删除这个奖项吗？")) submitAction("delete", row);
      });
    });
    editor.querySelector("[data-lottery-award-add]")?.addEventListener("click", () => {
      const name = editor.querySelector("[data-lottery-add-name]")?.value?.trim() || "";
      if (!name) { window.alert("请填写奖项名称"); return; }
      setValue("operation", "add");
      setValue("award_id", "");
      setValue("name", name);
      setValue("probability", editor.querySelector("[data-lottery-add-probability]")?.value || "0");
      setValue("stock", editor.querySelector("[data-lottery-add-stock]")?.value || "0");
      setValue("enabled", editor.querySelector("[data-lottery-add-enabled]")?.checked ? "true" : "false");
      actionForm.requestSubmit();
    });
  });

  // Large groups can have several independent sign-in schemes and lottery
  // campaigns.  Keep the add form separate and reveal only the selected
  // record so an edit cannot be mistaken for another campaign.
  document.querySelectorAll("select[data-collection-picker]").forEach((picker) => {
    if (!(picker instanceof HTMLSelectElement)) return;
    const scope = picker.dataset.collectionPicker || "";
    const scopeNode = Array.from(document.querySelectorAll("[data-collection-scope]"))
      .find((node) => node.dataset.collectionScope === scope);
    const items = scopeNode
      ? Array.from(scopeNode.querySelectorAll("[data-collection-item]")).filter((item) => item instanceof HTMLElement)
      : [];
    const create = Array.from(document.querySelectorAll("[data-collection-create]"))
      .find((node) => node.dataset.collectionCreate === scope);
    const apply = () => {
      const selected = picker.value || "__new__";
      if (create instanceof HTMLElement) create.hidden = selected !== "__new__";
      items.forEach((item) => {
        item.hidden = selected === "__new__" || item.dataset.collectionId !== selected;
      });
    };
    picker.addEventListener("change", apply);
    apply();
  });

  function openSettingsDialog(dialog) {
    dialog.showModal();
    if (dialog.matches(".gift-dialog")) {
      dialog.dispatchEvent(new Event("portal:gift-dialog-loaded", { bubbles: true }));
    }
  }

  document.querySelectorAll("[data-signin-open]").forEach((button) => {
    button.addEventListener("click", () => {
      const dialog = document.getElementById(button.dataset.signinOpen);
      if (dialog instanceof HTMLDialogElement) openSettingsDialog(dialog);
    });
  });
  document.querySelectorAll("dialog.signin-dialog").forEach((dialog) => {
    dialog.querySelector("[data-signin-close]").addEventListener("click", () => dialog.close());
    dialog.addEventListener("close", () => dialog.querySelector("form")?.reset());
  });

  const giftStock = document.querySelector(".gift-stock");
  function onGiftClick(selector, handler) {
    giftStock?.addEventListener("click", (event) => {
      const button = event.target.closest(selector);
      if (button) handler(button);
    });
  }

  const giftRestock = document.getElementById("gift-restock-dialog");
  onGiftClick("[data-gift-restock]", (button) => {
    const product = button.closest("[data-gift-product]").dataset;
    const fields = giftRestock.querySelector("form").elements;
    fields.product_name.value = product.giftProduct;
    giftRestock.querySelector("[data-gift-paused]").hidden = product.listed === "1";
    openSettingsDialog(giftRestock);
    fields.card_input.focus();
  });

  function updateGiftPreview(form) {
    const preview = form.querySelector("[data-gift-preview]");
    const instructions = form.elements.product_instructions.value.trim();
    preview.hidden = !instructions;
    preview.querySelector("span").textContent = instructions.replace(/\{卡密\}|(^|\s)卡密(?=\s|$)/gu, (_, space = "") => space + "111");
  }
  document.querySelectorAll("[data-gift-preview]").forEach((preview) => {
    const form = preview.closest("form");
    form.elements.product_instructions.addEventListener("input", () => updateGiftPreview(form));
    form.addEventListener("reset", () => { preview.hidden = true; });
  });

  const giftSettings = document.getElementById("gift-product-dialog");
  onGiftClick("[data-gift-settings]", (button) => {
    const product = button.closest("[data-gift-product]").dataset;
    const form = giftSettings.querySelector("form");
    const fields = form.elements;
    fields.product_name.value = product.giftProduct;
    for (const key of ["price", "description", "instructions"]) {
      fields["product_" + key].value = button.dataset[key];
    }
    const listed = product.listed === "1";
    const listing = giftSettings.querySelector("[data-gift-product-listing]");
    listing.elements.product_name.value = product.giftProduct;
    listing.elements.listing.value = listed ? "off" : "on";
    listing.querySelector("[data-gift-product-state]").textContent = listed ? "商品已上架" : "商品已下架";
    listing.querySelector("[data-gift-product-action]").textContent = listed ? "下架整个商品" : "重新上架商品";
    updateGiftPreview(form);
    openSettingsDialog(giftSettings);
    fields.product_price.focus();
  });

  document.querySelectorAll("[data-gift-insert]").forEach((button) => {
    button.addEventListener("click", () => {
      const input = button.form.elements.namedItem(button.dataset.giftInsert || "product_instructions");
      const token = "{卡密}";
      if (input.value.length - (input.selectionEnd - input.selectionStart) + token.length > input.maxLength) return;
      input.setRangeText(token, input.selectionStart, input.selectionEnd, "end");
      input.focus();
      input.dispatchEvent(new Event("input", { bubbles: true }));
    });
  });
  if (giftStock) {
    const feedback = giftStock.querySelector("[data-gift-feedback]");
    const boxes = () => [...giftStock.querySelectorAll('input[name="selected_card"]')];
    let deleting = false;
    let navigation = null;
    let prepared = null;
    let intentTimer = 0;
    let intentLink = null;
    const recentPages = new Map();
    let expiryTimer = 0;
    let queuedNavigation = null;
    let displayedUrl = new URL(window.location.href);
    let feedbackTimer;
    function showDeleteFeedback(message, error = false) {
      window.clearTimeout(feedbackTimer);
      feedback.classList.toggle("error", error);
      feedback.textContent = message;
      if (!error) feedbackTimer = window.setTimeout(() => { feedback.textContent = ""; }, 4500);
    }

    function updateSelection() {
      const all = giftStock.querySelector("[data-gift-select-all]");
      if (!all) return;
      const visible = boxes().filter((box) => !box.closest("tr").hidden);
      const count = visible.filter((box) => box.checked).length;
      all.checked = count > 0 && count === visible.length;
      all.indeterminate = count > 0 && count < visible.length;
      all.disabled = deleting || !visible.length;
      giftStock.querySelector("[data-gift-selected-count]").textContent = "已选 " + count + " 张";
      giftStock.querySelector("#gift-bulk-delete button").disabled = deleting || !count;
    }

    function filterRows() {
      const search = giftStock.querySelector("[data-gift-search]");
      if (!search) return;
      const term = search.value.trim().toLowerCase();
      const rows = [...giftStock.querySelectorAll(".gift-table tbody tr")];
      for (const row of rows) {
        row.hidden = !row.textContent.toLowerCase().includes(term);
        const box = row.querySelector('[name="selected_card"]');
        if (row.hidden && box) box.checked = false;
      }
      giftStock.querySelector("[data-gift-no-results]").hidden = rows.some((row) => !row.hidden);
      updateSelection();
    }

    giftStock.addEventListener("input", (event) => {
      if (event.target.matches("[data-gift-search]")) filterRows();
    });
    giftStock.addEventListener("change", (event) => {
      if (event.target.matches("[data-gift-select-all]")) {
        for (const box of boxes()) box.checked = !box.closest("tr").hidden && event.target.checked;
      }
      if (event.target.matches('[data-gift-select-all], [name="selected_card"]')) updateSelection();
    });

    function replaceInventory(html, preserveView = true) {
      const template = document.createElement("template");
      template.innerHTML = html;
      const next = template.content.querySelector("[data-gift-inventory]");
      const current = giftStock.querySelector("[data-gift-inventory]");
      const page = next?.querySelector("[data-gift-page]");
      if (!page) throw new Error("库存显示未更新，请重新查看库存。");
      const reuse = !!next.dataset.catalogRevision && !next.querySelector(".gift-catalog");
      if (reuse && next.dataset.catalogRevision !== current.dataset.catalogRevision) {
        throw new Error("商品列表已变化，请重新选择商品。");
      }
      const checked = preserveView ? boxes().filter((box) => box.checked).map((box) => box.value) : [];
      const term = preserveView && current.querySelector("[data-gift-search]")?.value;
      const left = preserveView && current.querySelector(".gift-table-wrap")?.scrollLeft;
      const top = preserveView && window.scrollY;
      const panel = reuse ? current : next;
      if (reuse) {
        current.querySelector("[data-gift-page]").replaceWith(page);
        if (current.dataset.product !== next.dataset.product) {
          const old = current.querySelector(".gift-catalog .selected");
          old?.classList.remove("selected");
          old?.querySelector("a").removeAttribute("aria-current");
          const active = current.querySelector('[data-gift-product="' + CSS.escape(next.dataset.product) + '"]');
          active?.classList.add("selected");
          active?.querySelector("a").setAttribute("aria-current", "true");
        }
        Object.assign(current.dataset, next.dataset);
      } else {
        current.replaceWith(next);
      }
      if (preserveView) {
        const search = page.querySelector("[data-gift-search]");
        if (search && term) search.value = term;
        if (checked.length) {
          const selected = new Set(checked);
          for (const box of boxes()) box.checked = selected.has(box.value);
        }
        if (term) filterRows();
        else if (checked.length) updateSelection();
        if (left) {
          const table = page.querySelector(".gift-table-wrap");
          if (table) table.scrollLeft = left;
        }
        window.scrollTo({ top, behavior: "instant" });
      }
      const edit = document.querySelector("#gift-card-dialog form");
      if (edit) {
        edit.elements.return_page.value = next.dataset.page;
        edit.elements.return_product.value = next.dataset.product;
        edit.elements.return_shelf.value = next.dataset.shelf;
      }
      return panel;
    }

    function inventoryUrl(url, panel) {
      const next = new URL(url);
      if (next.searchParams.has("gift_page")) next.searchParams.set("gift_page", panel.dataset.page);
      if (!panel.dataset.product) next.searchParams.delete("gift_product");
      return next;
    }

    function clearRecentPages() {
      clearTimeout(expiryTimer);
      recentPages.clear();
    }

    // Only reuse a previous page after the server confirms its ETag for this session.
    // Keep at most three small fragments in this tab, and drop them on writes or when hidden.
    function rememberPage(url, html, panel) {
      if (document.hidden || !panel.dataset.pageRevision || html.length > 192_000) return;
      recentPages.delete(url.search);
      recentPages.set(url.search, { html, revision: panel.dataset.pageRevision, catalog: panel.dataset.catalogRevision });
      if (recentPages.size > 3) recentPages.delete(recentPages.keys().next().value);
      clearTimeout(expiryTimer);
      expiryTimer = setTimeout(clearRecentPages, 30_000);
    }

    function requestInventory(url) {
      const controller = new AbortController();
      const { catalogRevision, pageRevision } = giftStock.querySelector("[data-gift-inventory]").dataset;
      const previous = recentPages.get(url.search);
      const cached = previous?.catalog === catalogRevision ? previous : null;
      const current = url.search === displayedUrl.search;
      const validator = current ? pageRevision : cached?.revision;
      const headers = { "X-Gift-Inventory": "1", "X-Gift-Catalog": catalogRevision };
      if (validator) headers["If-None-Match"] = 'W/"' + validator + '"';
      const response = fetch(url, { credentials: "same-origin", cache: "no-store", signal: controller.signal, headers })
        .then(async (result) => {
          if (result.redirected || (!result.ok && result.status !== 304)) {
            throw new Error("库存读取失败，请检查登录状态和分群权限后重试。");
          }
          if (result.status !== 304) return result.text();
          if (current) return null;
          if (cached) return cached.html;
          throw new Error("未收到库存内容，请重新选择商品。");
        });
      return { url: url.href, catalogRevision, controller, response };
    }

    function cancelPreparation() {
      clearTimeout(intentTimer);
      intentLink = null;
      if (!prepared) return;
      clearTimeout(prepared.timer);
      prepared.controller.abort();
      prepared = null;
    }

    function prepareProduct(link, delay) {
      if (prepared?.url === link.href) return;
      cancelPreparation();
      intentLink = link;
      const start = () => {
        if (deleting || navigation || document.hidden || !link.isConnected ||
            giftStock.closest("[data-group-section-panel]")?.hidden) return;
        const request = requestInventory(new URL(link.href));
        prepared = request;
        request.timer = setTimeout(cancelPreparation, 5000);
        request.response.then(() => {
          if (prepared !== request) return;
          clearTimeout(request.timer);
          request.timer = setTimeout(cancelPreparation, 700);
        }, () => {
          if (prepared === request) cancelPreparation();
        });
      };
      if (delay) intentTimer = setTimeout(start, delay);
      else start();
    }

    function inventoryIntent(event) {
      const link = event.target.closest(".gift-product-link");
      if (!link || event.ctrlKey || event.metaKey || event.shiftKey || event.altKey ||
          (event.relatedTarget instanceof Node && link.contains(event.relatedTarget))) return;
      if (event.type === "pointerover" && event.pointerType !== "mouse") return;
      if (event.type === "pointerdown" && (!event.isPrimary || event.button !== 0)) return;
      if (event.type !== "pointerdown" && (link.getAttribute("aria-current") || navigator.connection?.saveData)) return;
      prepareProduct(link, event.type === "pointerdown" ? 0 : 80);
    }
    for (const type of ["pointerover", "focusin", "pointerdown"]) giftStock.addEventListener(type, inventoryIntent);
    function leaveProduct(event) {
      // A tap emits pointerout before click. A scroll is cancelled separately by pointercancel.
      if (event.type === "pointerout" && event.pointerType !== "mouse") return;
      const link = event.target.closest(".gift-product-link");
      if (link && link === intentLink && !(event.relatedTarget instanceof Node && link.contains(event.relatedTarget))) {
        cancelPreparation();
      }
    }
    giftStock.addEventListener("pointerout", leaveProduct);
    giftStock.addEventListener("focusout", leaveProduct);
    giftStock.addEventListener("pointercancel", cancelPreparation);
    giftStock.addEventListener("dragstart", cancelPreparation);
    function leaveInventory() {
      cancelPreparation();
      navigation?.controller.abort();
      clearRecentPages();
    }
    window.addEventListener("pagehide", leaveInventory);
    document.addEventListener("visibilitychange", () => {
      if (document.hidden) {
        cancelPreparation();
        clearRecentPages();
      }
    });

    async function navigateInventory(url, push, link = null) {
      if (navigation?.url === url.href && !navigation.controller.signal.aborted && push) return;
      navigation?.link?.classList.remove("gift-loading");
      navigation?.controller.abort();
      if (deleting) {
        queuedNavigation = { url, push };
        return;
      }
      clearTimeout(intentTimer);
      if (prepared?.url !== url.href) cancelPreparation();
      const request = prepared || requestInventory(url);
      clearTimeout(request.timer);
      prepared = null;
      intentLink = null;
      const { controller } = request;
      navigation = request;
      request.link = link;
      link?.classList.add("gift-loading");
      giftStock.setAttribute("aria-busy", "true");
      try {
        const html = await request.response;
        if (controller.signal.aborted || giftStock.closest("[data-group-section-panel]")?.hidden) return;
        let panel = giftStock.querySelector("[data-gift-inventory]");
        const focusHref = giftStock.contains(document.activeElement) && document.activeElement.href;
        if (html !== null) {
          panel = replaceInventory(html, false);
          if (panel.dataset.catalogRevision !== request.catalogRevision) clearRecentPages();
          else if (inventoryUrl(url, panel).href === url.href) rememberPage(url, html, panel);
        }
        displayedUrl = inventoryUrl(url, panel);
        if (push && displayedUrl.href !== window.location.href) {
          window.history.pushState(window.history.state, "", displayedUrl);
        } else if (displayedUrl.href !== window.location.href) {
          window.history.replaceState(window.history.state, "", displayedUrl);
        }
        if (focusHref && document.activeElement === document.body) [...panel.querySelectorAll("a[href]")].find((a) => a.href === focusHref)?.focus({ preventScroll: true });
        showDeleteFeedback("");
      } catch (error) {
        if (!controller.signal.aborted) {
          clearRecentPages();
          if (!push) window.history.replaceState(window.history.state, "", displayedUrl);
          showDeleteFeedback(error.message || "库存读取失败，请重试。", true);
        }
      } finally {
        if (navigation === request) {
          link?.classList.remove("gift-loading");
          navigation = null;
          giftStock.removeAttribute("aria-busy");
        }
      }
    }

    giftStock.addEventListener("click", (event) => {
      const link = event.target.closest("[data-gift-inventory] a[href]");
      if (!link || event.defaultPrevented || event.button !== 0 || event.ctrlKey || event.metaKey ||
          event.shiftKey || event.altKey || link.target || link.origin !== location.origin ||
          link.pathname !== location.pathname || link.hash !== "#feature-gift_stock") return;
      event.preventDefault();
      navigateInventory(new URL(link.href), true, link);
    });
    window.addEventListener("popstate", () => {
      const url = new URL(window.location.href);
      if (url.hash === "#feature-gift_stock") {
        if (navigation || deleting || url.search !== displayedUrl.search) navigateInventory(url, false);
      } else {
        leaveInventory();
        queuedNavigation = null;
      }
    });

    giftStock.addEventListener("submit", async (event) => {
      const form = event.target;
      if (!form.matches("[data-gift-card-delete]")) return;
      event.preventDefault();
      if (deleting) return;
      leaveInventory();
      const data = new FormData(form);
      const bulk = form.id === "gift-bulk-delete";
      const visibleBefore = boxes().filter((box) => !box.closest("tr").hidden);
      const index = visibleBefore.findIndex((box) => box.closest("tr") === form.closest("tr"));
      deleting = true;
      for (const button of giftStock.querySelectorAll("[data-gift-card-delete] button")) button.disabled = true;
      updateSelection();
      const controller = new AbortController();
      const timer = window.setTimeout(() => controller.abort(), 30000);
      showDeleteFeedback("正在删除…");
      try {
        const endpoint = new URL(form.action);
        endpoint.search = window.location.search;
        const response = await fetch(endpoint, { method: "POST", body: data, credentials: "same-origin", signal: controller.signal,
          headers: { Accept: "application/json", "X-Gift-Inventory": "1" } });
        if (response.redirected) throw new Error("登录或访问权限已变化，请重新登录后查看库存。");
        const result = await response.json();
        if (!response.ok || result.status !== "ok") throw new Error(result.detail || "删除失败，请重试。");
        const panel = replaceInventory(result.inventory);
        if (!queuedNavigation) {
          displayedUrl = inventoryUrl(window.location.href, panel);
          if (displayedUrl.href !== window.location.href) window.history.replaceState(window.history.state, "", displayedUrl);
        }
        showDeleteFeedback(result.detail);
        if (document.activeElement === document.body) {
          const visible = boxes().filter((box) => !box.closest("tr").hidden);
          const focus = bulk ? giftStock.querySelector("[data-gift-select-all]") :
            visible[Math.min(Math.max(index, 0), visible.length - 1)];
          (focus || giftStock.querySelector("[data-gift-search], .gift-tabs [aria-current]"))?.focus({ preventScroll: true });
        }
      } catch (error) {
        const uncertain = error.name === "AbortError" || error instanceof TypeError || error instanceof SyntaxError;
        showDeleteFeedback(uncertain ? "未收到删除结果，请核对库存后重试。" : error.message, true);
      } finally {
        window.clearTimeout(timer);
        deleting = false;
        if (queuedNavigation) {
          const { url, push } = queuedNavigation;
          queuedNavigation = null;
          navigateInventory(url, push);
        }
        for (const button of giftStock.querySelectorAll("[data-gift-card-delete] button")) button.disabled = false;
        updateSelection();
      }
    });
  }

  const giftCard = document.getElementById("gift-card-dialog");
  if (giftCard) {
    const fields = giftCard.querySelector("form").elements;
    onGiftClick("[data-gift-edit]", (button) => {
      const row = button.dataset;
      fields.product_name.value = row.product;
      fields.card_id.value = row.unit;
      fields.card_version.value = row.version;
      fields.card_note.value = row.note;
      fields.card_code.value = row.code;
      fields.card_code.readOnly = row.status !== "available";
      giftCard.querySelector("[data-gift-lock]").hidden = !fields.card_code.readOnly;
      openSettingsDialog(giftCard);
      (fields.card_code.readOnly ? fields.card_note : fields.card_code).focus();
    });
  }

  // Keep drafts and the search field in place while the execution client
  // acknowledges a reset. A second claim can have the same date and time.
  const signinPanels = Array.from(document.querySelectorAll("[data-signin-results]"),
    (results) => results.closest("[data-group-section-panel]"));
  const signinLoading = new Set();
  const updateStandings = (current, updated) => {
    const table = current.querySelector(".table-wrap");
    const nextTable = updated.querySelector(".table-wrap");
    if (table && nextTable && current.querySelector(".collection-search-input")) {
      current.querySelector(".signin-totals").replaceWith(updated.querySelector(".signin-totals"));
      const body = table.querySelector("tbody");
      const nextBody = nextTable.querySelector("tbody");
      if (body.textContent !== nextBody.textContent) {
        body.replaceWith(nextBody);
        table.dispatchEvent(new Event("joker:table-rows-updated"));
      }
    } else if (current.innerHTML !== updated.innerHTML) {
      current.replaceWith(updated);
      if (nextTable) initTableSearch(nextTable);
    }
  };
  const refreshSignin = async (panel, manual = false) => {
    const button = panel.querySelector("[data-signin-refresh]");
    const status = panel.querySelector("[data-signin-status]");
    const current = panel.querySelector("[data-signin-results]");
    if (panel.hidden || document.hidden || signinLoading.has(panel) || panel.querySelector("[data-busy]")) return;
    signinLoading.add(panel);
    if (button) button.disabled = true;
    if (manual) status.textContent = "正在刷新…";
    const controller = new AbortController();
    const timeout = window.setTimeout(() => controller.abort(), 12000);
    try {
      const response = await fetch(location.pathname + location.search, {
        credentials: "same-origin",
        cache: "no-store",
        headers: { "X-Signin-Panel": panel.id },
        signal: controller.signal,
      });
      if (!response.ok || response.redirected) throw new Error("Sign-in records unavailable");
      const page = new DOMParser().parseFromString(await response.text(), "text/html");
      const updated = page.querySelector(`[data-signin-results="${panel.id}"]`);
      if (!updated) throw new Error("Missing sign-in records");
      if (panel.querySelector("[data-busy]")) return;
      if (panel.id === "stats-data") {
        updateStandings(current, updated);
        return;
      }
      if (!status) {
        if (current.innerHTML !== updated.innerHTML) current.replaceWith(updated);
        return;
      }
      const rows = new Map(Array.from(current.querySelectorAll("[data-signin-record]"),
        (row) => [row.dataset.signinRecord, row]));
      for (const row of updated.querySelectorAll("[data-signin-record]")) {
        const previous = rows.get(row.dataset.signinRecord);
        if (previous?.querySelector("details[open]")) row.querySelector("details")?.setAttribute("open", "");
        const keepReward = row.querySelector("[name=keep_reward]");
        if (keepReward) keepReward.checked = !!previous?.querySelector("[name=keep_reward]:checked");
      }
      const pending = updated.querySelector("[data-signin-pending]");
      const wasPending = current.querySelector("[data-signin-pending]");
      const changed = current.innerHTML !== updated.innerHTML;
      if (changed) current.replaceWith(updated);
      if (pending) status.textContent = "正在等待执行端确认";
      else if (updated.querySelector("[data-signin-error]")) status.textContent = "重置失败，请查看对应记录";
      else if (wasPending && updated.querySelector(".signin-record-info")) status.textContent = "重置状态已更新";
      else if (manual || changed || status.textContent) status.textContent = "已刷新";
    } catch {
      if (status) status.textContent = "刷新失败，请重试";
    } finally {
      window.clearTimeout(timeout);
      signinLoading.delete(panel);
      if (button) button.disabled = false;
    }
  };
  signinPanels.forEach((panel) => {
    panel.querySelector("[data-signin-refresh]")?.addEventListener("click", () => refreshSignin(panel, true));
    panel.addEventListener("portal:section-show", () => refreshSignin(panel));
  });
  if (signinPanels.length) {
    window.addEventListener("pageshow", (event) => {
      if (event.persisted) signinPanels.forEach((panel) => refreshSignin(panel));
    });
    window.setInterval(() => {
      for (const panel of signinPanels) {
        if (!panel.hidden && panel.querySelector("[data-signin-pending]")) refreshSignin(panel);
      }
    }, 3000);
  }

  // A refresh request is durable on Linux and fulfilled by the next outbound
  // Windows heartbeat.  Poll only the small read-only status endpoint while
  // that handshake is pending, so an open group page notices completion
  // without reloading (and therefore without discarding an unsaved draft).
  const syncStatusPanel = document.querySelector("[data-sync-status-url]");
  if (syncStatusPanel instanceof HTMLElement) {
    const statusUrl = syncStatusPanel.dataset.syncStatusUrl;
    const badgeNode = syncStatusPanel.querySelector("[data-sync-live-badge]");
    const detailNode = syncStatusPanel.querySelector("[data-sync-live-detail]");
    const sidebarBadgeNode = document.querySelector("[data-sync-sidebar-badge]");
    const sidebarTextNode = document.querySelector("[data-sync-sidebar-text]");
    const sidebarStatusNode = document.querySelector(".group-sidebar-status");
    const refreshButton = syncStatusPanel.querySelector("[data-sync-refresh-button]");
    const refreshForm = syncStatusPanel.querySelector("[data-sync-refresh-form]");
    const manualStatusRefresh = syncStatusPanel.querySelector("[data-sync-status-refresh]");
    let attempts = 0;
    let pollTimer = 0;
    let pollInFlight = false;
    const maxAttempts = 60; // at most two minutes in the foreground
    const foregroundInterval = 2000;
    const backgroundInterval = 30000;
    let settled = syncStatusPanel.dataset.syncWatch !== "1";
    const setLiveStatus = (badge, detail, tone = "", sidebarText = detail) => {
      if (badgeNode) badgeNode.textContent = badge;
      if (detailNode) detailNode.textContent = detail;
      if (sidebarBadgeNode) sidebarBadgeNode.textContent = badge;
      if (sidebarTextNode) sidebarTextNode.textContent = sidebarText;
      if (sidebarStatusNode instanceof HTMLElement && tone) {
        sidebarStatusNode.classList.remove("is-online", "is-pending", "is-refresh", "is-error", "is-offline");
        sidebarStatusNode.classList.add(tone);
      }
      if (sidebarStatusNode instanceof HTMLElement) sidebarStatusNode.title = detail;
    };
    const syncTone = (sync) => {
      if (!sync || typeof sync !== "object") return "is-offline";
      if (["unavailable", "protected", "partial", "error"].includes(sync.status)) return "is-error";
      if (sync.pending) return "is-pending";
      if (sync.refresh_requested) return "is-refresh";
      return sync.online ? "is-online" : "is-offline";
    };
    const schedule = () => {
      if (attempts < maxAttempts && !pollTimer) {
        const delay = document.visibilityState === "hidden"
          ? backgroundInterval
          : foregroundInterval;
        pollTimer = window.setTimeout(() => {
          pollTimer = 0;
          poll();
        }, delay);
      }
    };
    const poll = async () => {
      if (pollInFlight) return;
      pollInFlight = true;
      attempts += 1;
      if (!statusUrl) {
        pollInFlight = false;
        return;
      }
      // A stalled reverse proxy/CDN must not leave the page permanently in
      // ``pollInFlight``.  Without a client-side deadline, one half-open
      // request made the “刷新状态” link appear unresponsive forever.
      const controller = typeof AbortController === "function"
        ? new AbortController()
        : null;
      const timeoutId = controller
        ? window.setTimeout(() => controller.abort(), 8000)
        : 0;
      try {
        const response = await fetch(statusUrl, {
          credentials: "same-origin",
          cache: "no-store",
          headers: { Accept: "application/json" },
          ...(controller ? { signal: controller.signal } : {}),
        });
        if (!response.ok) {
          setLiveStatus(
            "状态读取失败",
            `网页状态接口返回 HTTP ${response.status}；已保存的 Windows 同步请求不会丢失，请检查网站反代和服务日志。`,
            "is-error",
            `状态接口 HTTP ${response.status}`,
          );
          schedule();
          return;
        }
        const payload = await response.json();
        const sync = payload && typeof payload.sync === "object" ? payload.sync : null;
        if (!sync) {
          setLiveStatus(
            "状态数据异常",
            "网页没有返回可用的同步状态；已保存的 Windows 同步请求不会丢失，请稍后刷新状态。",
            "is-error",
            "状态接口返回异常",
          );
          schedule();
          return;
        }
        const badge = sync.badge || "同步状态未知";
        const lastSeen = sync.last_seen_text || "尚未收到 Windows 同步请求";
        const detail = `${lastSeen}。${sync.detail || sync.display_text || sync.text || ""}`;
        setLiveStatus(badge, detail, syncTone(sync), sync.display_text || sync.text || badge);
        const savedVersion = syncStatusPanel.querySelector("[data-sync-saved-version]");
        const transferState = syncStatusPanel.querySelector("[data-sync-transfer-state]");
        const appliedVersion = syncStatusPanel.querySelector("[data-sync-applied-version]");
        if (savedVersion) savedVersion.textContent = sync.revision ? `版本 ${sync.revision} 已保存` : "等待 Windows 首次上传";
        if (transferState) transferState.textContent = sync.refresh_requested ? "等待 Windows 上传" : (sync.pending ? "等待配置确认" : (sync.online ? "在线电脑已确认" : "电脑离线"));
        if (appliedVersion) appliedVersion.textContent = ["error", "protected", "partial", "unavailable"].includes(sync.status)
          ? (sync.display_text || sync.text || "应用未完成")
          : (sync.pending ? `等待版本 ${sync.revision} 确认` : `已应用版本 ${sync.applied_revision}${sync.offline_pending_count ? `；${sync.offline_pending_count} 台离线待同步` : ""}`);
        const steps = syncStatusPanel.querySelectorAll(".sync-flow-steps > li");
        steps.forEach((step, index) => {
          step.classList.remove("flow-current", "flow-complete", "flow-error");
          const complete = index === 0 ? Boolean(sync.revision) : Boolean(sync.revision && sync.online && !sync.pending && !sync.refresh_requested);
          step.classList.add(index === 2 && sync.status === "error" ? "flow-error" : (complete ? "flow-complete" : "flow-current"));
        });
        if (refreshButton instanceof HTMLButtonElement) {
          refreshButton.disabled = false;
          refreshButton.textContent = sync.refresh_stalled ? "重新获取 Windows 配置" : "获取 Windows 配置";
        }
        // Keep watching every non-terminal state, including protected/partial
        // source reads and a retryable Windows apply error. Those states can
        // recover on a later heartbeat without a full page reload; stopping
        // the poll merely because the transport is online used to leave the
        // page showing a stale "waiting" diagnosis forever.
        settled = Boolean(
          sync.online && !sync.pending && !sync.refresh_requested && sync.status === "synced"
        );
        if (!settled) schedule();
      } catch (error) {
        // A temporary browser/CDN failure must not create another server
        // request storm; the next bounded poll or a manual refresh remains
        // available.
        if (error?.name === "AbortError") {
          setLiveStatus(
            "状态读取超时",
            "网页状态接口响应超过 8 秒；这不会取消 Windows 的同步请求，请检查域名、HTTPS 反代和服务器负载后重试。",
            "is-error",
            "状态接口响应超时",
          );
        } else {
          setLiveStatus(
            "状态读取失败",
            "浏览器暂时无法读取网页同步状态；这不会取消 Windows 的同步请求，请检查当前网络或稍后重试。",
            "is-error",
            "浏览器无法读取状态",
          );
        }
        schedule();
      } finally {
        if (timeoutId) window.clearTimeout(timeoutId);
        pollInFlight = false;
      }
    };
    if (manualStatusRefresh instanceof HTMLAnchorElement) {
      manualStatusRefresh.addEventListener("click", (event) => {
        // The link remains a useful no-JavaScript fallback, while an active
        // page performs an immediate read-only request instead of merely
        // jumping to the heading and making the user think the button did
        // nothing.
        event.preventDefault();
        if (pollInFlight) return;
        if (pollTimer) {
          window.clearTimeout(pollTimer);
          pollTimer = 0;
        }
        attempts = 0;
        poll();
      });
    }
    if (refreshForm instanceof HTMLFormElement) {
      refreshForm.addEventListener("submit", async (event) => {
        event.preventDefault();
        if (refreshForm.dataset.refreshBusy === "1") return;
        refreshForm.dataset.refreshBusy = "1";
        // The request is intentionally queued for the next Windows heartbeat;
        // it cannot open a connection from Linux.  Update the live diagnostic
        // before the redirect so a slow reverse proxy still gives immediate
        // feedback instead of looking like a dead button.
        setLiveStatus(
          "请求已登记",
          "正在通知 Windows 上传当前群配置。",
          "is-refresh",
          "等待 Windows 主动同步",
        );
        if (refreshButton instanceof HTMLButtonElement) {
          refreshButton.disabled = true;
          refreshButton.textContent = "请求已提交…";
        }
        const controller = new AbortController();
        const deadline = window.setTimeout(() => controller.abort(), 10000);
        try {
          const response = await fetch(refreshForm.action, {
            method: "POST", body: new FormData(refreshForm), credentials: "same-origin",
            headers: {Accept: "application/json"}, signal: controller.signal,
          });
          if (!response.ok) throw new Error(`HTTP ${response.status}`);
          const payload = await response.json();
          if (payload.status !== "ok") throw new Error("请求未完成");
          attempts = 0;
          settled = false;
          if (pollTimer) window.clearTimeout(pollTimer);
          pollTimer = 0;
          await poll();
        } catch (error) {
          setLiveStatus("请求未确认", error.name === "AbortError" ? "请求超时，请刷新状态确认后重试。" : "请求失败，请重新登录或稍后重试。", "is-error");
        } finally {
          delete refreshForm.dataset.refreshBusy;
          window.clearTimeout(deadline);
          if (refreshButton instanceof HTMLButtonElement) {
            refreshButton.disabled = false;
            refreshButton.textContent = "重新获取 Windows 配置";
          }
        }
      });
    }
    document.addEventListener("visibilitychange", () => {
      if (document.visibilityState !== "visible" || settled || pollInFlight) return;
      if (pollTimer) {
        window.clearTimeout(pollTimer);
        pollTimer = 0;
      }
      // A tab may have been hidden during the whole retry window.  Give a
      // newly visible page one bounded read without creating a background
      // request loop.
      attempts = 0;
      poll();
    });
    if (!settled) schedule();
  }

  // Keep long feature lists usable without another round trip.  Each saved
  // rule list gets an independent local search box; changing a filter never
  // changes the form draft or writes a new Windows revision.  Read-only
  // runtime tables use the same behavior, while the CMD table keeps its
  // server-side QQ/name/time filters and pager.
const initGroupCollectionSearch = () => {
  const memberMessageViewer = document.querySelector("[data-member-message-view]");
  const memberMessageTitle = memberMessageViewer?.querySelector("[data-member-message-title]");
  const memberMessageStatus = memberMessageViewer?.querySelector("[data-member-message-status]");
  const memberMessageBody = memberMessageViewer?.querySelector("[data-member-message-body]");
  let selectedMessageUser = "";
  let selectedMessageRecords = null;
  let selectedMessageRequest = 0;
  const messageTypeLabels = {
    face: "表情", mface: "表情包", marketface: "表情包", flashimage: "图片", flash_image: "图片", image: "图片", record: "语音", audio: "语音", video: "视频",
    file: "文件", forward: "转发", node: "转发", at: "艾特", text: "文字", operation: "群管操作",
  };
  const messageText = (value, fallback = "-") => {
    const result = value == null ? "" : String(value);
    return result || fallback;
  };
  const isSafeMessageMediaUrl = (rawUrl) => {
    if (typeof rawUrl === "string" && /^data:image\/(?:png|jpeg|webp|gif|bmp);base64,[A-Za-z0-9+/=]+$/.test(rawUrl) && rawUrl.length <= 700000) return true;
    try {
      const url = new URL(String(rawUrl));
      const host = url.hostname.toLowerCase();
      return url.protocol === "https:" && ["qpic.cn", "gtimg.cn", "qq.com", "nt.qq.com.cn", "koishi.js.org"].some((suffix) => (
        host === suffix || host.endsWith(`.${suffix}`)
      ));
    } catch (_) {
      return false;
    }
  };
  const appendMessageVisuals = (container, item, limit = 6) => {
    if (!(container instanceof HTMLElement) || !item || typeof item !== "object") return;
    const declared = Array.isArray(item.media_items) ? item.media_items : [];
    const mediaItems = declared.length
      ? declared.slice(0, limit)
      : (Array.isArray(item.media_urls) ? item.media_urls.slice(0, limit).map((url) => ({ kind: "image", url })) : []);
    // Older Linux rows may contain only face_labels because they were stored
    // before face media was projected. Reconstruct ordinary QQ face images at
    // render time so historical messages do not stay text-only.
    const historicalFaces = Array.isArray(item.face_labels) ? item.face_labels : [];
    historicalFaces.forEach((rawFace) => {
      const faceId = String(rawFace || "").trim();
      if (!/^\d{1,4}$/.test(faceId)) return;
      const faceUrl = `https://koishi.js.org/QFace/assets/qq_emoji/${faceId}/png/${faceId}.png`;
      if (!mediaItems.some((media) => media && media.url === faceUrl) && mediaItems.length < limit) {
        mediaItems.push({ kind: "image", url: faceUrl, name: `QQ表情 ${faceId}` });
      }
    });
    mediaItems.forEach((rawItem) => {
      let rawUrl = rawItem && typeof rawItem === "object" ? rawItem.url : "";
      if (/^[1-9][0-9]{0,18}\/[0-7]$/.test(rawItem?.preview || "")) {
        const endpoint = document.querySelector("[data-group-message-history-url]")?.dataset.groupMessageHistoryUrl;
        if (!endpoint) return;
        rawUrl = `${endpoint}/media/${rawItem.preview}`;
      } else if (!isSafeMessageMediaUrl(rawUrl)) return;
      const kind = String(rawItem.kind || "file").toLowerCase();
      const title = String(rawItem.name || "").trim();
      const link = document.createElement("a");
      link.href = String(rawUrl);
      link.target = "_blank";
      link.rel = "noopener noreferrer";
      link.className = `message-media-preview message-media-${kind}`;
      let preview = link;
      if (kind === "image") {
        link.setAttribute("aria-label", "打开群消息原图");
        const image = document.createElement("img");
        image.src = String(rawUrl);
        image.alt = title || "群消息图片";
        image.loading = "lazy";
        image.referrerPolicy = "no-referrer";
        image.addEventListener("error", () => link.remove());
        link.append(image);
      } else if (kind === "audio" || kind === "record") {
        const wrapper = document.createElement("span");
        wrapper.className = "message-media-preview message-media-audio";
        const label = document.createElement("span");
        label.className = "message-media-label";
        label.textContent = title ? `语音：${title}` : "语音（可播放）";
        const audio = document.createElement("audio");
        audio.controls = true;
        audio.preload = "metadata";
        audio.src = String(rawUrl);
        audio.addEventListener("error", () => {
          label.textContent = "该语音格式无法直接播放，点击下载或在新页面打开";
        });
        link.textContent = "打开原语音";
        link.setAttribute("aria-label", "打开或下载群语音");
        wrapper.append(label, audio, link);
        preview = wrapper;
      } else if (kind === "video") {
        const wrapper = document.createElement("span");
        wrapper.className = "message-media-preview message-media-video";
        const video = document.createElement("video");
        video.controls = true;
        video.preload = "metadata";
        video.src = String(rawUrl);
        video.addEventListener("error", () => wrapper.remove());
        link.textContent = "打开原视频";
        link.setAttribute("aria-label", "打开群视频原文件");
        wrapper.append(video, link);
        preview = wrapper;
      } else {
        link.classList.add("message-media-file");
        link.textContent = title ? `附件：${title}` : "打开群消息附件";
      }
      container.append(document.createElement("br"), preview);
    });
    const faceLabels = Array.isArray(item.face_labels) ? item.face_labels.slice(0, 8) : [];
    faceLabels.forEach((rawLabel) => {
      const label = String(rawLabel || "").replace(/^\/+/, "").trim();
      if (!label) return;
      const chip = document.createElement("span");
      chip.className = "message-face-label";
      chip.textContent = `QQ 表情：${label}`;
      container.append(document.createElement("br"), chip);
    });
  };
  const renderMemberMessages = () => {
    if (!(memberMessageBody instanceof HTMLElement) || !selectedMessageUser) return;
    const runtimeRecords = Array.isArray(window.__jokerRuntimeMessages) ? window.__jokerRuntimeMessages : [];
    const records = Array.isArray(selectedMessageRecords) ? selectedMessageRecords : runtimeRecords;
    const selected = records.filter((item) => item && String(item.user_id || "") === selectedMessageUser);
    if (memberMessageTitle instanceof HTMLElement) memberMessageTitle.textContent = `成员 ${selectedMessageUser} 的消息记录`;
    memberMessageBody.replaceChildren();
    if (!selected.length) {
      const row = document.createElement("tr");
      const cell = document.createElement("td");
      cell.colSpan = 5;
      cell.className = "muted";
      cell.textContent = records.length
        ? "该成员暂无已同步消息；只显示开启群消息记录后 Windows 收到的消息。"
        : "Windows 尚未同步消息记录，请确认群消息记录已开启并等待下一条群消息。";
      row.append(cell);
      memberMessageBody.append(row);
      if (memberMessageStatus instanceof HTMLElement) memberMessageStatus.textContent = cell.textContent;
      return;
    }
    if (memberMessageStatus instanceof HTMLElement) memberMessageStatus.textContent = `已同步 ${selected.length} 条记录，最新消息在前。`;
    if (Array.isArray(selectedMessageRecords) && memberMessageStatus instanceof HTMLElement) {
      memberMessageStatus.textContent = "已读取该成员 " + selected.length + " 条已保存消息，最新消息在前。";
    }
    selected.forEach((item) => {
      const row = document.createElement("tr");
      const time = document.createElement("td");
      time.textContent = messageText(item.timestamp_text || item.timestamp);
      const content = document.createElement("td");
      content.className = "breakable";
      content.textContent = messageText(item.content || (item.has_image ? "[图片]" : "-"));
      appendMessageVisuals(content, item, 4);
      const media = document.createElement("td");
      const kinds = String(item.message_types || "").split(",").map((kind) => kind.trim()).filter(Boolean);
      media.textContent = kinds.map((kind) => messageTypeLabels[kind] || kind).join("、") || "文字";
      const status = document.createElement("td");
      const direction = String(item.direction || "inbound").toLowerCase();
      const state = item.recalled ? "已撤回" : "正常";
      status.textContent = direction === "outbound" ? `机器人发送 · ${state}` : (direction === "system" ? `群管操作 · ${state}` : state);
      const recall = document.createElement("td");
      recall.className = "breakable";
      recall.textContent = item.recalled
        ? `${messageText(item.recall_reason, "系统撤回")}${item.recalled_at_text ? `\n${item.recalled_at_text}` : ""}`
        : "-";
      row.append(time, content, media, status, recall);
      memberMessageBody.append(row);
    });
  };
  document.addEventListener("joker-message-cache-updated", renderMemberMessages);
  const closeMemberMessageViewer = () => {
    selectedMessageUser = "";
    selectedMessageRecords = null;
    if (memberMessageViewer instanceof HTMLElement) memberMessageViewer.hidden = true;
  };
  memberMessageViewer?.querySelectorAll("[data-member-message-clear]").forEach((control) => {
    control.addEventListener("click", closeMemberMessageViewer);
  });
  document.addEventListener("keydown", (event) => {
    if (event.key === "Escape" && memberMessageViewer instanceof HTMLElement && !memberMessageViewer.hidden) {
      closeMemberMessageViewer();
    }
  });
  const loadMemberMessages = async (userId) => {
    const runtimePanel = document.querySelector("[data-runtime-status-url]");
    const runtimeUrl = runtimePanel instanceof HTMLElement
      ? String(runtimePanel.dataset.runtimeStatusUrl || "")
      : "";
    const baseEndpoint = runtimeUrl.replace(
      /\/runtime-status(?:\?.*)?$/,
      "/members/" + encodeURIComponent(userId) + "/messages",
    );
    if (!baseEndpoint) return;
    const requestId = ++selectedMessageRequest;
    selectedMessageRecords = [];
    memberMessageBody?.replaceChildren();
    if (memberMessageStatus instanceof HTMLElement) {
      memberMessageStatus.textContent = "正在读取该成员完整消息明细…";
    }
    try {
      let payload = null;
      let lastCount = -1;
      let stalledAttempts = 0;
      for (let attempt = 0; attempt < 16; attempt += 1) {
        const suffix = baseEndpoint.includes("?") ? "&" : "?";
        const response = await fetch(
          baseEndpoint + suffix + "sync=" + (attempt === 0 ? "1" : "0"),
          {
            cache: "no-store",
            headers: { Accept: "application/json" },
            credentials: "same-origin",
          },
        );
        payload = await response.json();
        if (requestId !== selectedMessageRequest || userId !== selectedMessageUser) return;
        if (!response.ok) {
          throw new Error(String(payload?.detail || "HTTP " + response.status));
        }
        selectedMessageRecords = Array.isArray(payload?.records) ? payload.records : [];
        renderMemberMessages();
        const expected = Number(payload?.expected_count || 0);
        if (!payload?.sync_pending || !Number.isFinite(expected) || selectedMessageRecords.length >= expected) {
          break;
        }
        stalledAttempts = selectedMessageRecords.length <= lastCount
          ? stalledAttempts + 1
          : 0;
        lastCount = selectedMessageRecords.length;
        if (memberMessageStatus instanceof HTMLElement) {
          memberMessageStatus.textContent = `正在从 Windows 本地缓存补传消息（${selectedMessageRecords.length}/${expected}）…`;
        }
        if (stalledAttempts >= 3) {
          if (memberMessageStatus instanceof HTMLElement) {
            memberMessageStatus.textContent = `Windows 尚未确认本次消息回补（当前 ${selectedMessageRecords.length}/${expected}）。已停止等待，Windows 终端将显示具体失败原因；修复后重新点击“查看消息”即可。`;
          }
          break;
        }
        await new Promise((resolve) => window.setTimeout(resolve, 3000));
      }
    } catch (_) {
      if (requestId !== selectedMessageRequest || userId !== selectedMessageUser) return;
      selectedMessageRecords = [];
      memberMessageBody?.replaceChildren();
      if (memberMessageStatus instanceof HTMLElement) {
        memberMessageStatus.textContent = "成员消息读取失败，请稍后再次点击查看。";
      }
    }
  };
  const groupMessagePanel = document.querySelector("[data-group-message-history-url]");
  const groupMessageList = groupMessagePanel?.querySelector("[data-group-message-list]");
  const groupMessageStatus = groupMessagePanel?.querySelector("[data-group-message-status]");
  const groupMessageSearch = groupMessagePanel?.querySelector("[data-group-message-search]");
  const groupMessageDirection = groupMessagePanel?.querySelector("[data-group-message-direction]");
  const groupMessageType = groupMessagePanel?.querySelector("[data-group-message-type]");
  const groupMessageState = groupMessagePanel?.querySelector("[data-group-message-state]");
  const groupMessageSort = groupMessagePanel?.querySelector("[data-group-message-sort]");
  let groupMessageRecords = [];
  let groupMessageLoading = false;
  const renderGroupMessageHistory = () => {
    if (!(groupMessageList instanceof HTMLElement)) return;
    const query = groupMessageSearch instanceof HTMLInputElement
      ? groupMessageSearch.value.trim().toLocaleLowerCase()
      : "";
    const wantedType = groupMessageType instanceof HTMLSelectElement ? groupMessageType.value : "";
    const wantedDirection = groupMessageDirection instanceof HTMLSelectElement ? groupMessageDirection.value : "";
    const wantedState = groupMessageState instanceof HTMLSelectElement ? groupMessageState.value : "";
    const ascending = groupMessageSort instanceof HTMLSelectElement && groupMessageSort.value === "asc";
    const records = groupMessageRecords.filter((item) => {
      if (!item || typeof item !== "object") return false;
      if (wantedDirection && String(item.direction || "inbound").toLowerCase() !== wantedDirection) return false;
      const kinds = String(item.message_types || "").split(",").map((kind) => kind.trim()).filter(Boolean);
      if (wantedType && !kinds.includes(wantedType)) return false;
      if (wantedState === "recalled" && !item.recalled) return false;
      if (wantedState === "normal" && item.recalled) return false;
      return !query || JSON.stringify(item).toLocaleLowerCase().includes(query);
    }).sort((left, right) => {
      const delta = Number(left.timestamp || 0) - Number(right.timestamp || 0);
      return ascending ? delta : -delta;
    });
    groupMessageList.replaceChildren();
    if (!records.length) {
      const empty = document.createElement("div");
      empty.className = "empty-state";
      empty.textContent = groupMessageRecords.length
        ? "没有符合当前筛选条件的已保存消息。"
        : "暂时没有已保存的群消息；Windows 收到新消息后会先写入本地缓存，再静默上传。";
      groupMessageList.append(empty);
      return;
    }
    const fragment = document.createDocumentFragment();
    records.forEach((item) => {
      const row = document.createElement("article");
      row.className = `group-chat-message${item.recalled ? " is-recalled" : ""}`;
      const meta = document.createElement("div");
      meta.className = "group-chat-message-meta";
      const sender = document.createElement("strong");
      const direction = String(item.direction || "inbound").toLowerCase();
      sender.textContent = direction === "outbound"
        ? "机器人"
        : (direction === "system" ? "群管操作" : messageText(item.user_name || item.nickname || item.user_id, "未知成员"));
      const account = document.createElement("span");
      account.textContent = `${direction === "system" ? "系统" : `QQ ${messageText(item.user_id)}`} · ${messageText(item.timestamp_text || item.timestamp)}`;
      meta.append(sender, account);
      const bubble = document.createElement("div");
      bubble.className = "group-chat-message-bubble";
      bubble.textContent = messageText(item.content || (item.has_image ? "[图片]" : "-"));
      appendMessageVisuals(bubble, item, 6);
      const types = String(item.message_types || "").split(",").map((kind) => kind.trim()).filter(Boolean);
      const tags = document.createElement("div");
      tags.className = "group-chat-message-tags";
      const mediaTag = document.createElement("span");
      mediaTag.textContent = types.map((kind) => messageTypeLabels[kind] || kind).join("、") || "文字";
      tags.append(mediaTag);
      if (direction === "outbound") {
        const outbound = document.createElement("span");
        outbound.textContent = "机器人发送";
        tags.append(outbound);
      } else if (direction === "system") {
        const system = document.createElement("span");
        system.textContent = "群管操作";
        tags.append(system);
      }
      if (item.recalled) {
        const recalled = document.createElement("span");
        recalled.className = "is-danger";
        recalled.textContent = `已撤回${item.recall_reason ? `：${messageText(item.recall_reason)}` : ""}`;
        tags.append(recalled);
      }
      row.append(meta, bubble, tags);
      fragment.append(row);
    });
    groupMessageList.append(fragment);
  };
  const loadGroupMessageHistory = async () => {
    if (!(groupMessagePanel instanceof HTMLElement) || groupMessageLoading) return;
    const endpoint = String(groupMessagePanel.dataset.groupMessageHistoryUrl || "");
    if (!endpoint) return;
    groupMessageLoading = true;
    if (groupMessageStatus instanceof HTMLElement) groupMessageStatus.textContent = "正在读取 Linux 已保存聊天记录…";
    try {
      const response = await fetch(`${endpoint}?limit=10000`, {
        cache: "no-store",
        headers: { Accept: "application/json" }, credentials: "same-origin",
      });
      const payload = await response.json();
      if (!response.ok) throw new Error(String(payload?.detail || `HTTP ${response.status}`));
      groupMessageRecords = Array.isArray(payload?.records) ? payload.records : [];
      renderGroupMessageHistory();
      if (groupMessageStatus instanceof HTMLElement) {
        groupMessageStatus.textContent = `已显示 ${groupMessageRecords.length} 条已保存群聊天记录；新消息会先写入 Windows，再按时间戳增量上传。`;
      }
    } catch (_) {
      groupMessageRecords = [];
      groupMessageList?.replaceChildren();
      if (groupMessageStatus instanceof HTMLElement) {
        groupMessageStatus.textContent = "聊天记录读取失败，请稍后点击刷新。";
      }
    } finally {
      groupMessageLoading = false;
    }
  };
  groupMessageSearch?.addEventListener("input", renderGroupMessageHistory);
  groupMessageDirection?.addEventListener("change", renderGroupMessageHistory);
  groupMessageType?.addEventListener("change", renderGroupMessageHistory);
  groupMessageState?.addEventListener("change", renderGroupMessageHistory);
  groupMessageSort?.addEventListener("change", renderGroupMessageHistory);
  groupMessagePanel?.querySelector("[data-group-message-reload]")?.addEventListener("click", loadGroupMessageHistory);
  if (groupMessagePanel instanceof HTMLElement) {
    groupMessagePanel.addEventListener("portal:section-show", loadGroupMessageHistory);
    if (!groupMessagePanel.hidden) void loadGroupMessageHistory();
    window.setInterval(() => {
      if (!groupMessagePanel.hidden && document.visibilityState === "visible") {
        void loadGroupMessageHistory();
      }
    }, 15_000);
  }
    const addSearch = (container, rows, labelText, emptyText) => {
      if (!(container instanceof HTMLElement)) return;
      const liveRuntimeTable = container.querySelector(
        "tbody[data-runtime-operation-list], tbody[data-rcon-operation-list], tbody[data-rcon-error-list]"
      );
      if (!rows.length && !liveRuntimeTable) return;
      const input = document.createElement("input");
      input.type = "search";
      input.className = "collection-search-input";
      input.placeholder = labelText || "搜索已保存内容";
      input.setAttribute("aria-label", input.placeholder);
      const label = document.createElement("label");
      label.className = "list-search";
      label.append(input);
      container.before(label);
      const pageSizeRaw = Number.parseInt(container.dataset.pageSize || "10", 10);
      let pageSize = Number.isFinite(pageSizeRaw) && pageSizeRaw > 0
        ? Math.min(100, pageSizeRaw)
        : 10;
      const pager = document.createElement("div");
      pager.className = "collection-pager pagination";
      pager.setAttribute("aria-label", "列表分页");
      const summary = document.createElement("span");
      summary.className = "pagination-summary";
      const links = document.createElement("div");
      links.className = "pagination-links";
      const pageSizeLabel = document.createElement("label");
      pageSizeLabel.className = "pagination-size";
      pageSizeLabel.textContent = "每页";
      const pageSizeSelect = document.createElement("select");
      pageSizeSelect.setAttribute("aria-label", "每页显示数量");
      [10, 20, 50, 100].forEach((size) => {
        const option = document.createElement("option");
        option.value = String(size);
        option.textContent = String(size);
        option.selected = size === pageSize;
        pageSizeSelect.append(option);
      });
      pageSizeSelect.addEventListener("change", () => {
        const next = Number.parseInt(pageSizeSelect.value, 10);
        if (!Number.isFinite(next) || next <= 0) return;
        pageSize = Math.min(100, next);
        currentPage = 1;
        renderPager();
      });
      pageSizeLabel.append(pageSizeSelect);
      pager.append(summary, pageSizeLabel, links);
      container.after(pager);
      let empty = null;
      let currentPage = 1;
      let matchedRows = rows.slice();
      const renderPager = () => {
        const pageCount = Math.max(1, Math.ceil(matchedRows.length / pageSize));
        currentPage = Math.min(Math.max(1, currentPage), pageCount);
        const start = (currentPage - 1) * pageSize;
        const end = Math.min(start + pageSize, matchedRows.length);
        rows.forEach((row) => { row.hidden = true; });
        matchedRows.slice(start, end).forEach((row) => { row.hidden = false; });
        summary.textContent = matchedRows.length
          ? `显示 ${start + 1}-${end} / 共 ${matchedRows.length} 条`
          : "共 0 条";
        links.replaceChildren();
        if (pageCount <= 1) {
          pager.hidden = !matchedRows.length;
          return;
        }
        pager.hidden = false;
        const addPageButton = (page, label, current = false) => {
          const button = document.createElement("button");
          button.type = "button";
          button.className = `button ghost small${current ? " active" : ""}`;
          button.textContent = label;
          button.setAttribute("aria-label", `第 ${page} 页`);
          if (current) button.setAttribute("aria-current", "page");
          button.disabled = current;
          button.addEventListener("click", () => {
            currentPage = page;
            renderPager();
          });
          links.append(button);
        };
        if (currentPage > 1) addPageButton(currentPage - 1, "上一页");
        const first = Math.max(1, currentPage - 2);
        const last = Math.min(pageCount, currentPage + 2);
        if (first > 1) {
          addPageButton(1, "1", currentPage === 1);
          if (first > 2) {
            const ellipsis = document.createElement("span");
            ellipsis.className = "pagination-ellipsis";
            ellipsis.textContent = "…";
            links.append(ellipsis);
          }
        }
        for (let page = first; page <= last; page += 1) {
          if (page === 1 && first > 1) continue;
          addPageButton(page, String(page), page === currentPage);
        }
        if (last < pageCount) {
          if (last < pageCount - 1) {
            const ellipsis = document.createElement("span");
            ellipsis.className = "pagination-ellipsis";
            ellipsis.textContent = "…";
            links.append(ellipsis);
          }
          addPageButton(pageCount, String(pageCount), currentPage === pageCount);
        }
        if (currentPage < pageCount) addPageButton(currentPage + 1, "下一页");
      };
      const filter = () => {
        const needle = input.value.trim().toLocaleLowerCase();
        matchedRows = rows.filter((row) => (
          !needle || (row.textContent || "").toLocaleLowerCase().includes(needle)
        ));
        currentPage = 1;
        renderPager();
        if (!matchedRows.length && needle) {
          if (!empty) {
            empty = document.createElement("div");
            empty.className = "empty-state compact collection-no-match";
            empty.textContent = emptyText || "没有匹配内容";
            container.append(empty);
          }
          empty.hidden = false;
        } else if (empty) {
          empty.hidden = true;
        }
      };
      container.addEventListener("joker:table-rows-updated", () => {
        rows = Array.from(container.querySelectorAll("tbody tr")).filter((row) => (
          row instanceof HTMLElement && !row.querySelector(".muted")
        ));
        currentPage = 1;
        filter();
      });
      input.addEventListener("input", filter);
      renderPager();
    };

    document.querySelectorAll("[data-searchable-list]").forEach((list) => {
      if (!(list instanceof HTMLElement)) return;
      const rows = Array.from(list.children).filter((row) => (
        row instanceof HTMLElement && (
          row.dataset.collectionItem === "" ||
          row.dataset.collectionItem === "1" ||
          row.classList.contains("list-item") ||
          row.classList.contains("lottery-campaign-card")
        )
      ));
      addSearch(list, rows, list.dataset.searchPlaceholder, "没有匹配的已保存内容");
    });

    const initTableSearch = (wrapper) => {
      if (!(wrapper instanceof HTMLElement) || wrapper.hasAttribute("data-server-paginated")) return;
      const rows = Array.from(wrapper.querySelectorAll("tbody tr")).filter((row) => (
        row instanceof HTMLElement && !row.querySelector(".muted")
      ));
      addSearch(wrapper, rows, "搜索当前功能数据", "没有匹配的数据");
    };
    document.querySelectorAll(".group-section-panel .table-wrap:not(.console-table):not(.message-cache-table):not(.member-directory)").forEach(initTableSearch);

    // Message history is intentionally not paged or truncated. Keep only a
    // local filter so the member-row "查看消息" shortcut still works.
    document.querySelectorAll(".message-cache-table").forEach((wrapper) => {
      if (!(wrapper instanceof HTMLElement)) return;
      const input = document.createElement("input");
      input.type = "search";
      input.className = "collection-search-input";
      input.dataset.messageSearch = "1";
      input.placeholder = "搜索消息、QQ号或媒体类型";
      input.setAttribute("aria-label", input.placeholder);
      const label = document.createElement("label");
      label.className = "list-search";
      label.append(input);
      wrapper.before(label);
      input.addEventListener("input", () => {
        wrapper.dispatchEvent(new CustomEvent("message-cache-filter", {
          detail: { query: input.value.trim() },
        }));
      });
    });

    const openMemberMessages = (userId) => {
      const normalizedUserId = String(userId || "").trim();
      if (!normalizedUserId) return;
      selectedMessageUser = normalizedUserId;
      selectedMessageRecords = null;
      window.__jokerSelectedMessageUser = normalizedUserId;
      if (memberMessageViewer instanceof HTMLElement) {
        memberMessageViewer.hidden = false;
        renderMemberMessages();
        memberMessageViewer.querySelector(".member-message-modal-dialog")?.focus();
      }
      void loadMemberMessages(normalizedUserId);
      const table = document.querySelector(".message-cache-table");
      if (!(table instanceof HTMLElement)) return;
      // The table starts as an empty stub until Windows sends the first
      // heartbeat. Filter dynamic rows directly so this shortcut still works
      // when the search control did not exist at page load.
      table.querySelectorAll("tbody tr[data-message-user-id]").forEach((row) => {
        if (row instanceof HTMLElement) {
          row.hidden = String(row.dataset.messageUserId || "") !== normalizedUserId;
        }
      });
      const messageSearch = table.previousElementSibling?.querySelector("input[data-message-search]");
      if (messageSearch instanceof HTMLInputElement) {
        messageSearch.value = normalizedUserId;
        messageSearch.dispatchEvent(new Event("input", { bubbles: true }));
      }
      table.closest(".runtime-panel-block")?.scrollIntoView({ behavior: "smooth", block: "start" });
    };

    document.querySelectorAll("[data-member-directory-toolbar]").forEach((toolbar) => {
      if (!(toolbar instanceof HTMLElement)) return;
      const panel = toolbar.closest("[data-group-section-panel]");
      const directory = panel?.querySelector(".member-directory");
      const body = directory?.querySelector("tbody");
      const dataNode = panel?.querySelector("[data-member-directory-data]");
      const pager = panel?.querySelector("[data-member-directory-pager]");
      const selectorInput = panel?.querySelector("[data-member-filter]");
      const selector = panel?.querySelector("[data-member-select]");
      if (!(body instanceof HTMLTableSectionElement) || !(dataNode instanceof HTMLScriptElement)) return;

      let rawMembers = [];
      try {
        const parsed = JSON.parse(dataNode.textContent || "[]");
        rawMembers = Array.isArray(parsed) ? parsed : [];
      } catch (_) {
        rawMembers = [];
      }
      const number = (value) => {
        const parsed = Number(value || 0);
        return Number.isFinite(parsed) ? parsed : 0;
      };
      const roleLabel = (member) => ({ owner: "群主", admin: "管理员" })[String(member.role || "")] || "成员";
      const memberName = (member) => String(
        member.nickname || member.card || member.user_name || "未获取姓名"
      );
      let members = rawMembers.filter((member) => member && typeof member === "object").map((member, index) => {
        const searchable = [
          member.user_id, member.nickname, member.user_name, member.card, member.title,
          member.role, member.level_text, member.qq_level, member.group_level,
          member.activity_count, roleLabel(member),
        ].join(" ").toLocaleLowerCase();
        return { ...member, _index: index, _searchable: searchable };
      });
      const search = toolbar.querySelector("[data-member-directory-search]");
      const filter = toolbar.querySelector("[data-member-directory-filter]");
      const sort = toolbar.querySelector("[data-member-directory-sort]");
      let pageSize = Math.max(1, Math.min(100, number(directory?.dataset.pageSize) || 20));
      let currentPage = 1;
      let renderScheduled = false;
      let directoryLoaded = false;
      let directoryLoading = false;

      const memberSelectLabel = (member) => {
        const card = member.card ? ` · 群名片：${member.card}` : "";
        return `${memberName(member)}（QQ：${member.user_id || "-"}）${card} · QQ等级：${member.level_text || member.qq_level || "未返回"} · 群等级：${number(member.group_level)} · 近30天：${number(member.activity_count)}条 · ${roleLabel(member)}`;
      };
      const refreshMemberSelector = () => {
        if (!(selector instanceof HTMLSelectElement)) return;
        const selected = new Set(Array.from(selector.selectedOptions).map((option) => String(option.value || "")).filter(Boolean));
        const needle = selectorInput instanceof HTMLInputElement
          ? selectorInput.value.trim().toLocaleLowerCase()
          : "";
        const matched = needle
          ? members.filter((member) => member._searchable.includes(needle))
          : members;
        const visible = matched.slice(0, 100);
        selector.replaceChildren();
        const placeholder = document.createElement("option");
        placeholder.value = "";
        placeholder.disabled = true;
        placeholder.textContent = !members.length
          ? "等待 Windows 同步成员"
          : needle && !matched.length
            ? "没有匹配成员"
            : matched.length > visible.length
              ? `匹配 ${matched.length} 人，请继续输入缩小范围`
              : `请选择成员（匹配 ${matched.length} 人）`;
        selector.append(placeholder);
        const appendOption = (member) => {
          const option = document.createElement("option");
          option.value = String(member.user_id || "");
          option.textContent = memberSelectLabel(member);
          option.selected = selected.has(option.value);
          selector.append(option);
        };
        visible.forEach(appendOption);
        selected.forEach((selectedId) => {
          const selectedMember = members.find((member) => String(member.user_id || "") === selectedId);
          if (selectedMember && !visible.some((member) => String(member.user_id || "") === selectedId)) appendOption(selectedMember);
        });
      };
      const appendCell = (row, value, className = "") => {
        const cell = document.createElement("td");
        if (className) cell.className = className;
        cell.textContent = value == null || value === "" ? "-" : String(value);
        row.append(cell);
        return cell;
      };
      const createRow = (member) => {
        const row = document.createElement("tr");
        row.dataset.memberRow = "1";
        row.dataset.activity = String(number(member.activity_count));
        row.dataset.lastMessage = String(number(member.last_message_at));
        row.dataset.qqLevel = String(number(member.qq_level));
        row.dataset.muted = member.mute_until_text && member.mute_until_text !== "未禁言" ? "1" : "0";
        row.dataset.role = String(member.role || "member");
        appendCell(row, member.user_id);
        appendCell(row, member.nickname);
        appendCell(row, member.card);
        appendCell(row, roleLabel(member));
        appendCell(row, member.level_text || member.qq_level || "未返回");
        appendCell(row, number(member.group_level));
        appendCell(row, member.title);
        appendCell(row, member.join_time_text);
        const activity = appendCell(row, "");
        activity.textContent = `${number(member.activity_count)} 条 / 30天`;
        activity.append(document.createElement("br"));
        const detail = document.createElement("small");
        detail.textContent = `文字 ${number(member.text_count)} · 图片 ${number(member.image_count)} · 视频 ${number(member.video_count)} · 文件 ${number(member.file_count)} · 转发 ${number(member.forward_count)}`;
        activity.append(detail);
        appendCell(row, member.last_message_text || member.last_message_types || "暂无消息内容", "breakable");
        appendCell(row, member.last_message_at ? member.last_message_at_text || "-" : member.last_sent_time_text || "暂无发言记录");
        appendCell(row, member.mute_until_text || "未禁言");
        const action = document.createElement("td");
        const button = document.createElement("button");
        button.type = "button";
        button.className = "button ghost small";
        button.dataset.messageViewUser = String(member.user_id || "");
        button.textContent = "查看消息";
        action.append(button);
        row.append(action);
        return row;
      };
      const renderPager = (matchedCount, pageCount, start, end) => {
        if (!(pager instanceof HTMLElement)) return;
        pager.replaceChildren();
        pager.hidden = !matchedCount;
        const summary = document.createElement("span");
        summary.className = "pagination-summary";
        summary.textContent = `显示 ${start + 1}-${end} / 共 ${matchedCount} 人`;
        const sizeLabel = document.createElement("label");
        sizeLabel.className = "pagination-size";
        sizeLabel.textContent = "每页";
        const sizeSelect = document.createElement("select");
        sizeSelect.setAttribute("aria-label", "成员每页显示数量");
        [10, 20, 50, 100].forEach((size) => {
          const option = document.createElement("option");
          option.value = String(size);
          option.textContent = `${size} 人`;
          option.selected = size === pageSize;
          sizeSelect.append(option);
        });
        sizeSelect.addEventListener("change", () => {
          const next = Number.parseInt(sizeSelect.value, 10);
          if (!Number.isFinite(next) || next < 1) return;
          pageSize = Math.min(100, Math.max(1, next));
          currentPage = 1;
          render();
        });
        sizeLabel.append(sizeSelect);
        pager.append(summary, sizeLabel);
        const jumpLabel = document.createElement("label");
        jumpLabel.className = "pagination-size";
        jumpLabel.textContent = "跳转到";
        const jumpInput = document.createElement("input");
        jumpInput.type = "number";
        jumpInput.min = "1";
        jumpInput.max = String(pageCount);
        jumpInput.value = String(currentPage);
        jumpInput.inputMode = "numeric";
        jumpInput.setAttribute("aria-label", "成员页码");
        jumpInput.addEventListener("change", () => {
          const next = Number.parseInt(jumpInput.value, 10);
          if (!Number.isFinite(next)) {
            jumpInput.value = String(currentPage);
            return;
          }
          currentPage = Math.min(pageCount, Math.max(1, next));
          render();
        });
        jumpLabel.append(jumpInput, document.createTextNode(` / ${pageCount} 页`));
        pager.append(jumpLabel);
        if (pageCount <= 1) return;
        const links = document.createElement("div");
        links.className = "pagination-links";
        const addButton = (page, label, active = false) => {
          const button = document.createElement("button");
          button.type = "button";
          button.className = `button ghost small${active ? " active" : ""}`;
          button.textContent = label;
          button.disabled = active;
          button.addEventListener("click", () => { currentPage = page; render(); });
          links.append(button);
        };
        if (currentPage > 1) addButton(currentPage - 1, "上一页");
        const first = Math.max(1, currentPage - 2);
        const last = Math.min(pageCount, currentPage + 2);
        for (let page = first; page <= last; page += 1) addButton(page, String(page), page === currentPage);
        if (currentPage < pageCount) addButton(currentPage + 1, "下一页");
        pager.append(links);
      };
      const render = () => {
        const query = search instanceof HTMLInputElement ? search.value.trim().toLocaleLowerCase() : "";
        const mode = filter instanceof HTMLSelectElement ? filter.value : "all";
        const sortMode = sort instanceof HTMLSelectElement ? sort.value : "activity_desc";
        const matched = members.filter((member) => {
          if (query && !member._searchable.includes(query)) return false;
          if (mode === "active") return number(member.activity_count) > 0;
          if (mode === "silent") return number(member.activity_count) === 0;
          if (mode === "muted") return Boolean(member.mute_until_text && member.mute_until_text !== "未禁言");
          if (mode === "admin") return ["owner", "admin"].includes(String(member.role || ""));
          return true;
        });
        const ordering = {
          activity_desc: ["activity_count", -1], activity_asc: ["activity_count", 1],
          last_desc: ["last_message_at", -1], last_asc: ["last_message_at", 1],
          qq_level_desc: ["qq_level", -1], qq_level_asc: ["qq_level", 1],
        };
        const [key, direction] = ordering[sortMode] || ordering.activity_desc;
        matched.sort((left, right) => {
          const delta = number(left[key]) - number(right[key]);
          if (delta) return delta * direction;
          return memberName(left).localeCompare(memberName(right), "zh-CN") || left._index - right._index;
        });
        const pageCount = Math.max(1, Math.ceil(matched.length / pageSize));
        currentPage = Math.min(Math.max(1, currentPage), pageCount);
        const start = (currentPage - 1) * pageSize;
        const visible = matched.slice(start, start + pageSize);
        body.replaceChildren();
        if (!visible.length) {
          const row = document.createElement("tr");
          const cell = document.createElement("td");
          cell.colSpan = 13;
          cell.className = "muted";
          cell.textContent = members.length ? "没有符合当前筛选条件的成员。" : "暂未收到成员列表。";
          row.append(cell);
          body.append(row);
        } else {
          const fragment = document.createDocumentFragment();
          visible.forEach((member) => fragment.append(createRow(member)));
          body.append(fragment);
        }
        renderPager(matched.length, pageCount, start, Math.min(start + visible.length, matched.length));
      };
      const scheduleRender = (resetPage = false) => {
        if (resetPage) currentPage = 1;
        if (renderScheduled) return;
        renderScheduled = true;
        window.requestAnimationFrame(() => {
          renderScheduled = false;
          render();
        });
      };
      const loadDirectory = async (force = false) => {
        if ((!force && directoryLoaded) || directoryLoading) return;
        const endpoint = String(panel?.dataset.memberDirectoryUrl || "");
        if (!endpoint) return;
        directoryLoading = true;
        const hadDirectory = directoryLoaded;
        if (!hadDirectory) {
          body.replaceChildren();
          const loadingRow = document.createElement("tr");
          const loadingCell = document.createElement("td");
          loadingCell.colSpan = 13;
          loadingCell.className = "muted";
          loadingCell.textContent = "正在读取 Linux 网页成员目录…";
          loadingRow.append(loadingCell);
          body.append(loadingRow);
        }
        try {
          const response = await fetch(endpoint, {
            credentials: "same-origin",
            cache: "no-store",
            headers: { Accept: "application/json" },
          });
          const payload = await response.json();
          if (!response.ok) throw new Error(String(payload?.detail || `HTTP ${response.status}`));
          const incoming = payload?.members?.members;
          rawMembers = Array.isArray(incoming) ? incoming : [];
          members = rawMembers.filter((member) => member && typeof member === "object").map((member, index) => {
            const searchable = [
              member.user_id, member.nickname, member.user_name, member.card, member.title,
              member.role, member.level_text, member.qq_level, member.group_level,
              member.activity_count, roleLabel(member),
            ].join(" ").toLocaleLowerCase();
            return { ...member, _index: index, _searchable: searchable };
          });
          directoryLoaded = true;
          refreshMemberSelector();
          refreshMemberReplyOptions();
          scheduleRender(true);
        } catch (_) {
          if (!hadDirectory) {
            body.replaceChildren();
            const errorRow = document.createElement("tr");
            const errorCell = document.createElement("td");
            errorCell.colSpan = 13;
            errorCell.className = "muted";
            errorCell.textContent = "成员目录暂时读取失败，请稍后重新打开成员管理。";
            errorRow.append(errorCell);
            body.append(errorRow);
          }
        } finally {
          directoryLoading = false;
        }
      };
      search?.addEventListener("input", () => scheduleRender(true));
      filter?.addEventListener("change", () => scheduleRender(true));
      sort?.addEventListener("change", () => scheduleRender(true));
      selectorInput?.addEventListener("input", refreshMemberSelector);
      selector?.addEventListener("focus", refreshMemberSelector);
      // Keep the open page converged with Windows joins/leaves, name changes,
      // mute state and message activity without forcing a full page reload.
      window.setInterval(() => {
        if (document.visibilityState === "visible" && directoryLoaded) loadDirectory(true);
      }, 10000);
      const memberReplyOptions = document.querySelector("#group-member-options");
      const refreshMemberReplyOptions = (input) => {
        if (!(memberReplyOptions instanceof HTMLDataListElement)) return;
        const needle = input instanceof HTMLInputElement
          ? input.value.trim().toLocaleLowerCase()
          : "";
        const matched = needle
          ? members.filter((member) => member._searchable.includes(needle))
          : members;
        memberReplyOptions.replaceChildren();
        matched.slice(0, 100).forEach((member) => {
          const option = document.createElement("option");
          option.value = String(member.user_id || "");
          option.label = `${memberName(member)}${member.card ? ` · ${member.card}` : ""}`;
          memberReplyOptions.append(option);
        });
      };
      document.querySelectorAll("input[list='group-member-options']").forEach((input) => {
        if (!(input instanceof HTMLInputElement)) return;
        input.addEventListener("input", () => refreshMemberReplyOptions(input));
        input.addEventListener("focus", () => refreshMemberReplyOptions(input));
      });
      refreshMemberSelector();
      render();
      document.querySelectorAll("[data-group-section-switch='member-management']").forEach((link) => {
        link.addEventListener("click", () => { void loadDirectory(); });
      });
      if (!(panel instanceof HTMLElement) || !panel.hidden) void loadDirectory();
    });

    // Member rows are paged and created after this script starts, so bind
    // through the document instead of attaching a listener to every row.
    document.addEventListener("click", (event) => {
      if (!(event.target instanceof Element)) return;
      const button = event.target.closest("[data-message-view-user]");
      if (!(button instanceof HTMLButtonElement)) return;
      openMemberMessages(button.dataset.messageViewUser);
    });
    return initTableSearch;
  };
  const initTableSearch = initGroupCollectionSearch();

  // Runtime data is read independently from the configuration page.  The
  // browser asks for a version marker first; unchanged heartbeats transfer no
  // member directory or message history and never reload the document.
  const initRuntimeStatus = () => {
    const panel = document.querySelector("[data-runtime-status-url]");
    if (!(panel instanceof HTMLElement)) return;
    const statusUrl = panel.dataset.runtimeStatusUrl || "";
    if (!statusUrl) return;
    const messageTable = panel.querySelector(".message-cache-table");
    const messageBody = messageTable?.querySelector("tbody");
    const messagePager = document.createElement("div");
    messagePager.className = "collection-pager pagination message-cache-pager";
    messagePager.setAttribute("aria-label", "消息记录分页");
    messageTable?.after(messagePager);
    const countNode = panel.querySelector(".runtime-message-count");
    const badge = panel.querySelector("[data-runtime-live-badge]");
    const operationBody = panel.querySelector("[data-runtime-operation-list]");
    const operationCategory = panel.querySelector("[data-operation-category]");
    const operationStatus = panel.querySelector("[data-operation-status]");
    const groupOperationCount = panel.querySelector("[data-group-operation-count]");
    const groupErrorCount = panel.querySelector("[data-group-error-count]");
    const rconOperationBody = document.querySelector("[data-rcon-operation-list]");
    const rconOperationStatus = document.querySelector("[data-rcon-operation-status]");
    const rconErrorBody = document.querySelector("[data-rcon-error-list]");
    const rconErrorStatus = document.querySelector("[data-rcon-error-status]");
    const rconBadge = document.querySelector("[data-rcon-log-live]");
    let version = "";
    let inFlight = false;
    let allMessages = [];
    let messagePage = 1;
    const messagePageSize = 50;
    const typeLabels = {
      face: "表情", image: "图片", record: "语音", audio: "语音", video: "视频",
      file: "文件", forward: "转发", node: "转发", at: "艾特", text: "文字", operation: "群管操作",
    };
    const text = (value, fallback = "-") => {
      const result = value == null ? "" : String(value);
      return result || fallback;
    };
    const appendCell = (row, value, className = "") => {
      const cell = document.createElement("td");
      if (className) cell.className = className;
      cell.textContent = text(value);
      row.append(cell);
    };
    const renderOperations = (operations) => {
      if (!(operationBody instanceof HTMLElement)) return;
      const wanted = operationCategory instanceof HTMLSelectElement ? operationCategory.value : "";
      const records = Array.isArray(operations?.recent) ? operations.recent : [];
      const groupRecords = records.filter((item) => item?.domain !== "rcon");
      const visible = groupRecords.filter((item) => !wanted || String(item?.category || "其他") === wanted);
      if (groupOperationCount instanceof HTMLElement) {
        groupOperationCount.textContent = String(groupRecords.length);
      }
      operationBody.replaceChildren();
      if (!visible.length) {
        const row = document.createElement("tr");
        const cell = document.createElement("td");
        cell.colSpan = 6;
        cell.className = "muted";
        cell.textContent = groupRecords.length ? "没有符合当前功能分类的群管操作。" : "暂无群管操作记录";
        row.append(cell);
        operationBody.append(row);
      } else {
        const fragment = document.createDocumentFragment();
        visible.slice(0, 100).forEach((item) => {
          if (!item || typeof item !== "object") return;
          const row = document.createElement("tr");
          appendCell(row, item.timestamp_text || item.timestamp);
          appendCell(row, item.category || "其他");
          appendCell(row, item.operator_name || item.operator_id);
          appendCell(row, item.action);
          appendCell(row, item.target_name || item.target_id);
          appendCell(row, item.reason, "breakable");
          fragment.append(row);
        });
        operationBody.append(fragment);
      }
      if (operationStatus instanceof HTMLElement) {
        operationStatus.textContent = `已同步 ${groupRecords.length} 条群管操作${wanted ? `；当前：${wanted}` : ""}`;
      }
      operationBody.closest(".table-wrap")?.dispatchEvent(new CustomEvent("joker:table-rows-updated"));
    };
    const renderRconLogs = (operations, errors) => {
      const records = Array.isArray(operations?.recent) ? operations.recent : [];
      const rconRecords = records.filter((item) => item?.domain === "rcon");
      if (rconOperationBody instanceof HTMLElement) {
        rconOperationBody.replaceChildren();
        if (!rconRecords.length) {
          const row = document.createElement("tr");
          const cell = document.createElement("td");
          cell.colSpan = 6;
          cell.className = "muted";
          cell.textContent = "暂无 RCON 或 SteamID 操作记录";
          row.append(cell);
          rconOperationBody.append(row);
        } else {
          const fragment = document.createDocumentFragment();
          rconRecords.slice(0, 100).forEach((item) => {
            if (!item || typeof item !== "object") return;
            const row = document.createElement("tr");
            appendCell(row, item.timestamp_text || item.timestamp);
            appendCell(row, item.category || "RCON");
            appendCell(row, item.operator_name ? `${item.operator_name}${item.qq_id ? ` · QQ ${item.qq_id}` : ""}` : (item.qq_id ? `QQ ${item.qq_id}` : item.operator_id));
            appendCell(row, item.action);
            appendCell(row, item.target_name || item.target_id);
            appendCell(row, item.reason, "breakable");
            fragment.append(row);
          });
          rconOperationBody.append(fragment);
        }
      }
      if (rconOperationStatus instanceof HTMLElement) {
        rconOperationStatus.textContent = `最近同步 ${rconRecords.length} 条 RCON 与 SteamID 操作。`;
      }

      const diagnostics = Array.isArray(errors?.recent) ? errors.recent : [];
      const rconErrors = diagnostics.filter((item) => item?.domain === "rcon");
      const groupErrors = diagnostics.filter((item) => item?.domain !== "rcon");
      if (groupErrorCount instanceof HTMLElement) {
        groupErrorCount.textContent = String(groupErrors.length);
      }
      if (rconErrorBody instanceof HTMLElement) {
        rconErrorBody.replaceChildren();
        if (!rconErrors.length) {
          const row = document.createElement("tr");
          const cell = document.createElement("td");
          cell.colSpan = 6;
          cell.className = "muted";
          cell.textContent = "暂无 RCON 异常诊断";
          row.append(cell);
          rconErrorBody.append(row);
        } else {
          const fragment = document.createDocumentFragment();
          rconErrors.slice(0, 100).forEach((item) => {
            if (!item || typeof item !== "object") return;
            const row = document.createElement("tr");
            appendCell(row, item.timestamp_text || item.timestamp);
            appendCell(row, item.feature);
            appendCell(row, item.operation);
            appendCell(row, item.code);
            appendCell(row, item.message, "breakable");
            appendCell(row, item.count || 1);
            fragment.append(row);
          });
          rconErrorBody.append(fragment);
        }
      }
      if (rconErrorStatus instanceof HTMLElement) {
        rconErrorStatus.textContent = `${rconErrors.length} 条 RCON 异常诊断。`;
      }
      if (rconBadge instanceof HTMLElement) {
        rconBadge.textContent = "已自动同步";
        rconBadge.classList.remove("is-error");
      }
      rconOperationBody?.closest(".table-wrap")?.dispatchEvent(new CustomEvent("joker:table-rows-updated"));
      rconErrorBody?.closest(".table-wrap")?.dispatchEvent(new CustomEvent("joker:table-rows-updated"));
    };
    const renderMessages = (records) => {
      if (!(messageBody instanceof HTMLElement)) return;
      allMessages = Array.isArray(records) ? records : [];
      window.__jokerRuntimeMessages = allMessages;
      document.dispatchEvent(new CustomEvent("joker-message-cache-updated"));
      messagePage = 1;
      renderMessagePage();
    };
    const renderMessagePage = () => {
      if (!(messageBody instanceof HTMLElement)) return;
      const search = messageTable?.previousElementSibling?.querySelector("input[data-message-search]");
      const needle = search instanceof HTMLInputElement ? search.value.trim().toLocaleLowerCase() : "";
      const filtered = needle
        ? allMessages.filter((item) => JSON.stringify(item).toLocaleLowerCase().includes(needle))
        : allMessages;
      const pageCount = Math.max(1, Math.ceil(filtered.length / messagePageSize));
      messagePage = Math.min(Math.max(1, messagePage), pageCount);
      const visible = filtered.slice((messagePage - 1) * messagePageSize, messagePage * messagePageSize);
      messageBody.replaceChildren();
      if (!filtered.length) {
        const row = document.createElement("tr");
        const cell = document.createElement("td");
        cell.colSpan = 7;
        cell.className = "muted";
        cell.textContent = "暂无消息缓存。Windows 开启群消息记录后，新消息会自动出现。";
        row.append(cell);
        messageBody.append(row);
        if (countNode instanceof HTMLElement) countNode.textContent = String(allMessages.length);
        messagePager.replaceChildren();
        return;
      }
      const fragment = document.createDocumentFragment();
      visible.forEach((item) => {
        if (!item || typeof item !== "object") return;
        const row = document.createElement("tr");
        row.dataset.messageUserId = text(item.user_id, "");
        row.dataset.messageTypes = text(item.message_types, "");
        appendCell(row, item.timestamp_text || item.timestamp);
        appendCell(row, item.user_id);
        appendCell(row, item.user_name || item.nickname);
        appendCell(row, item.content || (item.has_image ? "[图片]" : "-"), "breakable");
        const contentCell = row.cells[3];
        appendMessageVisuals(contentCell, item, 4);
        const kinds = String(item.message_types || "").split(",").map((kind) => kind.trim()).filter(Boolean);
        const media = kinds.map((kind) => typeLabels[kind] || kind).join("、") || "文字";
        const counts = [["image", "图片"], ["record", "语音"], ["video", "视频"], ["file", "文件"], ["forward", "转发"]]
          .map(([key, label]) => item[`${key}_count`] ? `${label} ${item[`${key}_count`]}` : "")
          .filter(Boolean);
        appendCell(row, [media, ...counts].join(" · "));
        appendCell(row, item.recalled ? "已撤回" : "正常");
        const recall = item.recalled
          ? `${text(item.recall_reason, "系统撤回")}${item.recalled_at_text ? `\n${item.recalled_at_text}` : ""}`
          : "-";
        appendCell(row, recall, "breakable");
        fragment.append(row);
      });
      messageBody.append(fragment);
      if (countNode instanceof HTMLElement) countNode.textContent = String(allMessages.length);
      messagePager.replaceChildren();
      const summary = document.createElement("span");
      summary.className = "pagination-summary";
      const start = (messagePage - 1) * messagePageSize + 1;
      summary.textContent = `显示 ${start}-${Math.min(start + visible.length - 1, filtered.length)} / 匹配 ${filtered.length} 条`;
      const previous = document.createElement("button");
      previous.type = "button";
      previous.className = "button ghost small";
      previous.textContent = "上一页";
      previous.disabled = messagePage <= 1;
      previous.addEventListener("click", () => { messagePage -= 1; renderMessagePage(); });
      const next = document.createElement("button");
      next.type = "button";
      next.className = "button ghost small";
      next.textContent = "下一页";
      next.disabled = messagePage >= pageCount;
      next.addEventListener("click", () => { messagePage += 1; renderMessagePage(); });
      const page = document.createElement("span");
      page.className = "pagination-summary";
      page.textContent = `${messagePage} / ${pageCount}`;
      messagePager.append(summary, previous, page, next);
      messagePager.hidden = filtered.length <= messagePageSize;
    };
    messageTable?.addEventListener("message-cache-filter", () => {
      messagePage = 1;
      renderMessagePage();
    });
    operationCategory?.addEventListener("change", () => {
      renderOperations(window.__jokerRuntimeOperations || {});
    });
    const poll = async () => {
      if (inFlight || document.visibilityState === "hidden") return;
      inFlight = true;
      try {
        const separator = statusUrl.includes("?") ? "&" : "?";
        const response = await fetch(`${statusUrl}${separator}version=${encodeURIComponent(version)}`, {
          credentials: "same-origin",
          cache: "no-store",
          headers: { Accept: "application/json" },
        });
        if (!response.ok) throw new Error(`HTTP ${response.status}`);
        const payload = await response.json();
        if (payload.version) version = String(payload.version);
        if (!payload.unchanged && payload.runtime) {
          signinPanels.forEach((panel) => refreshSignin(panel));
          renderMessages(payload.runtime.message_cache?.records || []);
          window.__jokerRuntimeOperations = payload.runtime.operations || {};
          renderOperations(window.__jokerRuntimeOperations);
          renderRconLogs(window.__jokerRuntimeOperations, payload.runtime.errors || {});
          if (badge instanceof HTMLElement) {
            badge.textContent = "已自动同步";
            badge.classList.remove("is-error");
          }
        }
      } catch (error) {
        if (badge instanceof HTMLElement) {
          badge.textContent = "同步重试中";
          badge.title = error?.message || "运行数据接口暂时不可用";
          badge.classList.add("is-error");
        }
        if (rconBadge instanceof HTMLElement) {
          rconBadge.textContent = "同步重试中";
          rconBadge.title = error?.message || "运行数据接口暂时不可用";
          rconBadge.classList.add("is-error");
        }
      } finally {
        inFlight = false;
      }
    };
    poll();
    window.setInterval(poll, 5000);
    document.addEventListener("visibilitychange", () => {
      if (document.visibilityState === "visible") poll();
    });
  };
  initRuntimeStatus();

  // Do not reload after a member refresh. A reload used to discard unsaved
  // edits in other feature panels while Windows was still fetching members.

  // A whole-group mute/unmute task has no message body and cannot @ members.
  // Keep that distinction visible before submission so a customer does not
  // accidentally assume an ignored text field will be sent by the Windows bot.
  const refreshTimedTaskForm = (form) => {
    const action = form.querySelector("[data-timed-action]");
    const messageRow = form.querySelector("[data-timed-message]");
    const message = messageRow?.querySelector("textarea[name='message']");
    const messageLabel = form.querySelector("[data-timed-message-label]");
    const messageHelp = form.querySelector("[data-timed-message-help]");
    const atAllRow = form.querySelector("[data-timed-at-all]");
    const atAll = atAllRow?.querySelector("input[name='at_all']");
    const isMessage = action?.value === "message";
    const isMusic = action?.value === "random_music";
    const isHourly = action?.value === "hourly_time";
    const canAtAll = isMessage || isHourly;
    const hasContent = isMessage || isMusic || isHourly;
    if (messageRow) messageRow.hidden = !hasContent;
    // Hourly reports generate their own text; an optional suffix must not
    // prevent the form from being submitted when it is left blank.
    if (message) message.required = isMessage;
    if (message instanceof HTMLTextAreaElement) {
      message.placeholder = isMusic
        ? "可填写歌名或歌手；留空则每次自动随机播放一首"
        : isHourly
          ? "可选，例如：请合理安排时间。"
          : "例如：早上好，今天也请遵守群规。";
    }
    if (messageLabel) messageLabel.textContent = isMusic ? "随机歌名或歌手" : (isHourly ? "报时后缀（可选）" : "播报内容");
    if (messageHelp) messageHelp.textContent = isMusic
      ? "可用逗号、竖线或换行填写多个歌名/歌手；留空也可以保存，执行时只随机播放一首。"
      : isHourly
        ? "机器人会自动生成“现在是 HH:00，整点报时。”，这里的内容会追加到末尾。"
        : "全体禁言/解禁任务不需要填写内容。";
    if (atAllRow) atAllRow.hidden = !canAtAll;
    if (atAll) {
      atAll.disabled = !canAtAll;
      // Do not overwrite a saved value when an administrator only changes a
      // different field. Unsupported task types simply do not submit @all.
    }
  };

  document.querySelectorAll("[data-timed-task-form]").forEach((form) => {
    refreshTimedTaskForm(form);
    const hourly = form.querySelector("[data-hourly-toggle]");
    const cron = form.querySelector("input[name='cron_expr']");
    const runAt = form.querySelector("input[name='run_at']");
    const name = form.querySelector("input[name='name']");
    hourly?.addEventListener("change", () => {
      if (!(cron instanceof HTMLInputElement)) return;
      if (hourly.checked) {
        cron.value = "0 * * * *";
        if (runAt instanceof HTMLInputElement) runAt.value = "";
        if (name instanceof HTMLInputElement && !name.value.trim()) name.value = "整点播报";
      }
    });
    runAt?.addEventListener("change", () => {
      if (!(runAt instanceof HTMLInputElement) || !runAt.value) return;
      if (cron instanceof HTMLInputElement) cron.value = "";
      if (hourly instanceof HTMLInputElement) hourly.checked = false;
      if (name instanceof HTMLInputElement && !name.value.trim()) name.value = "一次性播报";
    });
    form.addEventListener("reset", () => {
      // HTMLFormElement.reset() restores the action select synchronously, but
      // it does not rerun the visibility/required rules above.
      window.setTimeout(() => refreshTimedTaskForm(form), 0);
    });
    form.querySelector("[data-timed-action]")?.addEventListener("change", () => {
      refreshTimedTaskForm(form);
    });
  });

  // Timed-task editing used to open an absolutely positioned panel inside a
  // task row.  On wide pages that panel overlapped unrelated tasks and the
  // footer.  Keep edits in a focused modal instead.
  const timedTaskEditors = Array.from(document.querySelectorAll("[data-timed-task-editor]"));
  const timedTaskEditorOpeners = Array.from(document.querySelectorAll("[data-timed-task-editor-open]"));
  const findTimedTaskEditor = (taskId) => timedTaskEditors.find(
    (item) => item.getAttribute("data-timed-task-editor") === taskId,
  );
  const findTimedTaskEditorOpener = (taskId) => timedTaskEditorOpeners.find(
    (item) => item.getAttribute("data-timed-task-editor-open") === taskId,
  );
  const closeTimedTaskEditor = (editor, opener = null) => {
    if (!(editor instanceof HTMLElement)) return;
    editor.hidden = true;
    if (opener instanceof HTMLElement) opener.focus();
  };
  timedTaskEditorOpeners.forEach((button) => {
    button.addEventListener("click", () => {
      const taskId = button.getAttribute("data-timed-task-editor-open") || "";
      const editor = findTimedTaskEditor(taskId);
      if (!(editor instanceof HTMLElement)) return;
      timedTaskEditors.forEach((item) => { if (item !== editor) item.hidden = true; });
      editor.hidden = false;
      window.setTimeout(() => editor.querySelector(".timed-task-modal-dialog")?.focus(), 0);
    });
  });
  document.querySelectorAll("[data-timed-task-editor-close]").forEach((button) => {
    button.addEventListener("click", () => {
      const editor = button.closest("[data-timed-task-editor]");
      const taskId = editor?.getAttribute("data-timed-task-editor") || "";
      const opener = findTimedTaskEditorOpener(taskId);
      closeTimedTaskEditor(editor, opener);
    });
  });
  document.addEventListener("keydown", (event) => {
    if (event.key !== "Escape") return;
    const editor = timedTaskEditors.find((item) => !item.hidden);
    if (!editor) return;
    const taskId = editor.getAttribute("data-timed-task-editor") || "";
    closeTimedTaskEditor(editor, findTimedTaskEditorOpener(taskId));
  });

  // Preview reply images only in the browser before a form is sent.  The
  // selected file is still validated and re-encoded by Linux; object URLs are
  // never persisted in a rule or synchronized to Windows.
  document.querySelectorAll("[data-reply-form]").forEach((replyForm) => {
    if (!(replyForm instanceof HTMLFormElement)) return;
    const imageInput = replyForm.querySelector("[data-reply-images]");
    const preview = replyForm.querySelector("[data-reply-image-preview]");
    const submitButton = replyForm.querySelector("[data-reply-submit]");
    const defaultSubmitLabel = submitButton instanceof HTMLButtonElement
      ? (submitButton.textContent || "保存本条")
      : "保存本条";
    let previewUrls = [];
    const clearPreview = () => {
      previewUrls.forEach((url) => URL.revokeObjectURL(url));
      previewUrls = [];
      if (preview instanceof HTMLElement) preview.replaceChildren();
    };
    if (imageInput instanceof HTMLInputElement && preview instanceof HTMLElement) {
      imageInput.addEventListener("change", () => {
        clearPreview();
        const selectedFiles = Array.from(imageInput.files || []);
        if (selectedFiles.length > 20) {
          imageInput.setCustomValidity("每条自动回复最多上传 20 张图片，请重新选择。");
          imageInput.reportValidity();
        } else {
          imageInput.setCustomValidity("");
        }
        selectedFiles.slice(0, 20).forEach((file) => {
          const row = document.createElement("div");
          row.className = "reply-image-preview-item";
          const image = document.createElement("img");
          image.alt = "已选择的回复图片预览";
          const name = document.createElement("span");
          name.textContent = `${file.name} · ${Math.max(1, Math.ceil(file.size / 1024))} KiB`;
          if (file.type.startsWith("image/")) {
            const objectUrl = URL.createObjectURL(file);
            previewUrls.push(objectUrl);
            image.src = objectUrl;
          }
          row.append(image, name);
          preview.append(row);
        });
      });
      replyForm.addEventListener("reset", clearPreview);
      window.addEventListener("pagehide", clearPreview, { once: true });
    }
    replyForm.addEventListener("reset", () => {
      if (imageInput instanceof HTMLInputElement) imageInput.setCustomValidity("");
      if (submitButton instanceof HTMLButtonElement) {
        submitButton.textContent = defaultSubmitLabel;
      }
    });
  });

  document.querySelectorAll(".ai-reply-panel").forEach((panel) => {
    const picker = panel.querySelector("[data-ai-api-preset]");
    const button = panel.querySelector("[data-ai-apply-preset]");
    if (!picker || !button) return;
    button.addEventListener("click", () => {
      const option = picker.selectedOptions[0];
      if (!option?.dataset.apiType || !option.dataset.apiUrl) return;
      const type = panel.querySelector('[name="api_type"]');
      const url = panel.querySelector('[name="base_url"]');
      if (type) { type.value = option.dataset.apiType; type.dispatchEvent(new Event("change", { bubbles: true })); }
      if (url) { url.value = option.dataset.apiUrl; url.dispatchEvent(new Event("input", { bubbles: true })); }
    });
  });

  const dashboardSync = document.querySelector("[data-dashboard-sync-url]");
  if (dashboardSync instanceof HTMLElement && dashboardSync.dataset.dashboardSyncUrl) {
    const statusUrl = dashboardSync.dataset.dashboardSyncUrl;
    const refreshButton = dashboardSync.querySelector("[data-dashboard-sync-refresh]");
    const feedback = dashboardSync.querySelector("[data-dashboard-sync-feedback]");
    const attention = dashboardSync.querySelector("[data-dashboard-sync-attention]");
    const attentionList = dashboardSync.querySelector("[data-dashboard-sync-attention-list]");
    const groupNodes = new Map();
    const groupNames = new Map();
    document.querySelectorAll("[data-dashboard-group]").forEach((node) => {
      const id = node.dataset.dashboardGroup;
      if (!groupNodes.has(id)) groupNodes.set(id, []);
      groupNodes.get(id).push(node);
      const name = node.querySelector("h2, .sidebar-group-id");
      if (name) groupNames.set(id, name.textContent.trim());
    });
    let timer = 0;
    let stopped = false;
    let active = false;
    let interval = 2000;
    let controller;
    const needsAttention = (sync) => Boolean(sync.pending || sync.refresh_requested ||
      sync.refresh_stalled || !sync.online || ["error", "unavailable", "protected", "partial"].includes(sync.status));
    const schedule = () => {
      window.clearTimeout(timer);
      if (!stopped) timer = window.setTimeout(() => poll(), interval);
    };
    const poll = async (manual = false) => {
      if (stopped || active) return;
      if (document.hidden && !manual) return schedule();
      window.clearTimeout(timer);
      active = true;
      controller = new AbortController();
      const deadline = window.setTimeout(() => controller.abort(), 8000);
      if (refreshButton instanceof HTMLButtonElement) refreshButton.disabled = true;
      try {
        const response = await fetch(statusUrl, {
          credentials: "same-origin", cache: "no-store", redirect: "error",
          headers: { Accept: "application/json" }, signal: controller.signal,
        });
        if (!response.ok) throw new Error("status_unavailable");
        const payload = await response.json();
        if (!Array.isArray(payload.groups) || !payload.summary) throw new Error("invalid_status");
        const rows = document.createDocumentFragment();
        payload.groups.forEach((item) => {
          const id = String(item.group_id || "");
          if (!/^\d{5,20}$/.test(id)) return;
          const sync = item.sync || {};
          const error = sync.refresh_stalled || ["error", "unavailable", "protected", "partial"].includes(sync.status);
          const sidebarClass = error ? "is-error" : sync.pending ? "is-pending" :
            sync.refresh_requested ? "is-refresh" : sync.online ? "is-online" : "is-offline";
          (groupNodes.get(id) || []).forEach((node) => {
            node.querySelectorAll("[data-dashboard-group-badge]").forEach((badge) => {
              badge.textContent = String(sync.badge || "尚未连通");
              badge.title = String(sync.detail || sync.display_text || "");
              if (badge.classList.contains("sidebar-sync")) {
                badge.className = `sidebar-sync ${sidebarClass}`;
              } else {
                badge.classList.toggle("active", Boolean(sync.online) && !error);
                badge.classList.toggle("expired", !sync.online || Boolean(error));
              }
            });
            const pending = node.querySelector("[data-dashboard-group-pending]");
            if (pending) pending.hidden = !sync.pending;
          });
          if (!needsAttention(sync)) return;
          const row = document.createElement("a");
          row.className = "sync-summary-row";
          row.href = `/user/groups/${id}`;
          const name = document.createElement("span");
          name.className = "sync-summary-group";
          name.textContent = groupNames.get(id) || `群 ${id}`;
          const number = document.createElement("small");
          number.textContent = `QQ ${id}`;
          name.append(number);
          const detail = document.createElement("span");
          detail.className = "sync-summary-text";
          detail.textContent = String(sync.display_text || sync.text || sync.badge || "尚未连通");
          detail.title = String(sync.detail || "");
          const open = document.createElement("span");
          open.className = "sync-summary-open";
          open.textContent = "查看配置 →";
          row.append(name, detail, open);
          rows.append(row);
        });
        if (attentionList) attentionList.replaceChildren(rows);
        const summary = payload.summary;
        dashboardSync.querySelectorAll("[data-dashboard-sync-count]").forEach((node) => {
          const key = node.dataset.dashboardSyncCount;
          const value = key === "issues" ? (summary.errors || summary.offline) : summary[key];
          node.textContent = String(Math.max(0, Number(value) || 0));
        });
        const issues = dashboardSync.querySelector("[data-dashboard-sync-issues]");
        if (issues) {
          issues.classList.toggle("is-error", Boolean(summary.errors));
          issues.classList.toggle("is-offline", !summary.errors);
          const label = issues.querySelector("[data-dashboard-sync-issues-label]");
          if (label) label.textContent = summary.errors ? "需要重试" : "电脑离线";
        }
        if (attention) attention.hidden = !summary.attention;
        if (feedback) {
          feedback.hidden = true;
          feedback.textContent = "";
        }
        interval = summary.pending || summary.refresh ? 2000 : 30000;
      } catch (_) {
        if (!stopped && feedback) {
          feedback.textContent = "状态刷新暂未完成，保留上次结果，稍后自动重试。";
          feedback.hidden = false;
        }
        interval = 15000;
      } finally {
        window.clearTimeout(deadline);
        active = false;
        if (refreshButton instanceof HTMLButtonElement) refreshButton.disabled = false;
        schedule();
      }
    };
    if (refreshButton) refreshButton.addEventListener("click", () => poll(true));
    document.addEventListener("visibilitychange", () => {
      if (!document.hidden && !stopped) poll();
    });
    window.addEventListener("pagehide", () => {
      stopped = true;
      window.clearTimeout(timer);
      if (controller) controller.abort();
    });
    window.addEventListener("pageshow", (event) => {
      if (event.persisted) { stopped = false; poll(); }
    });
    timer = window.setTimeout(() => poll(), 1000);
  }

  // The root-owned updater may restart joker-web while this page is open.
  // Poll only the administrator-scoped status endpoint, ignore the short
  // connection gap during restart, and stop once the worker reaches a final
  // state.  No update authorization or package contents are exposed here.
  const updateMonitor = document.querySelector("[data-update-monitor]");
  if (updateMonitor instanceof HTMLElement && updateMonitor.dataset.monitorActive === "1") {
    const statusUrl = updateMonitor.dataset.statusUrl || "/admin/update/status";
    const stateNodes = document.querySelectorAll("[data-update-state]");
    const messageNode = document.querySelector("[data-update-message]");
    const timeNode = document.querySelector("[data-update-time]");
    const packageNode = document.querySelector("[data-update-package]");
    const packageVersionNode = document.querySelector("[data-update-release-version]");
    const installedVersionNodes = document.querySelectorAll("[data-installed-release-version]");
    const installedPackageNode = document.querySelector("[data-installed-release-package]");
    const installedTimeNode = document.querySelector("[data-installed-release-time]");
    const installedDetailNode = document.querySelector("[data-installed-release-detail]");
    let stopped = false;
    let timer = 0;
    const schedule = () => {
      if (!stopped) timer = window.setTimeout(poll, 4000);
    };
    const poll = async () => {
      if (stopped) return;
      try {
        const response = await fetch(statusUrl, {
          credentials: "same-origin",
          cache: "no-store",
          redirect: "error",
          headers: { "Accept": "application/json" },
        });
        if (!response.ok) return schedule();
        const payload = await response.json();
        const state = typeof payload.state === "string" ? payload.state.slice(0, 32) : "unknown";
        const message = typeof payload.message === "string" ? payload.message.slice(0, 300) : "";
        const updatedAt = typeof payload.updated_at === "string" ? payload.updated_at.slice(0, 64) : "";
        const packageName = typeof payload.package === "string" ? payload.package.slice(0, 160) : "";
        const packageVersion = typeof payload.release_version === "string" ? payload.release_version.slice(0, 64) : "";
        const installedRelease = payload.installed_release && typeof payload.installed_release === "object" ? payload.installed_release : {};
        const installedVersion = typeof installedRelease.version === "string" ? installedRelease.version.slice(0, 64) : "未记录";
        const installedPackage = typeof installedRelease.package === "string" ? installedRelease.package.slice(0, 160) : "";
        const installedAt = typeof installedRelease.installed_at === "string" ? installedRelease.installed_at.slice(0, 64) : "";
        const installedDetail = typeof installedRelease.message === "string" ? installedRelease.message.slice(0, 180) : "";
        stateNodes.forEach((node) => { node.textContent = state; });
        if (messageNode) messageNode.textContent = message;
        if (timeNode) timeNode.textContent = updatedAt || "暂无";
        if (packageNode) packageNode.textContent = packageName || "暂无";
        if (packageVersionNode) packageVersionNode.textContent = packageVersion || "等待服务器验证";
        installedVersionNodes.forEach((node) => { node.textContent = installedVersion; });
        if (installedPackageNode) installedPackageNode.textContent = installedPackage || "未记录";
        if (installedTimeNode) installedTimeNode.textContent = installedAt || "未记录";
        if (installedDetailNode) installedDetailNode.textContent = installedDetail;
        if (["success", "failed", "idle"].includes(state)) {
          document.querySelectorAll("form[action$='/update'] button[type='submit']").forEach((button) => {
            button.disabled = false;
            button.textContent = "上传并排队更新";
          });
          document.querySelector("[data-update-pending]")?.remove();
          document.querySelector("[data-update-retry]")?.removeAttribute("hidden");
          stopped = true;
          return;
        }
      } catch (_) {
        // A service restart or a transient proxy error is expected here.
      }
      schedule();
    };
    schedule();
    window.addEventListener("pagehide", () => {
      stopped = true;
      window.clearTimeout(timer);
    }, { once: true });
  }
})();
