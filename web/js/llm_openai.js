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

// ----- tree chats of the OpenAI Compatible Chat node ---------------------------------------------------------------

async function fetchJson(url, options) {
    const response = await api.fetchApi(url, options);
    const data = await response.json().catch(() => ({}));
    if (!response.ok || data.error) throw new Error(data.error ?? `HTTP ${response.status}`);
    return data;
}

/** The exchanges of a chat: {head, legacy, nodes: [{id, user, answer, images, children, created, copied_from, edited}]} */
function fetchTree(name) {
    return fetchJson(`/${API_PREFIX}/llm_chat/tree?name=${encodeURIComponent(name)}`);
}

function postHead(name, chatId) {
    return fetchJson(`/${API_PREFIX}/llm_chat/set_head`, {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ name, chat_id: chatId }),
    });
}

/** The full text of one exchange: {id, user, answer, reasoning, model, images, context, edited} */
function fetchExchange(name, chatId) {
    return fetchJson(`/${API_PREFIX}/llm_chat/exchange?name=${encodeURIComponent(name)}&id=${encodeURIComponent(chatId)}`);
}

/** Copy the exchange as its next sibling with the given texts; the copy becomes the saved exchange. Answers {id, source} */
function postDuplicate(name, chatId, user, answer) {
    return fetchJson(`/${API_PREFIX}/llm_chat/duplicate`, {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ name, chat_id: chatId, user, answer }),
    });
}

/** A modal dialog to edit the prompt and the answer of the copy of an exchange. Resolves to {user, answer}, or null
 *  when cancelled. Nothing is written until the caller sends them */
function showDuplicateDialog(name, exchange) {
    return new Promise((resolve) => {
        const overlay = document.createElement("div");
        overlay.className = "ntx-oai-dup-overlay";
        const panel = document.createElement("div");
        panel.className = "ntx-oai-dup";
        overlay.append(panel);

        const title = document.createElement("div");
        title.className = "ntx-oai-dup-title";
        title.textContent = `Duplicate exchange ${exchange.id} of "${name}"`;
        const notes = [
            "The copy is added next to it (same parent) and becomes the current exchange; the original is not changed.",
            exchange.images ? `Its ${exchange.images} image(s) are kept (at run time the node's image inputs replace them).` : "",
            exchange.context ? `The ${exchange.context} message(s) from the history input before it are kept.` : "",
            exchange.reasoning ? "Changing the answer drops its reasoning, which belonged to the model's answer." : "",
            "An empty answer leaves the copy without one: the next prompt is then joined to this one.",
        ].filter(Boolean);
        const info = document.createElement("div");
        info.className = "ntx-oai-dup-info";
        info.textContent = notes.join("\n");

        const field = (label, value) => {
            const box = document.createElement("label");
            box.className = "ntx-oai-dup-field";
            const caption = document.createElement("span");
            caption.textContent = label;
            const area = document.createElement("textarea");
            area.value = value;
            area.spellcheck = false;
            box.append(caption, area);
            panel.append(box);
            return area;
        };
        panel.append(title, info);
        const userArea = field("Prompt", exchange.user ?? "");
        const answerArea = field(`Answer${exchange.model ? ` (${exchange.model})` : ""}`, exchange.answer ?? "");

        const buttons = document.createElement("div");
        buttons.className = "ntx-oai-dup-buttons";
        const cancel = document.createElement("button");
        cancel.type = "button";
        cancel.textContent = "Cancel";
        const ok = document.createElement("button");
        ok.type = "button";
        ok.className = "ntx-oai-dup-ok";
        ok.textContent = "Create copy";
        ok.title = "Ctrl+Enter";
        buttons.append(cancel, ok);
        panel.append(buttons);

        const finish = (result) => {
            overlay.remove();
            resolve(result);
        };
        cancel.onclick = () => finish(null);
        ok.onclick = () => finish({ user: userArea.value, answer: answerArea.value });
        overlay.addEventListener("pointerdown", (e) => { if (e.target === overlay) finish(null); });
        // keys stay in the dialog: the canvas must not see typing (shortcuts, Delete removing the node ...)
        for (const type of ["keydown", "keyup", "keypress"]) {
            overlay.addEventListener(type, (e) => {
                e.stopPropagation();
                if (type !== "keydown") return;
                if (e.key === "Escape") finish(null);
                else if (e.key === "Enter" && (e.ctrlKey || e.metaKey)) { e.preventDefault(); ok.click(); }
            });
        }
        for (const type of ["wheel", "paste", "copy", "cut"]) overlay.addEventListener(type, (e) => e.stopPropagation());

        document.body.append(overlay);
        userArea.focus();
        userArea.setSelectionRange(0, 0);
    });
}

