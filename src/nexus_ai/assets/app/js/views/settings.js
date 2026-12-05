/* 设置：按 schema 自动生成表单。 */

import { api } from "../api.js";
import { confirmSheet, el, icon, openSheet, toast } from "../ui.js";

const SECRET_HINT = /(api_key|token|secret|password)/i;
const TEXTAREA_KEYS = /(persona|prompt|template)/i;

/* 模型服务（Provider）：类型与经典界面下拉保持一致 */
const PROVIDER_TYPES = [
  ["openai_compatible", "OpenAI 兼容接口"],
  ["ollama", "Ollama 本地服务"],
  ["custom", "自定义"],
];
const PROVIDER_TYPE_LABEL = Object.fromEntries(PROVIDER_TYPES);

export async function renderSettings(root) {
  root.innerHTML = "";
  const page = el("div", { class: "settings" });
  const nav = el("aside", { class: "settings__nav" });
  const main = el("div", { class: "settings__main" });
  const scroll = el("div", { class: "settings__scroll" });
  const savebar = el("div", { class: "savebar" });
  const top = el("div", { class: "settings__head" }, [
    el("div", { class: "page__eyebrow", text: "PREFERENCES" }),
    el("h1", { html: "偏好<em>设置</em>" }),
    el("p", { class: "page__sub", text: "对话、记忆、语音与联网——都在这里调。" }),
  ]);
  main.append(top, scroll, savebar);
  page.append(nav, main);
  root.append(page);

  /* 检查更新：固定在设置页顶部，不参与 schema 自动表单。 */
  const updateVersion = el("strong", { text: "—" });
  const updateMessage = el("div", {
    class: "update-card__message",
    text: "从 GitHub Releases 获取最新版本。",
  });
  const updateButton = el("button", {
    class: "btn btn--ghost btn--sm",
    html: `${icon("refresh")}<span>检查更新</span>`,
  });
  const updateDownload = el("button", {
    class: "btn btn--primary btn--sm update-card__download",
    text: "下载更新",
  });
  updateDownload.hidden = true;
  const updateCard = el("div", { class: "update-card" }, [
    el("div", { class: "update-card__main" }, [
      el("div", { class: "update-card__title", text: "ZF AI 更新" }),
      el("div", { class: "update-card__meta" }, [
        el("span", { text: "当前版本 " }),
        updateVersion,
      ]),
      updateMessage,
    ]),
    el("div", { class: "update-card__actions" }, [updateDownload, updateButton]),
  ]);
  main.insertBefore(updateCard, scroll);

  let latest = null;
  updateButton.addEventListener("click", async () => {
    if (updateButton.disabled) return;
    updateButton.disabled = true;
    updateButton.innerHTML = `${icon("refresh")}<span>检查中…</span>`;
    updateMessage.textContent = "正在连接 GitHub…";
    updateDownload.hidden = true;
    try {
      const data = await api.checkUpdate();
      latest = data;
      if (data.error) {
        updateMessage.textContent = data.error;
      } else if (data.has_update) {
        updateMessage.textContent = `发现新版本 v${data.latest}${data.published_at ? `（${data.published_at.slice(0, 10)} 发布）` : ""}`;
        updateDownload.hidden = false;
        updateDownload.textContent = `下载 v${data.latest}`;
      } else {
        updateMessage.textContent = `已是最新版本${data.latest ? `（远端 v${data.latest}）` : ""}。`;
      }
    } catch (error) {
      updateMessage.textContent = error.network
        ? `${error.message}。确认 ZF AI 桌面端还开着，然后可以点右侧按钮直接在浏览器打开发布页。`
        : `检查失败：${error.message}`;
      // 走不动接口也要留一条人工出路：直接打开发布页
      latest = { url: "https://github.com/zfsn114514/ZF-AI/releases" };
      updateDownload.hidden = false;
      updateDownload.textContent = "打开发布页";
    } finally {
      updateButton.disabled = false;
      updateButton.innerHTML = `${icon("refresh")}<span>检查更新</span>`;
    }
  });

  updateDownload.addEventListener("click", async () => {
    if (!latest) return;
    const url = latest.download_url || latest.url;
    if (!url) return;
    try {
      await api.openUpdate(url);
    } catch (error) {
      // 后端连不上时 POST 也会失败，这时让浏览器自己开，至少还能手动下载
      try { window.open(url, "_blank", "noopener"); } catch (_) {}
      toast(`后端没能打开浏览器，已尝试直接打开发布页：${url}`, "error", 6000);
    }
  });

  api.meta().then((data) => {
    updateVersion.textContent = data.app?.version || "0.5.0";
  }).catch(() => {
    updateVersion.textContent = "0.5.0";
  });

  nav.append(el("h2", { text: "设置" }));

  let values = {};
  let schema = [];
  let groups = [];
  const dirty = new Map();
  let activeGroup = "";
  let providerListEl = null;
  let saving = false;

  const note = el("span", { class: "savebar__note", text: "当前没有未保存的改动" });
  const resetBtn = el("button", { class: "btn btn--ghost btn--sm", text: "放弃修改" });
  const saveBtn = el("button", { class: "btn btn--primary btn--sm", html: `${icon("check")}<span>保存</span>` });
  resetBtn.disabled = true;
  saveBtn.disabled = true;
  savebar.append(note, el("span", { class: "grow" }), resetBtn, saveBtn);

  function setDirty(key, value) {
    if (String(values[key]) === String(value)) dirty.delete(key);
    else dirty.set(key, value);
    const count = dirty.size;
    note.textContent = count ? `${count} 项修改未保存` : "当前没有未保存的改动";
    note.classList.toggle("is-dirty", count > 0);
    saveBtn.disabled = count === 0 || saving;
    resetBtn.disabled = count === 0;
  }

  function fieldOf(key) {
    return schema.find((f) => f.key === key) || { key, label: key, type: "str", description: "" };
  }

  function control(key, value) {
    const meta = fieldOf(key);
    const type = String(meta.type || "str");
    const current = dirty.has(key) ? dirty.get(key) : value;

    if (type === "bool" || typeof meta.default === "boolean") {
      const sw = el("button", {
        class: `switch${current ? " is-on" : ""}`,
        role: "switch",
        "aria-checked": current ? "true" : "false",
        onclick: () => {
          const next = !sw.classList.contains("is-on");
          sw.classList.toggle("is-on", next);
          sw.setAttribute("aria-checked", next ? "true" : "false");
          setDirty(key, next);
        },
      });
      return sw;
    }

    if (Array.isArray(meta.choices) && meta.choices.length) {
      const select = el("select", { class: "select" });
      const labels = meta.choice_labels || {};
      for (const choice of meta.choices) {
        select.append(el("option", {
          value: String(choice),
          text: labels[String(choice)] || String(choice),
          selected: String(choice) === String(current),
        }));
      }
      select.addEventListener("change", () => {
        const raw = select.value;
        const asNumber = type === "int" || type === "float" || typeof meta.default === "number";
        setDirty(key, asNumber ? Number(raw) : raw);
      });
      return select;
    }

    if (type === "int" || type === "float" || typeof meta.default === "number") {
      const input = el("input", {
        class: "input",
        type: "number",
        value: current ?? "",
        step: type === "int" ? "1" : "0.1",
        min: meta.minimum ?? undefined,
        max: meta.maximum ?? undefined,
      });
      input.addEventListener("change", () => {
        setDirty(key, type === "int" ? Number.parseInt(input.value, 10) : Number(input.value));
      });
      return input;
    }

    if (TEXTAREA_KEYS.test(key)) {
      const area = el("textarea", { class: "textarea", style: "min-height:80px" });
      area.value = current ?? "";
      area.addEventListener("input", () => setDirty(key, area.value));
      return area;
    }

    const input = el("input", {
      class: "input",
      type: SECRET_HINT.test(key) ? "password" : "text",
      value: current ?? "",
      placeholder: meta.default ? String(meta.default) : "",
    });
    input.addEventListener("input", () => setDirty(key, input.value));
    return input;
  }

  function renderGroup(key) {
    activeGroup = key;
    nav.querySelectorAll("button").forEach((b) => b.classList.toggle("is-active", b.dataset.group === key));
    scroll.innerHTML = "";
    const group = groups.find((g) => g.key === key) || groups[0];
    if (!group) return;
    const section = el("div", { class: "settings__section" });
    if (group.key === "providers") {
      renderProviderSection(section, group);
    } else {
      section.append(el("div", { class: "settings__section-title", text: group.label }));
      for (const itemKey of group.keys) {
        const meta = fieldOf(itemKey);
        const row = el("div", { class: "set-row" }, [
          el("div", { class: "set-row__text" }, [
            el("div", { class: "set-row__label", text: meta.label || itemKey }),
            el("div", { class: "set-row__desc", text: meta.description || "" }),
            meta.requires_restart ? el("div", { class: "set-row__desc", style: "color:var(--peach)", text: "修改后需重启应用" }) : null,
          ]),
          el("div", { class: "set-row__control" }, [control(itemKey, values[itemKey])]),
        ]);
        section.append(row);
      }
    }
    scroll.append(section);
    scroll.scrollTop = 0;
  }

  /* ---------------- 模型服务（Provider 管理） ---------------- */

  function renderProviderSection(section, group) {
    section.append(el("div", { class: "settings__section-title", text: "模型服务" }));
    section.append(
      el("div", { class: "set-row" }, [
        el("div", { class: "set-row__text" }, [
          el("div", { class: "set-row__label", text: "聊天、日记与语音共用这里的模型服务" }),
          el("div", {
            class: "set-row__desc",
            text: "本机 Ollama / LM Studio 启动后能被自动发现；也可以添加任意 OpenAI 兼容的云端 API（地址写到 /v1）。",
          }),
        ]),
        el("div", { class: "set-row__control" }, [
          el("button", {
            class: "btn btn--primary btn--sm",
            html: `${icon("plus")}<span>新建</span>`,
            onclick: () => openProviderEditor(null),
          }),
        ]),
      ]),
    );

    providerListEl = el("div", { class: "provider-list" });
    section.append(providerListEl);

    /* 原有的「默认 Provider」设置项保留在面板底部 */
    for (const itemKey of group.keys) {
      const meta = fieldOf(itemKey);
      section.append(
        el("div", { class: "set-row" }, [
          el("div", { class: "set-row__text" }, [
            el("div", { class: "set-row__label", text: meta.label || itemKey }),
            el("div", { class: "set-row__desc", text: meta.description || "" }),
          ]),
          el("div", { class: "set-row__control" }, [control(itemKey, values[itemKey])]),
        ]),
      );
    }

    loadProviderList(providerListEl);
  }

  async function loadProviderList(container) {
    if (!container) return;
    container.replaceChildren(el("div", { class: "skeleton", style: "height:64px;margin-bottom:10px" }));
    try {
      const data = await api.providers();
      const items = data.providers || [];
      container.innerHTML = "";
      if (!items.length) {
        container.append(
          el("div", { class: "provider-empty" }, [
            el("div", { class: "muted", text: "还没有模型服务。点右上「新建」，或先启动本机 Ollama / LM Studio。" }),
          ]),
        );
        return;
      }
      for (const item of items) container.append(providerRow(item, container));
    } catch (error) {
      container.innerHTML = "";
      container.append(el("div", { class: "muted", text: `加载失败：${error.message}` }));
    }
  }

  function providerRow(provider, container) {
    const switchBtn = el("button", {
      class: `switch${provider.enabled ? " is-on" : ""}`,
      role: "switch",
      "aria-checked": provider.enabled ? "true" : "false",
      title: provider.enabled ? "点击停用" : "点击启用",
      onclick: async () => {
        const next = !switchBtn.classList.contains("is-on");
        switchBtn.disabled = true;
        try {
          await api.saveProvider({
            id: provider.id,
            name: provider.name,
            type: provider.type,
            base_url: provider.base_url,
            model_id: provider.model_id,
            enabled: next,
          });
          toast(next ? "已启用这条模型服务" : "已停用这条模型服务");
          loadProviderList(container);
        } catch (error) {
          toast(`切换失败：${error.message}`, "error", 5000);
          switchBtn.disabled = false;
        }
      },
    });

    const editBtn = el("button", {
      class: "btn btn--ghost btn--sm provider-row__icon",
      html: icon("edit"),
      "aria-label": "编辑",
      title: "编辑",
      onclick: () => openProviderEditor(provider),
    });

    const delBtn = el("button", {
      class: "btn btn--ghost btn--sm provider-row__icon",
      html: icon("trash"),
      "aria-label": "删除",
      title: "删除",
      onclick: async () => {
        const ok = await confirmSheet({
          title: "删除模型服务",
          message: `确定删除「${provider.name}」吗？绑定到它的角色会回退到默认模型。`,
          confirmText: "删除",
          danger: true,
        });
        if (!ok) return;
        try {
          await api.deleteProvider(provider.id);
          toast("已删除");
          loadProviderList(container);
        } catch (error) {
          toast(`删除失败：${error.message}`, "error", 5000);
        }
      },
    });

    return el("div", { class: "set-row provider-row" }, [
      el("div", { class: "set-row__text" }, [
        el("div", { class: "provider-row__title" }, [
          el("span", { class: "set-row__label", text: provider.name || "未命名" }),
          el("span", { class: "chip", text: PROVIDER_TYPE_LABEL[provider.type] || provider.type }),
          provider.enabled
            ? el("span", { class: "chip chip--mint" }, [el("span", { class: "chip__dot" }), "启用中"])
            : el("span", { class: "chip", text: "已停用" }),
          provider.has_key ? el("span", { class: "chip", text: "已存 Key" }) : null,
        ]),
        el("div", {
          class: "set-row__desc provider-row__desc",
          text: `${provider.base_url || "（未填地址）"}${provider.model_id ? ` · ${provider.model_id}` : " · 未选模型"}`,
        }),
      ]),
      el("div", { class: "set-row__control provider-row__actions" }, [switchBtn, editBtn, delBtn]),
    ]);
  }

  function openProviderEditor(provider) {
    const isNew = !provider;
    const nameInput = el("input", {
      class: "input",
      value: provider?.name || "",
      placeholder: "例如：本机 Ollama / DeepSeek",
    });
    const typeSelect = el("select", { class: "select" });
    for (const [code, label] of PROVIDER_TYPES) {
      typeSelect.append(
        el("option", {
          value: code,
          text: label,
          selected: (provider ? provider.type : "openai_compatible") === code,
        }),
      );
    }
    const urlInput = el("input", {
      class: "input",
      value: provider?.base_url || "",
      placeholder: "http://127.0.0.1:11434/v1 或 https://api.deepseek.com/v1",
    });
    const keyInput = el("input", {
      class: "input",
      type: "password",
      placeholder: provider?.has_key ? "已保存密钥，留空表示不修改" : "sk-…（本地服务可留空）",
    });
    const listId = `provider-models-${Math.random().toString(36).slice(2, 8)}`;
    const modelInput = el("input", {
      class: "input",
      value: provider?.model_id || "",
      placeholder: "点「扫描模型」选择，或手动填模型 ID",
      list: listId,
    });
    const modelOptions = el("datalist", { id: listId });
    const statusLine = el("div", {
      class: "provider-form__status",
      text: "填好地址后可以扫描模型，或直接测试连接。",
    });
    const enabledSwitch = el("button", {
      class: `switch${provider?.enabled !== false ? " is-on" : ""}`,
      role: "switch",
      "aria-checked": provider?.enabled !== false ? "true" : "false",
    });
    enabledSwitch.addEventListener("click", () => {
      const next = !enabledSwitch.classList.contains("is-on");
      enabledSwitch.classList.toggle("is-on", next);
      enabledSwitch.setAttribute("aria-checked", next ? "true" : "false");
    });

    const scanBtn = el("button", {
      class: "btn btn--ghost btn--sm",
      html: `${icon("search")}<span>扫描模型</span>`,
    });
    const detectBtn = el("button", {
      class: "btn btn--ghost btn--sm",
      html: `${icon("sparkle")}<span>检测本机</span>`,
    });
    const testBtn = el("button", {
      class: "btn btn--ghost btn--sm",
      html: `${icon("pulse")}<span>测试连接</span>`,
    });
    const saveBtn = el("button", {
      class: "btn btn--primary btn--sm",
      html: `${icon("check")}<span>保存</span>`,
    });

    function collect() {
      const body = {
        name: nameInput.value.trim() || "模型服务",
        type: typeSelect.value,
        base_url: urlInput.value.trim(),
        model_id: modelInput.value.trim(),
        enabled: enabledSwitch.classList.contains("is-on"),
      };
      if (provider?.id) body.id = provider.id;
      const key = keyInput.value.trim();
      if (key || !provider) body.api_key = key;
      return body;
    }

    function fillModels(models, suggested = "") {
      modelOptions.innerHTML = "";
      for (const name of models) modelOptions.append(el("option", { value: name }));
      if (!modelInput.value.trim() && models.length) {
        modelInput.value = suggested && models.includes(suggested) ? suggested : models[0];
      }
    }

    scanBtn.addEventListener("click", async () => {
      if (!urlInput.value.trim()) {
        statusLine.textContent = "请先填接口地址（写到 /v1）";
        urlInput.focus();
        return;
      }
      scanBtn.disabled = true;
      statusLine.textContent = "正在请求该地址的 /models…";
      try {
        const data = await api.scanModels(collect());
        const models = data.models || [];
        if (!models.length) {
          statusLine.textContent = "该地址没有返回模型：Ollama 先 ollama pull，LM Studio 先加载模型。";
        } else {
          fillModels(models, data.suggested || "");
          statusLine.textContent = `✓ 发现 ${models.length} 个模型：${models.slice(0, 8).join("、")}${models.length > 8 ? " …" : ""}`;
        }
      } catch (error) {
        statusLine.textContent = `✗ ${error.message}`;
      } finally {
        scanBtn.disabled = false;
      }
    });

    detectBtn.addEventListener("click", async () => {
      detectBtn.disabled = true;
      statusLine.textContent = "正在探测本机模型服务…";
      try {
        const data = await api.detectLocalServers();
        const servers = data.servers || [];
        if (!servers.length) {
          statusLine.textContent = "没有探测到本机模型服务：先启动 Ollama / LM Studio 并加载模型。";
          return;
        }
        const server = servers[0];
        urlInput.value = server.base_url || "";
        typeSelect.value = PROVIDER_TYPES.some(([code]) => code === server.type) ? server.type : "openai_compatible";
        if (!nameInput.value.trim()) nameInput.value = `${server.name}（本地）`;
        fillModels(server.models || []);
        statusLine.textContent =
          servers.length > 1
            ? `✓ 探测到 ${servers.length} 个服务，已填入 ${server.name}（${server.base_url}）`
            : `✓ 探测到 ${server.name}（${server.base_url}）`;
      } catch (error) {
        statusLine.textContent = `✗ ${error.message}`;
      } finally {
        detectBtn.disabled = false;
      }
    });

    testBtn.addEventListener("click", async () => {
      if (!urlInput.value.trim()) {
        statusLine.textContent = "请先填接口地址";
        return;
      }
      testBtn.disabled = true;
      statusLine.textContent = "正在连接…";
      try {
        const data = await api.testProvider(collect());
        const result = data.test || {};
        statusLine.textContent = result.ok
          ? `✓ ${result.message || "连接成功"}（${result.latency_ms}ms，${(result.models || []).length} 个模型）`
          : `✗ ${result.message || "连接失败"}`;
        if (result.ok && (result.models || []).length) fillModels(result.models);
      } catch (error) {
        statusLine.textContent = `✗ ${error.message}`;
      } finally {
        testBtn.disabled = false;
      }
    });

    saveBtn.addEventListener("click", async () => {
      if (!urlInput.value.trim()) {
        statusLine.textContent = "请填写接口地址（OpenAI 兼容地址要写到 /v1）";
        urlInput.focus();
        return;
      }
      saveBtn.disabled = true;
      saveBtn.innerHTML = "<span>保存中…</span>";
      try {
        await api.saveProvider(collect());
        toast(isNew ? "模型服务已添加" : "模型服务已更新");
        sheet.close();
        loadProviderList(providerListEl);
      } catch (error) {
        statusLine.textContent = `✗ ${error.message}`;
        saveBtn.disabled = false;
        saveBtn.innerHTML = `${icon("check")}<span>保存</span>`;
      }
    });

    const formField = (label, node) =>
      el("label", { class: "field" }, [el("span", { class: "field__label", text: label }), node]);

    const body = el("div", { class: "provider-form" }, [
      formField("名称", nameInput),
      formField("类型", typeSelect),
      formField("接口地址", el("div", { class: "provider-form__row" }, [urlInput, detectBtn])),
      formField(provider?.has_key ? "API Key（已保存）" : "API Key", keyInput),
      formField("默认模型", el("div", { class: "provider-form__row" }, [modelInput, scanBtn, modelOptions])),
      el("div", { class: "set-row provider-form__enabled" }, [
        el("div", { class: "set-row__text" }, [
          el("div", { class: "set-row__label", text: "启用这条服务" }),
          el("div", { class: "set-row__desc", text: "同一时间以第一条启用的服务为准；关闭后不再使用。" }),
        ]),
        el("div", { class: "set-row__control" }, [enabledSwitch]),
      ]),
      statusLine,
    ]);

    const footer = el("div", { class: "row provider-form__footer" }, [
      testBtn,
      el("span", { class: "grow" }),
      saveBtn,
    ]);

    const sheet = openSheet({
      title: isNew ? "新建模型服务" : "编辑模型服务",
      sub: "本机 Ollama / LM Studio，或任意 OpenAI 兼容 API",
      body,
      footer,
      wide: true,
    });
  }

  function buildNav() {
    nav.querySelectorAll("button").forEach((b) => b.remove());
    groups.forEach((group, index) => {
      const button = el("button", {
        class: "settings__group",
        "data-group": group.key,
        onclick: () => renderGroup(group.key),
      }, [
        el("span", { text: group.label }),
        el("span", { class: "settings__group-index", text: String(index + 1).padStart(2, "0") }),
      ]);
      nav.append(button);
    });
    if (groups.length) renderGroup(activeGroup && groups.some((g) => g.key === activeGroup) ? activeGroup : groups[0].key);
  }

  resetBtn.addEventListener("click", () => {
    dirty.clear();
    note.textContent = "当前没有未保存的改动";
    note.classList.remove("is-dirty");
    saveBtn.disabled = true;
    resetBtn.disabled = true;
    renderGroup(activeGroup);
  });

  saveBtn.addEventListener("click", async () => {
    if (!dirty.size || saving) return;
    saving = true;
    saveBtn.disabled = true;
    saveBtn.textContent = "保存中…";
    try {
      const payload = Object.fromEntries(dirty);
      const data = await api.saveSettings(payload);
      for (const [key, value] of Object.entries(data.applied || {})) values[key] = value;
      dirty.clear();
      note.textContent = "已保存";
      note.classList.remove("is-dirty");
      toast("设置已保存");
      if (data.notes?.length) toast(data.notes[0], "info", 4200);
    } catch (error) {
      toast(`保存失败：${error.message}`, "error", 5000);
      note.textContent = "保存失败";
      note.classList.add("is-dirty");
    } finally {
      saving = false;
      saveBtn.innerHTML = `${icon("check")}<span>保存</span>`;
      saveBtn.disabled = dirty.size === 0;
    }
  });

  /* 载入 */
  scroll.append(el("div", { class: "skeleton", style: "height:70px;margin-bottom:14px" }));
  scroll.append(el("div", { class: "skeleton", style: "height:70px;margin-bottom:14px" }));
  scroll.append(el("div", { class: "skeleton", style: "height:70px" }));
  try {
    const data = await api.settings();
    values = data.values || {};
    schema = data.schema || [];
    groups = data.groups || [];
    buildNav();
  } catch (error) {
    scroll.innerHTML = "";
    scroll.append(el("div", { class: "empty" }, [
      el("div", { class: "empty__orb" }),
      el("div", { class: "empty__title", text: "设置加载失败" }),
      el("div", { class: "empty__hint", text: error.message }),
    ]));
  }
}
