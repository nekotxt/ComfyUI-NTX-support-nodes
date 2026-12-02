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

// ----- saved chats (shared with llm_chat.js) ------------------------------------------------------------------------

/** chat_YYYYMMDD_HHMMSS from the current time */
export function newChatName() {
    const d = new Date(), p = (n) => String(n).padStart(2, "0");
    return `chat_${d.getFullYear()}${p(d.getMonth() + 1)}${p(d.getDate())}_${p(d.getHours())}${p(d.getMinutes())}${p(d.getSeconds())}`;
}

/** Names of the saved chats, most recent first */
export async function listChats() {
    const response = await api.fetchApi(`/${API_PREFIX}/llm_chat/list`);
    const data = await response.json().catch(() => ({}));
    if (!response.ok || data.error) throw new Error(data.error ?? `HTTP ${response.status}`);
    return data.chats ?? [];
}

/** A new chat name that is neither saved nor in `taken` (two clicks in the same second get _2, _3 ...) */
export async function uniqueChatName(taken = []) {
    let saved = [];
    try { saved = await listChats(); } catch { /* the time stamp alone is nearly always unique */ }
    const used = new Set([...saved, ...taken].map((n) => String(n).toLowerCase()));
    const base = newChatName();
    let name = base;
    for (let i = 2; used.has(name.toLowerCase()); i++) name = `${base}_${i}`;
    return name;
}

/** A menu of the saved chats at the pointer; calls onPick(name) with the chosen one */
export async function pickChat(event, onPick) {
    let chats;
    try {
        chats = await listChats();
    } catch (e) {
        toast("error", "Chat", String(e.message ?? e));
        return;
    }
    if (chats.length === 0) {
        toast("info", "Chat", "No saved conversations yet.");
        return;
    }
    new LiteGraph.ContextMenu(chats, {
        event,
        title: "Conversations",
        scale: Math.max(1, app.canvas.ds?.scale ?? 1),
        callback: (value) => onPick(value),
    });
}

async function confirmDialog(title, message) {
    const dialog = app.extensionManager?.dialog;
    if (dialog?.confirm) return !!(await dialog.confirm({ title, message }));
    return window.confirm(message);
}

/** Save the history output of the node's latest run under chat_name (a new name when empty).
 *  Returns the saved run's turn id, or null when nothing was saved. */
async function saveHistory(node, nameWidget) {
    let name = String(nameWidget.value ?? "").trim();
    if (!name) {
        name = await uniqueChatName();
        setWidgetValue(node, nameWidget, name);
    }
    const post = (overwrite) => api.fetchApi(`/${API_PREFIX}/llm_chat/save_history`, {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ workflow_id: app.rootGraph?.id ?? "", node_id: String(node.id), name, overwrite }),
    });
    try {
        let response = await post(false);
        let data = await response.json().catch(() => ({}));
        if (response.status === 409 && data.exists) {
            if (!(await confirmDialog("Save chat", `A chat named "${name}" already exists. Replace it?`))) return null;
            response = await post(true);
            data = await response.json().catch(() => ({}));
        }
        if (!response.ok || data.error) throw new Error(data.error ?? `HTTP ${response.status}`);
        const lost = data.skipped_images ? ` (${data.skipped_images} image(s) given by URL were not kept)` : "";
        toast("success", "Chat saved", `${data.turns} message(s) saved as "${name}"${lost}`);
        return data.turn_id ?? "";
    } catch (e) {
        toast("error", "Save chat failed", String(e.message ?? e));
        return null;
    }
}

function setWidgetValue(node, widget, value) {
    widget.value = value;
    widget.callback?.(value);
    node.setDirtyCanvas(true, true);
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

        // chat_name is the node's last widget input: shown under the button, with the chat buttons below it.
        // It stays the last saved value, as when this file created it, so older workflows load unchanged
        const nameWidget = node.widgets.find((w) => w.name === "chat_name");
        if (!nameWidget) return;
        node.widgets.splice(node.widgets.indexOf(nameWidget), 1);
        node.widgets.splice(node.widgets.indexOf(button) + 1, 0, nameWidget);

        // a workflow saved while an old frontend-only chat_name widget had a serialization bug holds null:
        // a null text value breaks other extensions' prompt building (e.g. Custom-Scripts' presetText)
        const onConfigure = node.onConfigure;
        node.onConfigure = function () {
            const r = onConfigure?.apply(this, arguments);
            if (nameWidget.value == null) nameWidget.value = "";
            refreshSave();                                   // defined below; configure runs after nodeCreated
            return r;
        };

        injectCss();
        const row = document.createElement("div");
        row.className = "ntx-oai-chat-buttons";
        const actions = {
            New: ["Give this node a new, unused chat name",
                async () => setWidgetValue(node, nameWidget, await uniqueChatName([nameWidget.value]))],
            Load: ["Pick one of the saved chats", (e) => pickChat(e, (name) => setWidgetValue(node, nameWidget, name))],
            Save: ["Save this node's history (from its latest run) as the chat named in chat_name. "
                   + "'Save *' = the latest run added a turn that is not saved yet", async () => {
                const turnId = await saveHistory(node, nameWidget);
                if (turnId == null) return;
                node.properties ??= {};
                node.properties.ntx_saved_turn = turnId || node.properties.ntx_last_turn || "";
                refreshSave();
            }],
        };
        const buttons = {};
        for (const [label, [title, action]] of Object.entries(actions)) {
            const b = document.createElement("button");
            b.type = "button";
            b.textContent = label;
            b.title = title;
            b.onclick = (e) => { e.stopPropagation(); action(e); };
            row.append(b);
            buttons[label] = b;
        }

        // 'Save *' while the latest run's turn (reported by the node as ui.ntx_turn) is not the one last saved.
        // Both ids are kept in the node's properties, so the mark survives reloads; a cached run re-sends the same id
        const refreshSave = () => {
            const last = node.properties?.ntx_last_turn;
            const dirty = !!last && last !== node.properties?.ntx_saved_turn;
            buttons.Save.textContent = dirty ? "Save *" : "Save";
        };
        const onExecuted = node.onExecuted;
        node.onExecuted = function (output) {
            const r = onExecuted?.apply(this, arguments);
            const turnId = output?.ntx_turn?.[0];
            if (turnId) {
                this.properties ??= {};
                this.properties.ntx_last_turn = turnId;
                refreshSave();
            }
            return r;
        };
        const rowWidget = node.addDOMWidget("chat_buttons", "NTX_CHAT_BUTTONS", row, {
            serialize: false, hideOnZoom: false, margin: 4,
            getValue: () => "", setValue: () => {},
            getMinHeight: () => BUTTONS_HEIGHT, getMaxHeight: () => BUTTONS_HEIGHT,
        });
        rowWidget.serialize = false;

        // the video settings came after chat_name: kept after it (below the buttons), so the saved order of older
        // workflows' widget values (..., extra_body, chat_name) still matches
        for (const name of ["video_fps", "parsed_fps"]) {
            const w = node.widgets.find((w) => w.name === name);
            if (!w) continue;
            node.widgets.splice(node.widgets.indexOf(w), 1);
            node.widgets.push(w);
        }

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
