// CREATED WITH CLAUDE
//
// Chat panel of the NTX LLM Chat node. The conversation lives on the server (one file per chat
// name); this panel only shows it, sends new messages through the llm_chat/* routes and streams
// the answers in. Nothing of the conversation is stored in the workflow besides the chat name.

import { app } from "../../../scripts/app.js";
import { api } from "../../../scripts/api.js";

import { ADDON_PREFIX, API_PREFIX } from "./config.js";
import { newChatName, pickChat, pickModel, toast, uniqueChatName } from "./llm_openai.js";

const NODE_ID = ADDON_PREFIX + "LLMChat";
const SETTINGS = ["base_url", "api_key", "model", "system_prompt", "temperature", "max_tokens", "max_turns",
                  "split_thinking", "seed", "max_image_size", "image_format", "timeout", "extra_body"];
// pasted images go next to the chats, in input/ntx_llm_chats. Older conversations may point to the temp
// folder, which ComfyUI empties at every startup: those images show as "no longer available"
const UPLOAD_SUBFOLDER = "ntx_llm_chats";
const UPLOAD_TYPE = "input";
const PANEL_MIN_HEIGHT = 340;

const CSS = `
.ntx-chat { display:flex; flex-direction:column; gap:4px; height:100%; box-sizing:border-box; font-size:12px;
    color:var(--input-text); font-family:sans-serif; }
.ntx-chat-bar { display:flex; gap:4px; align-items:center; }
.ntx-chat-bar .ntx-chat-name { flex:1; overflow:hidden; text-overflow:ellipsis; white-space:nowrap; opacity:.75; }
.ntx-chat-bar .ntx-chat-notice { white-space:nowrap; color:#8c8; transition:opacity .6s; }
.ntx-chat-bar .ntx-chat-notice.ntx-chat-fade { opacity:0; }
.ntx-chat button { background:var(--comfy-input-bg); color:var(--input-text); border:1px solid var(--border-color);
    border-radius:4px; padding:2px 8px; cursor:pointer; font-size:12px; }
.ntx-chat button:hover { filter:brightness(1.25); }
.ntx-chat button:disabled { opacity:.4; cursor:default; }
.ntx-chat-log { flex:1; min-height:80px; overflow-y:auto; background:var(--comfy-input-bg); border:1px solid var(--border-color);
    border-radius:4px; padding:6px; display:flex; flex-direction:column; gap:6px; }
.ntx-chat-empty { opacity:.5; text-align:center; margin:auto; }
.ntx-chat-msg { border-radius:6px; padding:4px 8px; max-width:92%; }
.ntx-chat-msg.user { align-self:flex-end; background:rgba(80,140,255,.18); }
.ntx-chat-msg.assistant { align-self:flex-start; background:rgba(255,255,255,.06); }
.ntx-chat-head { display:flex; gap:6px; align-items:center; font-size:10px; opacity:.6; }
.ntx-chat-head .ntx-chat-who { flex:1; }
.ntx-chat-head span.ntx-chat-act { cursor:pointer; opacity:.8; }
.ntx-chat-head span.ntx-chat-act:hover { opacity:1; text-decoration:underline; }
.ntx-chat-text { white-space:pre-wrap; word-break:break-word; user-select:text; }
.ntx-chat-msg details { font-size:11px; opacity:.7; margin-bottom:2px; }
.ntx-chat-msg details div { white-space:pre-wrap; word-break:break-word; max-height:200px; overflow-y:auto; }
.ntx-chat-imgs { display:flex; flex-wrap:wrap; gap:4px; margin-bottom:2px; }
.ntx-chat-imgs img { max-height:72px; max-width:120px; border-radius:3px; object-fit:contain; background:#0003; }
.ntx-chat-gone { font-size:10px; opacity:.6; padding:4px 6px; border:1px dashed var(--border-color); border-radius:3px; }
.ntx-chat-stopped, .ntx-chat-error { font-size:10px; color:#e88; }
.ntx-chat-attach { display:flex; flex-wrap:wrap; gap:4px; }
.ntx-chat-attach:empty { display:none; }
.ntx-chat-attach div { position:relative; }
.ntx-chat-attach img { height:48px; border-radius:3px; }
.ntx-chat-attach span { position:absolute; top:-4px; right:-4px; background:#000a; border-radius:8px; width:14px; height:14px;
    line-height:13px; text-align:center; cursor:pointer; font-size:10px; }
.ntx-chat-compose { display:flex; gap:4px; align-items:stretch; }
.ntx-chat-compose textarea { flex:1; resize:none; height:54px; background:var(--comfy-input-bg); color:var(--input-text);
    border:1px solid var(--border-color); border-radius:4px; padding:4px; font-size:12px; font-family:sans-serif; }
.ntx-chat-compose .ntx-chat-btns { display:flex; flex-direction:column; gap:4px; }
.ntx-chat.dragover .ntx-chat-log { outline:2px dashed var(--border-color); }
`;