/** A popup listing every exchange of the chat as an indented tree; onPick(id) gets the chosen one ("" = a new root) */
function showPickPopup(event, name, tree, currentId, onPick) {
    document.querySelector(".ntx-oai-pick")?.remove();
    const popup = document.createElement("div");
    popup.className = "ntx-oai-pick";
    const close = () => {
        popup.remove();
        document.removeEventListener("pointerdown", outside, true);
        document.removeEventListener("keydown", escape, true);
    };
    const outside = (e) => { if (!popup.contains(e.target)) close(); };
    const escape = (e) => { if (e.key === "Escape") { e.stopPropagation(); close(); } };

    const head = document.createElement("div");
    head.className = "ntx-oai-pick-head";
    head.textContent = `${name}: the next run continues from the exchange you pick`;
    popup.append(head);

    const row = (id, depth, title, subtitle, tooltip) => {
        const r = document.createElement("div");
        r.className = "ntx-oai-pick-row" + (id === currentId ? " current" : "");
        r.style.paddingLeft = `${6 + depth * 14}px`;
        const t = document.createElement("div");
        t.className = "ntx-oai-pick-title";
        t.textContent = title;
        r.append(t);
        if (subtitle) {
            const s = document.createElement("div");
            s.className = "ntx-oai-pick-sub";
            s.textContent = subtitle;
            r.append(s);
        }
        r.title = tooltip;
        r.onclick = () => { close(); onPick(id); };
        popup.append(r);
    };
    row("", 0, "New root", "start over: the next run has only the history input before it",
        "Clear chat_id: the next run starts a new branch from the beginning");
    for (const n of tree.nodes) {
        const marks = [n.id === currentId ? "current" : "", n.id === tree.head ? "saved" : "",
                       n.copied_from ? `${n.edited ? "edited copy" : "copy"} of ${n.copied_from}` : "",
                       n.images ? `${n.images} image(s)` : "", n.children ? `${n.children} repl${n.children === 1 ? "y" : "ies"}` : ""]
            .filter(Boolean).join(", ");
        row(n.id, n.id.split(".").length - 1, `${n.id}${n.edited ? " ✎" : ""}  ${n.user || "(no text)"}`, `→ ${n.answer || "(no answer)"}`,
            `${n.id}${marks ? ` (${marks})` : ""}${n.created ? `\n${n.created}` : ""}\n\nYou: ${n.user}\n\nAnswer: ${n.answer}`);
    }

    popup.addEventListener("wheel", (e) => e.stopPropagation(), { passive: true });
    document.body.append(popup);
    const rect = popup.getBoundingClientRect();
    const x = Math.min(event?.clientX ?? 100, window.innerWidth - rect.width - 8);
    const y = Math.min(event?.clientY ?? 100, window.innerHeight - rect.height - 8);
    popup.style.left = `${Math.max(8, x)}px`;
    popup.style.top = `${Math.max(8, y)}px`;
    popup.querySelector(".current")?.scrollIntoView({ block: "nearest" });
    setTimeout(() => {
        document.addEventListener("pointerdown", outside, true);
        document.addEventListener("keydown", escape, true);
    }, 0);
}

