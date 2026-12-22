"use strict";

const byId = (id) => document.getElementById(id);
const api = "/api/v1/admin";
const editor = byId("editor");
const productForm = byId("product-form");
const fields = Object.fromEntries(
  ["barcode", "name", "price", "status", "speech", "voice"].map((id) => [id, byId(id)]),
);
const dateFormat = new Intl.DateTimeFormat("zh-CN", {
  dateStyle: "medium",
  timeStyle: "medium",
});
let adminKey = "";
let view = "products";
let query = "";
let loadVersion = 0;
let editingProduct = null;
let pendingBarcode = null;

function notice(message = "") {
  const element = byId("notice");
  element.textContent = message;
  element.hidden = !message;
}

function lock() {
  adminKey = "";
  loadVersion += 1;
  editor.close();
  byId("workspace").hidden = true;
  byId("lock").hidden = true;
  byId("unlock").hidden = false;
  byId("key").value = "";
  byId("key").focus();
  byId("product-rows").replaceChildren();
  byId("pending-rows").replaceChildren();
}

const errorMessages = {
  barcode_conflict: "该条码已存在，请在商品列表中查看或编辑。",
  invalid_barcode: "请输入有效条码。",
  validation_error: "请检查填写的内容。",
  pending_barcode_not_found: "该条码已移出待录入清单，请刷新。",
  product_not_found: "该商品已找不到，请刷新列表。",
};

async function request(path, method = "GET", body) {
  const response = await fetch(api + path, {
    method,
    headers: {
      Authorization: "Bearer " + adminKey,
      ...(body === undefined ? {} : { "Content-Type": "application/json" }),
    },
    body,
    cache: "no-store",
  });
  if (response.status === 401) {
    lock();
    throw new Error("管理密钥无效，请重新输入。");
  }
  if (!response.ok) {
    const data = await response.json().catch(() => ({}));
    throw new Error(errorMessages[data.error?.code] ?? "请求失败，请重试。");
  }
  return response.json();
}

function barcodePath(barcode) {
  // A leading space survives URL normalization and is trimmed by the API.
  return encodeURIComponent(barcode === "." || barcode === ".." ? " " + barcode : barcode);
}

function run(action, button) {
  return async () => {
    if (button) button.disabled = true;
    notice();
    try {
      await action();
    } catch (error) {
      notice(error.message);
    } finally {
      if (button) button.disabled = false;
    }
  };
}

function action(label, handler) {
  const button = document.createElement("button");
  button.type = "button";
  button.textContent = label;
  button.addEventListener("click", run(handler, button));
  return button;
}

function row(values, subdued, buttons) {
  const element = document.createElement("tr");
  element.classList.toggle("muted", subdued);
  for (const value of values) element.insertCell().textContent = value;
  const actions = document.createElement("div");
  actions.className = "actions";
  actions.append(...buttons);
  element.insertCell().append(actions);
  return element;
}

function renderProducts(products) {
  byId("products-empty").hidden = products.length > 0;
  byId("product-rows").replaceChildren(...products.map((product) => {
    const path = "/products/" + barcodePath(product.barcode);
    const inactive = product.status === "inactive";
    return row(
      [product.barcode, product.name, "¥" + product.price_yuan, inactive ? "已下架" : "上架"],
      inactive,
      [
        action("查看", async () => openEditor({ product: await request(path), detail: true })),
        action("编辑", async () => openEditor({ product: await request(path) })),
        action(inactive ? "恢复上架" : "下架", async () => {
          const status = inactive ? "active" : "inactive";
          await request(path, "PATCH", JSON.stringify({ status }));
          await loadList();
          notice(inactive ? "商品已恢复上架。" : "商品已下架。");
        }),
      ],
    );
  }));
}

function renderPending(entries) {
  byId("pending-empty").hidden = entries.length > 0;
  byId("pending-rows").replaceChildren(...entries.map((entry) => row(
    [entry.barcode, dateFormat.format(new Date(entry.last_scanned_at)), entry.ignored ? "已忽略" : "待录入"],
    entry.ignored,
    [
      action("录入商品", () => openEditor({ barcode: entry.barcode })),
      action(entry.ignored ? "取消忽略" : "忽略", async () => {
        const path = "/pending-barcodes/" + barcodePath(entry.barcode);
        await request(path, "PATCH", JSON.stringify({ ignored: !entry.ignored }));
        await loadList();
      }),
    ],
  )));
}