function injectCss() {
    if (document.getElementById("ntx-llm-chat-css")) return;
    const style = document.createElement("style");
    style.id = "ntx-llm-chat-css";
    style.textContent = CSS;
    document.head.appendChild(style);
}

function el(tag, cls, text) {
    const e = document.createElement(tag);
    if (cls) e.className = cls;
    if (text !== undefined) e.textContent = text;
    return e;
}

// same rule as the server (llm_chat.py CHAT_NAME_RE)
function isValidName(name) {
    return /^[\w][\w .\-]{0,99}$/u.test(name) && !name.endsWith(".");
}

function isNodeAlive(node) {
    return !!node?.graph && node.graph.getNodeById(node.id) === node;
}

function viewUrl(ref) {
    const q = new URLSearchParams({ filename: ref.filename, subfolder: ref.subfolder ?? "", type: ref.type ?? "input" });
    return api.apiURL(`/view?${q}`);
}

async function jsonOrThrow(response) {
    const data = await response.json().catch(() => ({}));
    if (!response.ok || data.error) throw new Error(data.error ?? `HTTP ${response.status}`);
    return data;
}

class ChatPanel {
    constructor(node) {
        this.node = node;
        this.turns = [];
        this.pending = [];        // uploaded images waiting to be sent: {filename, subfolder, type}
        this.live = null;         // the answer being streamed: {text, reasoning}
        this.error = "";
        this.controller = null;
        this.loadedName = null;
        this.readOnly = false;    // a chat with branches, made by an OpenAI Compatible Chat node: shown, not changed
        this.collecting = 0;      // time 'Collect media' queued this node; its next UI output is attached
        this.build();
    }

    widget(name) { return this.node.widgets?.find((w) => w.name === name); }
    get name() { return String(this.widget("chat_name")?.value ?? "").trim(); }
    get busy() { return !!this.controller; }

    setName(name) {
        const w = this.widget("chat_name");
        if (!w) return;
        w.value = name;
        w.callback?.(name);
        this.node.setDirtyCanvas(true, true);
        this.load();
    }

    settings() {
        const s = {};
        for (const key of SETTINGS) s[key] = this.widget(key)?.value;
        return s;
    }

    // ----- DOM -------------------------------------------------------------------------------------------------------