// ask the user to confirm, through the frontend's dialog when it is there
async function confirmDialog(title, message) {
    const dialog = app.extensionManager?.dialog;
    if (typeof dialog?.confirm === "function") return (await dialog.confirm({ title, message, type: "default" })) === true;
    return window.confirm(`${title}\n\n${message}`);
}

// node.graph stays set on a removed node: only the graph's own lookup tells a live node apart
function isNodeAlive(node) {
    return !!node?.graph && node.graph.getNodeById(node.id) === node;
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
        const idWidget = node.widgets.find((w) => w.name === "chat_id");
        const chatName = () => String(nameWidget.value ?? "").trim();
        const chatId = () => String(idWidget?.value ?? "").trim();

        // The exchange the latest run recorded (reported by the node as ui.ntx_turn), kept in the node's properties
        // so the 'Save *' mark survives reloads. Save makes it chat_id, the exchange the next run continues from
        const lastTurn = () => {
            const p = node.properties ?? {};
            return p.ntx_last_turn && p.ntx_last_chat === chatName() ? String(p.ntx_last_turn) : "";
        };
        const setLastTurn = (chat, id) => {
            node.properties ??= {};
            node.properties.ntx_last_chat = chat;
            node.properties.ntx_last_turn = id;
            refreshSave();
        };
        // chat_id follows: the saved exchange of the chat (its head; for a linear chat, its last message)
        const openChat = async (name) => {
            setWidgetValue(node, nameWidget, name);
            setLastTurn("", "");
            if (!idWidget) return;
            let head = "";
            try { head = (await fetchTree(name)).head ?? ""; } catch (e) { toast("error", "Chat", String(e.message ?? e)); }
            setWidgetValue(node, idWidget, head);
        };

        // a workflow saved while an old frontend-only chat_name widget had a serialization bug holds null:
        // a null text value breaks other extensions' prompt building (e.g. Custom-Scripts' presetText)
        const onConfigure = node.onConfigure;
        node.onConfigure = function () {
            const r = onConfigure?.apply(this, arguments);
            if (nameWidget.value == null) nameWidget.value = "";
            if (this.properties) {
                // the uuids of the linear chats that came before: meaningless now
                delete this.properties.ntx_saved_turn;
                if (!this.properties.ntx_last_chat) delete this.properties.ntx_last_turn;
            }
            // a workflow from before tree chats continued its linear chat: keep doing so from its last message
            if (idWidget && chatName() && !chatId()) {
                const name = chatName();
                fetchTree(name).then((tree) => {
                    if (tree.legacy && tree.head && chatName() === name && !chatId()) setWidgetValue(node, idWidget, tree.head);
                }).catch(() => {});
            }
            refreshSave();                                   // defined below; configure runs after nodeCreated
            return r;
        };

        injectCss();
        // two rows under chat_name: Pick, which shows chat_id (the widget itself is hidden, so it is never typed by
        // hand), then New / Load / Save
        const panel = document.createElement("div");
        panel.className = "ntx-oai-chat-panel";
        const pickRow = document.createElement("div");
        const row = document.createElement("div");
        pickRow.className = row.className = "ntx-oai-chat-buttons";
        panel.append(pickRow, row);
        let newPending = false, duplicatePending = false;
        const actions = {
            New: ["Give this node a new, unused chat name (the next run starts it)",
                async () => {
                    // the current chat has exchanges on disk: the next run would no longer continue from any of them
                    if (newPending) return;                  // its dialog is already open
                    newPending = true;
                    try {
                        const name = chatName();
                        if (name) {
                            let count = 0;
                            try { count = (await fetchTree(name)).nodes?.length ?? 0; } catch { /* no readable chat: nothing to lose */ }
                            if (count && !(await confirmDialog("New chat",
                                `The next run will start a new chat from scratch, without any of the ${count} exchange(s) of "${name}". `
                                + `They stay saved in its file: Load reopens them. Start a new chat?`))) return;
                        }
                        setWidgetValue(node, nameWidget, await uniqueChatName([nameWidget.value]));
                        if (idWidget) setWidgetValue(node, idWidget, "");
                        setLastTurn("", "");
                    } finally {
                        newPending = false;
                    }
                }],
            Load: ["Pick one of the saved chats: the next run continues from its saved exchange",
                (e) => pickChat(e, (name) => openChat(name))],
            Duplicate: ["Copy the current exchange (the one on the Pick button) next to it, editing its prompt and answer first: "
                        + "the copy becomes the current exchange. The original is never changed", async () => {
                const name = chatName();
                if (!name) {
                    toast("info", "Duplicate", "No chat name: press New or Load first.");
                    return;
                }
                if (duplicatePending) return;               // its dialog is already open
                duplicatePending = true;
                try {
                    let exchange;
                    try {
                        exchange = await fetchExchange(name, chatId());
                    } catch (err) {
                        toast("info", "Duplicate", String(err.message ?? err));
                        return;
                    }
                    const edit = await showDuplicateDialog(name, exchange);
                    if (!edit || !isNodeAlive(node)) return;
                    try {
                        const { id } = await postDuplicate(name, exchange.id, edit.user, edit.answer);
                        if (chatName() !== name) return;    // the chat was switched meanwhile: the copy stays in its file
                        if (idWidget) setWidgetValue(node, idWidget, id);
                        setLastTurn(name, id);              // nothing new to save until the next run
                        toast("success", "Exchange duplicated", `${exchange.id} copied as ${id} of "${name}": the next run continues from it`);
                    } catch (err) {
                        toast("error", "Duplicate failed", String(err.message ?? err));
                    }
                } finally {
                    duplicatePending = false;
                }
            }],
            Save: ["Keep the exchange the latest run recorded: the next run continues from it (chat_id). "
                   + "'Save *' = the latest run recorded an exchange that is not kept yet", async () => {
                const name = chatName(), last = lastTurn();
                if (!name) {
                    toast("info", "Save", "Nothing is recorded without a chat name: press New, then run the node.");
                    return;
                }
                if (!last || last === chatId()) {
                    toast("info", "Save", "Nothing new to save: run the node first.");
                    return;
                }
                try {
                    await postHead(name, last);
                    if (idWidget) setWidgetValue(node, idWidget, last);
                    refreshSave();
                    toast("success", "Chat saved", `Exchange ${last} of "${name}": the next run continues from it`);
                } catch (e) {
                    toast("error", "Save chat failed", String(e.message ?? e));
                }
            }],
            Pick: ["Choose the exchange of this chat the next run continues from", async (e) => {
                const name = chatName();
                if (!name) {
                    toast("info", "Pick", "No chat name: press New or Load first.");
                    return;
                }
                let tree;
                try { tree = await fetchTree(name); } catch (err) { toast("error", "Pick", String(err.message ?? err)); return; }
                if (!tree.nodes?.length) {
                    toast("info", "Pick", `The chat "${name}" has no exchanges yet: run the node first.`);
                    return;
                }
                showPickPopup(e, name, tree, chatId(), (id) => {
                    if (idWidget) setWidgetValue(node, idWidget, id);
                    setLastTurn(name, id);                  // nothing new to save until the next run
                });
            }],
        };
        const buttons = {};
        for (const [label, [title, action]] of Object.entries(actions)) {
            const b = document.createElement("button");
            b.type = "button";
            b.textContent = label;
            b.title = title;
            b.onclick = (e) => { e.stopPropagation(); action(e); };
            (label === "Pick" ? pickRow : row).append(b);
            buttons[label] = b;
        }
        const pickLabel = document.createElement("span");
        pickLabel.className = "ntx-oai-pick-label";
        const pickId = document.createElement("span");
        pickId.className = "ntx-oai-pick-id";
        buttons.Pick.classList.add("ntx-oai-pick-button");
        buttons.Pick.replaceChildren(pickLabel, pickId);
        const pickTitle = buttons.Pick.title;

        // Pick shows chat_id; 'Save *' while the latest run's exchange is not chat_id
        const refreshSave = () => {
            const last = lastTurn(), id = chatId();
            buttons.Save.textContent = last && last !== id ? "Save *" : "Save";
            pickLabel.textContent = id ? "Pick:" : "Pick: new root";
            // a long id is cut at its start (see the CSS): its end tells the branches apart. The marks keep it left to right
            pickId.textContent = id ? `\u200E${id}\u200E` : "";
            buttons.Pick.title = `${id ? `Current exchange: ${id}` : "No current exchange: the next run starts a new root"}\n${pickTitle}`;
        };
        const onExecuted = node.onExecuted;
        node.onExecuted = function (output) {
            const r = onExecuted?.apply(this, arguments);
            const turn = output?.ntx_turn?.[0];
            if (turn?.id) {
                // a run with an empty chat_id on a linear chat continued from its last message: show where
                if (idWidget && !chatId() && turn.parent && turn.chat === chatName()) setWidgetValue(node, idWidget, turn.parent);
                setLastTurn(turn.chat, turn.id);
            }
            return r;
        };
        const rowWidget = node.addDOMWidget("chat_buttons", "NTX_CHAT_BUTTONS", panel, {
            serialize: false, hideOnZoom: false, margin: 4,
            getValue: () => "", setValue: () => {},
            getMinHeight: () => BUTTONS_HEIGHT, getMaxHeight: () => BUTTONS_HEIGHT,
        });
        rowWidget.serialize = false;
        if (idWidget) {
            // a chat name typed by hand: chat_id follows that chat's saved exchange, not the previous chat's
            const nameCallback = nameWidget.callback;
            let timer;
            nameWidget.callback = function (...args) {
                const r = nameCallback?.apply(this, args);
                clearTimeout(timer);
                const name = chatName();
                timer = setTimeout(async () => {
                    if (chatName() !== name) return;
                    let head = "";
                    if (name) { try { head = (await fetchTree(name)).head ?? ""; } catch { /* an invalid name fails at run time */ } }
                    if (chatName() === name && chatId() !== head) setWidgetValue(node, idWidget, head);
                    refreshSave();
                }, 400);
                return r;
            };

            idWidget.hidden = true;                          // shown on the Pick button; not saved, so set at every creation
            const callback = idWidget.callback;
            idWidget.callback = function (...args) {
                const r = callback?.apply(this, args);
                refreshSave();
                return r;
            };
        }

        // the video settings came after chat_name, and chat_id after them: kept in that order (below the buttons),
        // so the positional widget values of older workflows (..., extra_body, chat_name, video_fps, parsed_fps) still match.
        // video_max_frames came last of all; chat_id is hidden, so it shows right under parsed_fps
        for (const name of ["video_fps", "parsed_fps", "chat_id", "video_max_frames"]) {
            const w = node.widgets.find((w) => w.name === name);
            if (!w) continue;
            node.widgets.splice(node.widgets.indexOf(w), 1);
            node.widgets.push(w);
        }

        refreshSave();                                       // a new node has no configure step to fill the Pick label
        node.setSize([node.size[0], Math.max(node.size[1], node.computeSize()[1])]);
    },
});

