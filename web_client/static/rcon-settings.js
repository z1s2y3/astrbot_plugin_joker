(() => {
  "use strict";
  const editor = document.querySelector("[data-rcon-editor]");
  if (!editor) return;
  const form = editor.closest("form");
  const list = editor.querySelector("[data-rcon-list]");
  const addButton = editor.querySelector("[data-rcon-add]");
  const targets = [...editor.querySelectorAll("[data-rcon-target]")];
  const defaultTarget = form.elements.namedItem("default_connection");
  const rowId = (row) => row.querySelector('[name="connection_id"]').value;
  const rowName = (row) => row.querySelector("[data-connection-name]").value.trim() || "新连接";

  const updateSummaries = () => {
    for (const row of list.children) {
      const ip = row.querySelector("[data-connection-ip]").value.trim();
      const port = row.querySelector("[data-connection-port]").value.trim();
      const protocol = row.querySelector("[data-connection-https]").checked ? "https" : "http";
      row.querySelector("[data-connection-title]").textContent = rowName(row);
      row.querySelector("[data-connection-address]").textContent = ip && port ? `${protocol}://${ip}:${port}` : "待配置";
      row.querySelector("[data-connection-default]").hidden = defaultTarget.value !== rowId(row);
    }
  };

  const updateTargets = () => {
    const rows = [...list.children];
    editor.querySelector("[data-rcon-count]").textContent = rows.length;
    editor.querySelector("[data-rcon-routing]").hidden = rows.length < 2;
    defaultTarget.required = !!rows.length;
    for (const select of targets) {
      const selected = select.value;
      select.replaceChildren();
      if (select !== defaultTarget) select.add(new Option("使用默认连接", ""));
      for (const row of rows) select.add(new Option(rowName(row), rowId(row)));
      if (rows.some((row) => rowId(row) === selected)) select.value = selected;
    }
    updateSummaries();
  };

  const initRow = (row) => {
    const output = row.querySelector("[data-rcon-result]");
    const test = row.querySelector("[data-rcon-test]");
    let revision = 0;
    row.addEventListener("input", (event) => {
      if (event.target.matches("[data-connection-name]")) {
        updateTargets();
        return;
      }
      updateSummaries();
      revision++;
      if (output.textContent) output.textContent = "连接已更改，请重新测试。";
    });
    row.querySelector("[data-rcon-remove]").addEventListener("click", () => {
      if (list.children.length === 1 && form.elements.namedItem("enabled").checked) {
        output.textContent = "请先关闭本群 RCON 通联，或添加其他连接并设为默认。";
        return;
      }
      const assigned = targets.find((select) => select.value === rowId(row));
      if (assigned && list.children.length > 1) {
        output.textContent = "此连接正在使用，请先在下方更改对应的连接。";
        assigned.focus();
        return;
      }
      if (!window.confirm(`移除「${rowName(row)}」？保存后生效。`)) return;
      row.remove();
      updateTargets();
      addButton.focus();
    });
    test.addEventListener("click", async () => {
      const current = revision;
      const body = new FormData();
      body.set("csrf_token", form.elements.namedItem("csrf_token").value);
      body.set("rcon_editor", "1");
      body.set("test_connection", "1");
      for (const input of row.querySelectorAll("input[name]")) {
        if (input.type !== "checkbox" || input.checked) body.append(input.name, input.value);
      }
      test.disabled = true;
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
        test.disabled = false;
      }
    });
  };

  defaultTarget.addEventListener("change", updateSummaries);
  addButton.addEventListener("click", () => {
    const row = editor.querySelector("[data-rcon-template]").content.firstElementChild.cloneNode(true);
    const id = Array.from(crypto.getRandomValues(new Uint8Array(12)), (byte) =>
      byte.toString(16).padStart(2, "0")
    ).join("");
    row.querySelector('[name="connection_id"]').value = id;
    for (const input of row.querySelectorAll("input[name^='connection.']")) {
      input.name = input.name.replace("connection.new.", `connection.${id}.`);
    }
    const name = row.querySelector("[data-connection-name]");
    if (!list.children.length) name.value = "主服务器";
    list.append(row);
    initRow(row);
    updateTargets();
    name.focus();
    name.select();
  });
  for (const row of list.children) initRow(row);
  updateSummaries();
})();