    build() {
        injectCss();
        const root = this.root = el("div", "ntx-chat");

        const bar = el("div", "ntx-chat-bar");
        this.nameLabel = el("div", "ntx-chat-name");
        const btnNew = el("button", "", "New");
        btnNew.title = "Start a new conversation (the current one stays saved)";
        btnNew.onclick = async () => this.setName(await uniqueChatName([this.name]));
        const btnOpen = el("button", "", "Open…");
        btnOpen.title = "Switch to another saved conversation";
        btnOpen.onclick = (e) => this.openMenu(e);
        this.btnClear = el("button", "", "Clear");
        this.btnClear.title = "Delete every message of this conversation";
        this.btnClear.onclick = () => this.clear();
        this.notice = el("div", "ntx-chat-notice");
        bar.append(this.nameLabel, this.notice, btnNew, btnOpen, this.btnClear);

        this.log = el("div", "ntx-chat-log");

        this.attach = el("div", "ntx-chat-attach");

        const compose = el("div", "ntx-chat-compose");
        this.input = el("textarea");
        this.input.placeholder = "Message… (Enter = send, Shift+Enter = new line; paste or drop images)";
        const btns = el("div", "ntx-chat-btns");
        this.btnSend = el("button", "", "Send");
        this.btnSend.onclick = () => (this.busy ? this.stop() : this.send());
        const btnImage = el("button", "", "Image…");
        btnImage.title = "Attach images";
        const file = el("input");
        file.type = "file";
        file.accept = "image/*";
        file.multiple = true;
        file.style.display = "none";
        file.onchange = () => { this.addFiles([...file.files]); file.value = ""; };
        btnImage.onclick = () => file.click();
        this.btnCollect = el("button", "", "Collect media");
        this.btnCollect.title = "Run this node with what feeds its image inputs, and attach the images to the message";
        this.btnCollect.onclick = () => this.collect();
        btns.append(this.btnSend, btnImage, this.btnCollect, file);
        compose.append(this.input, btns);

        root.append(bar, this.log, this.attach, compose);

        // keep typing, scrolling and pasting inside the panel instead of reaching the canvas
        for (const type of ["keydown", "keyup", "keypress"]) this.input.addEventListener(type, (e) => e.stopPropagation());
        this.input.addEventListener("keydown", (e) => {
            if (e.key === "Enter" && !e.shiftKey && !e.isComposing) {
                e.preventDefault();
                if (!this.busy) this.send();
            }
        });
        this.input.addEventListener("paste", (e) => {
            const files = [...(e.clipboardData?.files ?? [])].filter((f) => f.type.startsWith("image/"));
            e.stopPropagation();
            if (files.length) {
                e.preventDefault();
                this.addFiles(files);
            }
        });
        this.log.addEventListener("wheel", (e) => e.stopPropagation(), { passive: true });
        root.addEventListener("dragover", (e) => {
            if ([...(e.dataTransfer?.types ?? [])].includes("Files")) {
                e.preventDefault();
                e.stopPropagation();
                root.classList.add("dragover");
            }
        });
        root.addEventListener("dragleave", () => root.classList.remove("dragover"));
        root.addEventListener("drop", (e) => {
            root.classList.remove("dragover");
            const files = [...(e.dataTransfer?.files ?? [])].filter((f) => f.type.startsWith("image/"));
            if (files.length) {
                e.preventDefault();
                e.stopPropagation();
                this.addFiles(files);
            }
        });
    }

    render() {
        if (!isNodeAlive(this.node)) return;
        this.nameLabel.textContent = this.name || "(no chat name)";
        this.nameLabel.title = this.name;
        this.btnSend.textContent = this.busy ? "Stop" : "Send";
        this.btnSend.disabled = this.readOnly && !this.busy;
        this.btnSend.title = this.readOnly ? "This chat has branches (made by an OpenAI Compatible Chat node): it can only be read here" : "";
        // stays clickable while collecting: a run rejected before it starts reports nothing back
        this.btnCollect.textContent = this.collecting ? "Collecting…" : "Collect media";
        this.btnClear.disabled = this.busy || this.readOnly || this.turns.length === 0;

        const atBottom = this.log.scrollHeight - this.log.scrollTop - this.log.clientHeight < 30;
        this.log.replaceChildren();
        if (this.turns.length === 0 && !this.live && !this.error) {
            this.log.append(el("div", "ntx-chat-empty", "No messages yet"));
        }
        const lastAssistant = this.turns.map((t) => t.role).lastIndexOf("assistant");
        this.turns.forEach((turn, i) => this.log.append(this.renderTurn(turn, i, i === lastAssistant && i === this.turns.length - 1)));
        if (this.live) {
            this.log.append(this.renderTurn({ role: "assistant", text: this.live.text || "…", reasoning: this.live.reasoning }, -1, false));
        }
        if (this.readOnly) this.log.append(el("div", "ntx-chat-stopped",
            "Read only: this chat has branches (made by an OpenAI Compatible Chat node); shown down to its saved exchange."));
        if (this.error) this.log.append(el("div", "ntx-chat-error", this.error));
        if (atBottom) this.log.scrollTop = this.log.scrollHeight;   // follow the answer unless scrolled up

        this.attach.replaceChildren(...this.pending.map((ref, i) => {
            const box = el("div");
            const img = el("img");
            img.src = viewUrl(ref);
            img.title = ref.filename;
            const x = el("span", "", "✕");
            x.title = "Remove";
            x.onclick = () => { this.pending.splice(i, 1); this.render(); };
            box.append(img, x);
            return box;
        }));
    }

