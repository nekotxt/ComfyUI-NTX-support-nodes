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
    },
});
