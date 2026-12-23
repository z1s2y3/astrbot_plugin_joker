(() => {
  "use strict";
  document.querySelectorAll("[data-bunker-calculator]").forEach((panel) => {
    const form = panel.querySelector("form");
    const result = panel.querySelector("[data-bunker-result]");
    const clearRows = () => panel.querySelectorAll("[data-bunker-a], [data-bunker-b]").forEach((input) => { input.removeAttribute("data-active"); });
    form.addEventListener("reset", () => { result.hidden = true; clearRows(); });
    form.addEventListener("submit", async (event) => {
      event.preventDefault();
      if (form.dataset.calculating) return;
      form.dataset.calculating = "1";
      const button = form.querySelector("button[type=submit]"); button.disabled = true;
      const controller = new AbortController(); const timer = setTimeout(() => controller.abort(), 10000);
      result.hidden = false; result.textContent = "正在计算…"; clearRows();
      try {
        const data = new FormData(form);
        data.set("rows", JSON.stringify([...panel.querySelectorAll("[data-bunker-a]")].map((input) => ({ a: input.value, b: panel.querySelector(`[data-bunker-b="${input.dataset.bunkerA}"]`).value }))));
        const response = await fetch(panel.dataset.endpoint, { method: "POST", body: data, credentials: "same-origin", redirect: "error", headers: { Accept: "application/json" }, signal: controller.signal });
        const payload = await response.json();
        if (!response.ok) throw new Error(payload.detail || "计算未完成，请检查填写内容。");
        if (!payload.solved) { result.textContent = payload.detail; return; }
        const on = payload.enabled_rows.join("、") || "无"; const off = payload.disabled_rows.join("、") || "无";
        result.replaceChildren();
        const heading = document.createElement("strong"); heading.textContent = `开启第 ${on} 行；关闭第 ${off} 行。`; result.append(heading);
        const output = document.createElement("p"); output.textContent = `最终结果：A = ${payload.target_a}，B = ${payload.target_b}`; result.append(output);
        payload.enabled_rows.forEach((index) => panel.querySelectorAll(`[data-bunker-a="${index}"], [data-bunker-b="${index}"]`).forEach((input) => { input.dataset.active = "1"; }));
        if (payload.steps.length) {
          const steps = document.createElement("p"); steps.textContent = `初始 ${payload.initial} → ` + payload.steps.map((step) => `第${step.row}行 A=${step.a} B=${step.b}`).join(" → "); result.append(steps);
        }
      } catch (error) { result.textContent = error.name === "AbortError" ? "计算请求超时，请重试。" : error.message; }
      finally { clearTimeout(timer); delete form.dataset.calculating; button.disabled = false; }
    });
  });
})();