    renderTurn(turn, index, isLastAnswer) {
        const msg = el("div", `ntx-chat-msg ${turn.role}`);
        const head = el("div", "ntx-chat-head");
        head.append(el("span", "ntx-chat-who", turn.role === "user" ? "You" : (turn.model || "Assistant")));
        if (index >= 0) {
            const action = (label, title, fn) => {
                const a = el("span", "ntx-chat-act", label);
                a.title = title;
                a.onclick = fn;
                head.append(a);
            };
            action("copy", "Copy the text", () => navigator.clipboard?.writeText(turn.text));
            if (!this.busy && !this.readOnly) {
                if (isLastAnswer) action("regenerate", "Ask again for this answer", () => this.send(true));
                if (turn.role === "user" && index === this.turns.length - 1) action("retry", "Ask for an answer to this message", () => this.send(true));
                action("delete", "Delete this message", () => this.deleteTurn(index));
            }
        }
        msg.append(head);

        if (turn.images?.length) {
            const imgs = el("div", "ntx-chat-imgs");
            for (const ref of turn.images) {
                const img = el("img");
                img.src = viewUrl(ref);
                img.title = ref.label ? `${ref.label}\n${ref.filename}` : ref.filename;
                img.onerror = () => img.replaceWith(el("div", "ntx-chat-gone", "image no longer available"));
                imgs.append(img);
            }
            msg.append(imgs);
        }
        if (turn.reasoning) {
            const details = el("details");
            details.append(el("summary", "", "Reasoning"), el("div", "", turn.reasoning));
            details.open = index < 0 && !this.live?.text;   // open while the model is still thinking
            msg.append(details);
        }
        msg.append(el("div", "ntx-chat-text", turn.text));
        if (turn.stopped) msg.append(el("div", "ntx-chat-stopped", "stopped"));
        return msg;
    }

    // ----- SERVER ----------------------------------------------------------------------------------------------------

    async load() {
        const name = this.name;
        this.error = "";
        this.readOnly = false;
        if (!isValidName(name)) {
            this.turns = [];
            this.error = name ? `Invalid chat name "${name}"` : "";
            this.loadedName = null;
            this.render();
            return;
        }
        try {
            const data = await jsonOrThrow(await api.fetchApi(`/${API_PREFIX}/llm_chat/load?name=${encodeURIComponent(name)}`));
            if (name !== this.name) return;     // renamed meanwhile
            this.turns = data.turns ?? [];
            this.readOnly = !!data.read_only;
            this.loadedName = name;
        } catch (e) {
            this.turns = [];
            this.error = String(e.message ?? e);
        }
        this.render();
        this.log.scrollTop = this.log.scrollHeight;   // a freshly opened conversation shows its latest messages
        requestAnimationFrame(() => { this.log.scrollTop = this.log.scrollHeight; });   // again once images have a size
    }

    async save(turns) {
        const data = await jsonOrThrow(await api.fetchApi(`/${API_PREFIX}/llm_chat/save`, {
            method: "POST",
            headers: { "Content-Type": "application/json" },
            body: JSON.stringify({ name: this.name, turns }),
        }));
        this.turns = data.turns ?? [];
        this.render();
    }

    async deleteTurn(index) {
        const turns = this.turns.filter((_, i) => i !== index);
        try { await this.save(turns); } catch (e) { toast("error", "Chat", String(e.message ?? e)); }
    }

