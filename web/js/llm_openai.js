// CREATED WITH CLAUDE

import { app } from "../../../scripts/app.js";
import { api } from "../../../scripts/api.js";

import { ADDON_PREFIX, API_PREFIX } from "./config.js";

const NODE_ID = ADDON_PREFIX + "OpenAIChat";

export function toast(severity, summary, detail) {
    app.extensionManager?.toast?.add({ severity, summary, detail, life: 5000 });
}

export async function pickModel(node, event) {
    const get = (name) => node.widgets?.find((w) => w.name === name);
    const modelWidget = get("model");
    if (!modelWidget) return;

    let models;
    try {
        const response = await api.fetchApi(`/${API_PREFIX}/llm_list_models`, {
            method: "POST",
            headers: { "Content-Type": "application/json" },
            body: JSON.stringify({ base_url: get("base_url")?.value ?? "", api_key: get("api_key")?.value ?? "" }),
        });
        const data = await response.json();
        if (data.error) throw new Error(data.error);
        models = data.models ?? [];
    } catch (e) {
        toast("error", "List models failed", String(e.message ?? e));
        return;
    }
    if (models.length === 0) {
        toast("warn", "List models", "The server reported no models.");
        return;
    }

    new LiteGraph.ContextMenu(models, {
        event,
        title: "Models",
        scale: Math.max(1, app.canvas.ds?.scale ?? 1),
        callback: (value) => {
            modelWidget.value = value;
            modelWidget.callback?.(value);
            node.setDirtyCanvas(true, true);
        },
    });
}

app.registerExtension({
    name: API_PREFIX + ".llm_openai",

    async nodeCreated(node) {
        if (node.comfyClass !== NODE_ID) return;
        // appended after every real widget, so widgets_values restore is unaffected
        const button = node.addWidget("button", "List models", null, () => {
            pickModel(node, window.event ?? app.canvas.last_mouse_event);
        });
        button.serialize = false;

        // chat file controls (no behaviour yet). chat_name is saved with the workflow but kept out of the
        // prompt sent to the server, which has no such input
        const nameWidget = node.addWidget("text", "chat_name", "", () => {}, { serialize: false });
        nameWidget.serialize = true;   // options.serialize only drops it from the prompt

        injectCss();
        const row = document.createElement("div");
        row.className = "ntx-oai-chat-buttons";
        for (const [label, title] of [["New", "Start a new chat"], ["Load", "Load a saved chat"], ["Save", "Save the chat"]]) {
            const b = document.createElement("button");
            b.type = "button";
            b.textContent = label;
            b.title = title;
            b.onclick = (e) => e.stopPropagation();
            row.append(b);
        }
        const rowWidget = node.addDOMWidget("chat_buttons", "NTX_CHAT_BUTTONS", row, {
            serialize: false, hideOnZoom: false, margin: 4,
            getValue: () => "", setValue: () => {},
            getMinHeight: () => BUTTONS_HEIGHT, getMaxHeight: () => BUTTONS_HEIGHT,
        });
        rowWidget.serialize = false;

        node.setSize([node.size[0], Math.max(node.size[1], node.computeSize()[1])]);
    },
});

const BUTTONS_HEIGHT = 24;
const CSS = `
.ntx-oai-chat-buttons { display:flex; gap:4px; width:100%; height:100%; box-sizing:border-box; }
.ntx-oai-chat-buttons button { flex:1; min-width:0; border:1px solid var(--border-color, #3a4150); border-radius:6px;
    background:var(--comfy-input-bg, #1e232c); color:var(--input-text, #c8cfda); font-size:12px; cursor:pointer; }
.ntx-oai-chat-buttons button:hover { filter:brightness(1.3); }
`;
let cssInjected = false;
function injectCss() {
    if (cssInjected) return;
    cssInjected = true;
    const style = document.createElement("style");
    style.textContent = CSS;
    document.head.append(style);
}