const BUTTONS_HEIGHT = 52;                            // two rows of 24 px, 4 px apart
const CSS = `
.ntx-oai-chat-panel { display:flex; flex-direction:column; gap:4px; width:100%; height:100%; box-sizing:border-box; }
.ntx-oai-chat-buttons { display:flex; gap:4px; width:100%; flex:1; min-height:0; box-sizing:border-box; }
.ntx-oai-chat-buttons button { flex:1; min-width:0; border:1px solid var(--border-color, #3a4150); border-radius:6px;
    background:var(--comfy-input-bg, #1e232c); color:var(--input-text, #c8cfda); font-size:12px; cursor:pointer; }
.ntx-oai-chat-buttons button:hover { filter:brightness(1.3); }
.ntx-oai-chat-buttons .ntx-oai-pick-button { display:flex; align-items:center; justify-content:center; gap:5px; padding:0 8px; }
.ntx-oai-pick-label { flex:none; }
.ntx-oai-pick-id { min-width:0; overflow:hidden; white-space:nowrap; text-overflow:ellipsis; direction:rtl;
    font-family:monospace; color:#9cf; }
.ntx-oai-pick { position:fixed; z-index:10000; width:560px; max-width:90vw; max-height:60vh; overflow-y:auto;
    background:var(--comfy-menu-bg, #202020); color:var(--input-text, #c8cfda); border:1px solid var(--border-color, #3a4150);
    border-radius:6px; box-shadow:0 4px 16px #0008; font-size:12px; font-family:sans-serif; padding:4px 0; }
.ntx-oai-pick-head { padding:4px 8px 6px; opacity:.6; font-size:11px; border-bottom:1px solid var(--border-color, #3a4150); }
.ntx-oai-pick-row { padding:3px 8px; cursor:pointer; border-left:3px solid transparent; }
.ntx-oai-pick-row:hover { background:rgba(255,255,255,.08); }
.ntx-oai-pick-row.current { border-left-color:#6af; background:rgba(80,140,255,.15); }
.ntx-oai-pick-title, .ntx-oai-pick-sub { white-space:nowrap; overflow:hidden; text-overflow:ellipsis; }
.ntx-oai-pick-sub { opacity:.6; font-size:11px; }
.ntx-oai-dup-overlay { position:fixed; inset:0; z-index:10000; background:#0006; display:flex; align-items:center; justify-content:center; }
.ntx-oai-dup { width:720px; max-width:92vw; height:80vh; display:flex; flex-direction:column; gap:8px; padding:12px;
    background:var(--comfy-menu-bg, #202020); color:var(--input-text, #c8cfda); border:1px solid var(--border-color, #3a4150);
    border-radius:8px; box-shadow:0 6px 24px #000a; font-size:12px; font-family:sans-serif; box-sizing:border-box; }
.ntx-oai-dup-title { font-size:14px; font-weight:600; }
.ntx-oai-dup-info { white-space:pre-line; opacity:.65; font-size:11px; }
.ntx-oai-dup-field { display:flex; flex-direction:column; gap:3px; flex:1; min-height:0; }
.ntx-oai-dup-field span { opacity:.75; }
.ntx-oai-dup-field textarea { flex:1; min-height:60px; resize:none; box-sizing:border-box; padding:6px; font-size:12px;
    font-family:sans-serif; background:var(--comfy-input-bg, #1e232c); color:var(--input-text, #c8cfda);
    border:1px solid var(--border-color, #3a4150); border-radius:4px; }
.ntx-oai-dup-buttons { display:flex; justify-content:flex-end; gap:6px; }
.ntx-oai-dup-buttons button { padding:4px 14px; border:1px solid var(--border-color, #3a4150); border-radius:6px; cursor:pointer;
    background:var(--comfy-input-bg, #1e232c); color:var(--input-text, #c8cfda); font-size:12px; }
.ntx-oai-dup-buttons button:hover { filter:brightness(1.3); }
.ntx-oai-dup-buttons .ntx-oai-dup-ok { border-color:#6af; }
`;
let cssInjected = false;
function injectCss() {
    if (cssInjected) return;
    cssInjected = true;
    const style = document.createElement("style");
    style.textContent = CSS;
    document.head.append(style);
}