    async clear() {
        if (!confirm(`Delete every message of the chat "${this.name}"?`)) return;
        try { await this.save([]); } catch (e) { toast("error", "Chat", String(e.message ?? e)); }
    }

    openMenu(event) {
        pickChat(event, (name) => this.setName(name));
    }

    async addFiles(files) {
        for (const file of files) {
            try {
                const body = new FormData();
                body.append("image", file, file.name || "pasted.png");
                body.append("subfolder", UPLOAD_SUBFOLDER);
                body.append("type", UPLOAD_TYPE);
                const data = await jsonOrThrow(await api.fetchApi("/upload/image", { method: "POST", body }));
                this.pending.push({ filename: data.name, subfolder: data.subfolder ?? UPLOAD_SUBFOLDER, type: data.type ?? UPLOAD_TYPE });
            } catch (e) {
                toast("error", "Image upload failed", String(e.message ?? e));
            }
        }
        this.render();
    }

    async collect() {
        const node = this.node;
        if (!node.inputs?.some((input) => input.name?.startsWith("image") && input.link != null)) {
            toast("info", "Collect media", "Connect an image to one of the image inputs first.");
            return;
        }
        if (node.graph !== app.rootGraph) {
            toast("warn", "Collect media", "Only works for a node on the main graph, not inside a subgraph.");
            return;
        }
        this.collecting = Date.now();
        this.render();
        try {
            // partial execution: only this output node and the nodes it depends on
            await app.queuePrompt(0, 1, [String(node.id)]);
        } catch (e) {
            this.collecting = 0;
            this.render();
            toast("error", "Collect media", String(e.message ?? e));
        }
    }

    onExecuted(output) {
        if (!this.collecting) return;            // a normal run: its images are not for the message
        this.collecting = 0;
        const media = (output?.ntx_media ?? []).filter((ref) => ref?.filename);
        const known = new Set(this.pending.map((ref) => `${ref.type}/${ref.subfolder}/${ref.filename}`));
        for (const ref of media) {
            const key = `${ref.type}/${ref.subfolder}/${ref.filename}`;
            if (!known.has(key)) { known.add(key); this.pending.push({ filename: ref.filename, subfolder: ref.subfolder ?? "", type: ref.type ?? "input" }); }
        }
        this.showNotice(media.length === 1 ? "1 image collected" : `${media.length} images collected`);
        this.render();
    }

    // a short message after the chat name, fading out after a few seconds
    showNotice(text) {
        clearTimeout(this.noticeTimer);
        this.notice.textContent = text;
        this.notice.classList.remove("ntx-chat-fade");
        this.noticeTimer = setTimeout(() => {
            this.notice.classList.add("ntx-chat-fade");
            // then give its width back to the chat name
            this.noticeTimer = setTimeout(() => { this.notice.textContent = ""; }, 700);
        }, 5000);
    }

    collectFailed() {
        if (!this.collecting) return;
        this.collecting = 0;
        this.render();
    }