async function loadList() {
  const version = ++loadVersion;
  const products = view === "products";
  const path = products ? "/products?" + new URLSearchParams({ q: query }) : "/pending-barcodes";
  const data = await request(path);
  if (version === loadVersion && adminKey) {
    if (products) renderProducts(data);
    else renderPending(data);
  }
}

function selectView(next) {
  view = next;
  for (const section of ["products", "pending"]) {
    byId(section).hidden = section !== view;
    byId(section + "-tab").setAttribute("aria-pressed", String(section === view));
  }
  return loadList();
}

function openEditor({ product = null, barcode = null, detail = false } = {}) {
  editingProduct = product;
  pendingBarcode = barcode;
  byId("editor-title").textContent = detail ? "商品详情" : product ? "编辑商品" : "新增商品";
  fields.barcode.value = product?.barcode ?? barcode ?? "";
  fields.name.value = product?.name ?? "";
  fields.price.value = product?.price_yuan ?? "";
  fields.status.value = product?.status ?? "active";
  fields.speech.value = product?.custom_speech_text ?? "";
  fields.voice.value = product?.voice ?? "";
  for (const field of Object.values(fields)) field.disabled = detail;
  fields.barcode.readOnly = product !== null || barcode !== null;
  byId("speech-preview").hidden = !detail;
  byId("speech-preview").textContent = detail ? "实际播报内容：" + product.speech_text : "";
  byId("editor-error").hidden = true;
  byId("edit").hidden = !detail;
  byId("save").hidden = detail;
  if (!editor.open) editor.showModal();
  if (!detail) (fields.barcode.readOnly ? fields.name : fields.barcode).focus();
}

function priceInCents(value) {
  const [yuan, cents = ""] = value.split(".");
  const price = BigInt(yuan) * 100n + BigInt(cents.padEnd(2, "0"));
  if (price > 9223372036854775807n) throw new Error("价格超出范围。");
  return price;
}

function productPayload() {
  const data = {
    name: fields.name.value.trim(),
    status: fields.status.value,
    custom_speech_text: fields.speech.value.trim() || null,
    voice: fields.voice.value.trim() || null,
  };
  if (!editingProduct) data.barcode = pendingBarcode ?? fields.barcode.value.trim();
  if (!data.name || data.barcode === "") throw new Error("条码和名称不能为空。");
  // Write integer cents directly so values above Number.MAX_SAFE_INTEGER stay exact.
  const price = priceInCents(fields.price.value);
  return JSON.stringify(data).slice(0, -1) + ',"price_minor":' + price + "}";
}

byId("unlock-form").addEventListener("submit", (event) => {
  event.preventDefault();
  const button = event.submitter;
  run(async () => {
    adminKey = byId("key").value.trim();
    byId("key").value = "";
    try {
      await selectView("products");
    } catch (error) {
      lock();
      throw error;
    }
    byId("unlock").hidden = true;
    byId("workspace").hidden = false;
    byId("lock").hidden = false;
    byId("products-tab").focus();
  }, button)();
});

byId("lock").addEventListener("click", () => {
  lock();
  notice();
});
byId("products-tab").addEventListener("click", run(() => selectView("products")));
byId("pending-tab").addEventListener("click", run(() => selectView("pending")));
byId("refresh").addEventListener("click", run(loadList, byId("refresh")));
byId("search-form").addEventListener("submit", (event) => {
  event.preventDefault();
  query = byId("search").value.trim();
  run(loadList)();
});
byId("add").addEventListener("click", () => openEditor());
byId("edit").addEventListener("click", () => openEditor({ product: editingProduct }));
byId("close").addEventListener("click", () => editor.close());

productForm.addEventListener("submit", async (event) => {
  event.preventDefault();
  const errorMessage = byId("editor-error");
  const save = byId("save");
  const close = byId("close");
  errorMessage.hidden = true;
  save.disabled = close.disabled = true;
  try {
    const path = editingProduct ? "/products/" + barcodePath(editingProduct.barcode) : "/products";
    await request(path, editingProduct ? "PATCH" : "POST", productPayload());
    editor.close();
  } catch (error) {
    if (editor.open) {
      errorMessage.textContent = error.message;
      errorMessage.hidden = false;
    } else {
      notice(error.message);
    }
    return;
  } finally {
    save.disabled = close.disabled = false;
  }
  await run(async () => {
    await loadList();
    notice("商品已保存。");
  })();
});
editor.addEventListener("cancel", (event) => {
  if (byId("save").disabled) event.preventDefault();
});