    async send(regenerate = false) {
        if (this.busy || this.readOnly) return;
        if (!isValidName(this.name)) {
            if (this.name) { toast("error", "Chat", `Invalid chat name "${this.name}"`); return; }
            this.widget("chat_name").value = newChatName();   // no name yet: start a new chat
        }
        const text = this.input.value;
        const images = [...this.pending];
        if (!regenerate && !text.trim() && images.length === 0) return;

        this.error = "";
        if (regenerate) {
            while (this.turns.length && this.turns.at(-1).role === "assistant") this.turns.pop();
        } else {
            this.turns.push({ role: "user", text, images });
            this.input.value = "";
            this.pending = [];
        }
        this.live = { text: "", reasoning: "" };
        this.controller = new AbortController();
        this.render();

        let finished = false;
        try {
            const response = await api.fetchApi(`/${API_PREFIX}/llm_chat/send`, {
                method: "POST",
                headers: { "Content-Type": "application/json" },
                body: JSON.stringify({ name: this.name, settings: this.settings(), text, images, regenerate }),
                signal: this.controller.signal,
                timeoutMs: null,          // the answer can take minutes: no header timeout
                skipStatusRetry: true,    // never send the same message twice
            });
            if (!response.ok) await jsonOrThrow(response);

            const reader = response.body.getReader();
            const decoder = new TextDecoder();
            let buffer = "";
            for (;;) {
                const { value, done } = await reader.read();
                if (done) break;
                buffer += decoder.decode(value, { stream: true });
                let nl;
                while ((nl = buffer.indexOf("\n")) >= 0) {
                    const line = buffer.slice(0, nl).trim();
                    buffer = buffer.slice(nl + 1);
                    if (line) finished = this.onEvent(JSON.parse(line)) || finished;
                }
            }
            if (!finished) this.error = "The connection closed before the answer was complete.";
        } catch (e) {
            if (e.name === "AbortError") {
                // the server keeps what arrived, marked as stopped: show it as it will be reloaded
                if (this.live?.text || this.live?.reasoning) {
                    this.turns.push({ role: "assistant", text: this.live.text, reasoning: this.live.reasoning, stopped: true });
                }
                setTimeout(() => !this.busy && this.load(), 1500);
            } else {
                this.error = String(e.message ?? e);
            }
        } finally {
            this.live = null;
            this.controller = null;
            this.render();
        }
    }

    onEvent(event) {
        switch (event.t) {
            case "content": this.live.text += event.d; break;
            case "reasoning": this.live.reasoning += event.d; break;
            case "warning": toast("warn", "Chat", event.d); return false;
            case "done": this.turns = event.turns ?? this.turns; this.live = null; this.render(); return true;
            case "error": this.turns = event.turns ?? this.turns; this.error = event.d; return true;
        }
        this.render();
        return false;
    }

    stop() {
        this.controller?.abort();
    }
}

app.registerExtension({
    name: API_PREFIX + ".llm_chat",

    async nodeCreated(node) {
        if (node.comfyClass !== NODE_ID) return;

        const panel = new ChatPanel(node);
        node.__ntxChat = panel;

        // appended after every real widget, so widgets_values restore is unaffected
        const button = node.addWidget("button", "List models", null, () => {
            pickModel(node, window.event ?? app.canvas.last_mouse_event);
        });
        button.serialize = false;
        const panelWidget = node.addDOMWidget("chat_panel", "NTX_LLM_CHAT", panel.root, {
            serialize: false,
            getMinHeight: () => PANEL_MIN_HEIGHT,
        });
        panelWidget.serialize = false;   // the option alone still leaves an empty entry in widgets_values

        const nameWidget = panel.widget("chat_name");
        if (nameWidget) {
            const callback = nameWidget.callback;
            let timer;
            nameWidget.callback = function (...args) {
                const r = callback?.apply(this, args);
                clearTimeout(timer);
                timer = setTimeout(() => panel.name !== panel.loadedName && panel.load(), 400);
                return r;
            };
        }

        // widgets_values of a loaded workflow are applied after nodeCreated: decide on the name afterwards
        setTimeout(() => {
            if (!isNodeAlive(node)) return;
            if (nameWidget && !String(nameWidget.value ?? "").trim()) nameWidget.value = newChatName();
            node.setSize([Math.max(node.size[0], 460), Math.max(node.size[1], node.computeSize()[1])]);
            panel.load();
        }, 0);

        const onRemoved = node.onRemoved;
        node.onRemoved = function (...args) {
            panel.stop();
            return onRemoved?.apply(this, args);
        };

        const onExecuted = node.onExecuted;
        node.onExecuted = function (output) {
            const r = onExecuted?.apply(this, arguments);
            panel.onExecuted(output);
            return r;
        };
    },

    setup() {
        // a failed or interrupted run never reports the node's output: release the 'Collect media' button
        const release = () => {
            for (const node of app.rootGraph?.nodes ?? []) node.__ntxChat?.collectFailed();
        };
        api.addEventListener("execution_error", release);
        api.addEventListener("execution_interrupted", release);
    },
});
