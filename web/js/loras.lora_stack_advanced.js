// CREATED WITH CLAUDE SONNET 4.6 - copied from loras.lora_stack.js for LoraStackAdvanced (kept separate on purpose)

import { app } from "../../../scripts/app.js";

import { ADDON_PREFIX, API_PREFIX } from './config.js';
import { registerNodeMenu } from './menu.js';

// ── Styles ────────────────────────────────────────────────────────────────────

const CSS = `
.clla-wrap {
    display: flex;
    flex-direction: column;
    gap: 2px;
    padding: 4px 6px 6px;
    box-sizing: border-box;
    width: 100%;
    overflow: hidden;
    font-family: sans-serif;
    font-size: 12px;
}

.clla-row {
    display: flex;
    align-items: center;
    gap: 4px;
    padding: 2px 3px;
    border-radius: 4px;
    min-height: 26px;
}

.clla-row:hover {
    background: rgba(255, 255, 255, 0.05);
}

/* Toggle switch */
.clla-toggle {
    flex: 0 0 30px;
    height: 17px;
    position: relative;
    cursor: pointer;
    display: inline-block;
}

.clla-toggle input {
    position: absolute;
    opacity: 0;
    width: 0;
    height: 0;
}

.clla-knob {
    position: absolute;
    inset: 0;
    background: #555;
    border-radius: 17px;
    transition: background 0.15s;
}

.clla-knob::after {
    content: "";
    position: absolute;
    left: 2px;
    top: 2px;
    width: 13px;
    height: 13px;
    background: #bbb;
    border-radius: 50%;
    transition: transform 0.15s;
}

.clla-toggle input:checked ~ .clla-knob {
    background: #4a90d9;
}

.clla-toggle input:checked ~ .clla-knob::after {
    transform: translateX(13px);
}

/* LoRA name combo */
.clla-name {
    flex: 1 1 0;
    min-width: 0;
    width: 0;           /* let flexbox determine width, not content */
    height: 22px;
    background: var(--comfy-input-bg, #1a1a1a);
    color: var(--input-text, #ccc);
    border: 1px solid #444;
    border-radius: 3px;
    padding: 0 4px;
    font-size: 11px;
    overflow: hidden;
}

/* Strength label (M / C) */
.clla-lbl {
    flex: 0 0 auto;
    font-size: 10px;
    color: #777;
    user-select: none;
}

/* ── Pill number widget ───────────────────────────────────────────────────── */
.clla-num {
    flex: 0 1 84px;     /* allow shrinking when space is tight */
    min-width: 52px;
    display: flex;
    align-items: center;
    height: 22px;
    background: #2b2b2b;
    border-radius: 11px;
    overflow: hidden;
    user-select: none;
}

.clla-num-arrow {
    flex: 0 0 20px;
    height: 100%;
    display: flex;
    align-items: center;
    justify-content: center;
    font-size: 9px;
    color: #666;
    cursor: pointer;
    transition: color 0.1s, background 0.1s;
}

.clla-num-arrow:hover {
    color: #ddd;
    background: rgba(255, 255, 255, 0.08);
}

.clla-num-disp {
    flex: 1;
    text-align: center;
    font-size: 11px;
    color: #ccc;
    cursor: ew-resize;
    white-space: nowrap;
    overflow: hidden;
    line-height: 22px;
}

.clla-num input.clla-num-edit {
    width: 100%;
    background: none;
    border: none;
    outline: none;
    color: #ccc;
    font-size: 11px;
    text-align: center;
    padding: 0;
    cursor: text;
    line-height: 22px;
}

.clla-row.off {
    opacity: 0.45;
}

/* Drag handle */
.clla-drag {
    flex: 0 0 14px;
    display: flex;
    align-items: center;
    justify-content: center;
    color: #666;
    cursor: grab;
    font-size: 12px;
    line-height: 1;
    user-select: none;
}

.clla-drag:hover {
    color: #fff;
}

.clla-drag:active {
    cursor: grabbing;
}

.clla-row.clla-dragging {
    opacity: 0.4;
}

/* drop position indicators (set during a drag-over) */
.clla-row.clla-drop-before {
    box-shadow: 0 -2px 0 0 #4a90d9;
}

.clla-row.clla-drop-after {
    box-shadow: 0 2px 0 0 #4a90d9;
}

/* name pill warnings: file missing from the loras folder / duplicate row */
.clla-dd-wrap.clla-missing {
    box-shadow: inset 0 0 0 1px #c05555;
}

.clla-dd-wrap.clla-dup {
    box-shadow: inset 0 0 0 1px #c9a13b;
}

/* Common-strength header row */
.clla-header {
    display: flex;
    align-items: center;
    gap: 6px;
    padding: 2px 3px 5px;
    margin-bottom: 1px;
    border-bottom: 1px solid #333;
}

.clla-header-lbl {
    font-size: 11px;
    color: #999;
    user-select: none;
}

/* Add button */
.clla-add {
    margin-top: 3px;
    padding: 3px 0;
    background: #2a2a2a;
    color: #bbb;
    border: 1px solid #444;
    border-radius: 3px;
    cursor: pointer;
    font-size: 11px;
    width: 100%;
    text-align: center;
}

.clla-add:hover {
    background: #3a3a3a;
    color: #eee;
}

/* Context menu */
.clla-ctx-menu {
    position: fixed;
    background: #1e1e1e;
    border: 1px solid #555;
    border-radius: 4px;
    padding: 3px 0;
    z-index: 99999;
    min-width: 130px;
    box-shadow: 0 4px 14px rgba(0, 0, 0, 0.7);
    font-family: sans-serif;
    font-size: 12px;
    color: #ccc;
}

.clla-ctx-item {
    padding: 5px 14px;
    cursor: pointer;
    white-space: nowrap;
}

.clla-ctx-item:hover {
    background: #333;
    color: #fff;
}

.clla-ctx-item.dim {
    color: #555;
    cursor: default;
    pointer-events: none;
}

.clla-ctx-sep {
    height: 1px;
    background: #3a3a3a;
    margin: 3px 0;
}

/* Filterable LoRA name dropdown — pill style matching the number widget */
.clla-dd-wrap {
    flex: 1 1 0;
    min-width: 0;
    width: 0;
    display: flex;
    align-items: center;
    height: 22px;
    background: #2b2b2b;
    border-radius: 11px;
    overflow: hidden;
}

.clla-dd-display {
    flex: 1 1 0;
    min-width: 0;
    height: 100%;
    line-height: 22px;
    background: transparent;
    color: var(--input-text, #ccc);
    border: none;
    padding: 0 2px;
    font-size: 11px;
    overflow: hidden;
    text-overflow: ellipsis;
    white-space: nowrap;
    cursor: pointer;
    user-select: none;
    box-sizing: border-box;
    text-align: left;
}

.clla-dd-arr {
    flex: 0 0 22px;
    height: 100%;
    display: flex;
    align-items: center;
    justify-content: center;
    font-size: 9px;
    color: #666;
    cursor: pointer;
    user-select: none;
    transition: color 0.1s, background 0.1s;
}

.clla-dd-arr:hover {
    color: #ddd;
    background: rgba(255, 255, 255, 0.08);
}

.clla-dd-tree {
    font-size: 11px;
}

.clla-dd-panel {
    position: fixed;
    background: #1e1e1e;
    border: 1px solid #555;
    border-radius: 4px;
    z-index: 99999;
    box-shadow: 0 4px 14px rgba(0, 0, 0, 0.7);
    display: flex;
    flex-direction: column;
    max-height: 260px;
    font-family: sans-serif;
    font-size: 12px;
}

.clla-dd-filter {
    padding: 5px 7px;
    background: #252525;
    border: none;
    border-bottom: 1px solid #444;
    color: #ccc;
    font-size: 11px;
    outline: none;
    flex: 0 0 auto;
}

.clla-dd-list {
    overflow-y: auto;
    flex: 1 1 auto;
}

.clla-dd-item {
    padding: 4px 10px;
    font-size: 11px;
    color: #ccc;
    cursor: pointer;
    white-space: nowrap;
    overflow: hidden;
    text-overflow: ellipsis;
    outline: none;
}

.clla-dd-item:hover,
.clla-dd-item:focus {
    background: #333;
    color: #fff;
}

.clla-dd-item.selected {
    color: #4a90d9;
}

/* ── Tree selector dialog (SHIFT+click on the lora field) ─────────────────── */
.clla-tree-overlay {
    position: fixed;
    inset: 0;
    background: rgba(0, 0, 0, 0.45);
    z-index: 99999;
    display: flex;
    align-items: center;
    justify-content: center;
}

.clla-tree-dlg {
    background: #1e1e1e;
    border: 1px solid #555;
    border-radius: 6px;
    box-shadow: 0 6px 24px rgba(0, 0, 0, 0.8);
    width: 440px;
    max-width: 90vw;
    height: 60vh;
    max-height: 70vh;
    display: flex;
    flex-direction: column;
    font-family: sans-serif;
    font-size: 12px;
    color: #ccc;
}

.clla-tree-title {
    padding: 8px 12px;
    border-bottom: 1px solid #444;
    color: #ddd;
    user-select: none;
    flex: 0 0 auto;
}

.clla-tree-filter {
    flex: 0 0 auto;
    margin: 0;
    padding: 6px 12px;
    background: #252525;
    border: none;
    border-bottom: 1px solid #444;
    color: #ccc;
    font-size: 11px;
    outline: none;
}

.clla-tree-body {
    flex: 1 1 auto;
    overflow: auto;
    padding: 4px 0;
}

.clla-tree-row {
    display: flex;
    align-items: center;
    gap: 4px;
    padding: 3px 8px;
    cursor: pointer;
    white-space: nowrap;
    user-select: none;
}

.clla-tree-row:hover {
    background: #333;
}

.clla-tree-row.selected {
    background: #2a4a6a;
    color: #fff;
}

.clla-tree-caret {
    flex: 0 0 12px;
    font-size: 9px;
    color: #888;
    text-align: center;
}

.clla-tree-folder-lbl {
    color: #d9b44a;
}

.clla-tree-btns {
    display: flex;
    justify-content: flex-end;
    gap: 8px;
    padding: 8px 12px;
    border-top: 1px solid #444;
    flex: 0 0 auto;
}

.clla-tree-btn {
    padding: 4px 16px;
    background: #2a2a2a;
    color: #ccc;
    border: 1px solid #444;
    border-radius: 3px;
    cursor: pointer;
    font-size: 12px;
}

.clla-tree-btn:hover:not(:disabled) {
    background: #3a3a3a;
    color: #fff;
}

.clla-tree-btn.primary {
    background: #2a5a8a;
    border-color: #4a90d9;
}

.clla-tree-btn.primary:hover:not(:disabled) {
    background: #3a6a9a;
}

.clla-tree-btn:disabled {
    opacity: 0.4;
    cursor: default;
}

/* ── Preset dialogs (Save preset / Load preset) ───────────────────────────── */
/* built on the tree dialog's overlay, panel, title and button styles */
.clla-tree-dlg.clla-preset-dlg {
    width: 500px;
    height: auto;
    max-height: 80vh;
}

.clla-tree-dlg.clla-preset-dlg.tall {
    height: 70vh;
}

.clla-preset-step {
    display: flex;
    flex-direction: column;
    gap: 6px;
    padding: 10px 12px;
    flex: 1 1 auto;
    min-height: 0;
}

.clla-preset-lbl {
    font-size: 11px;
    color: #999;
    user-select: none;
}

.clla-preset-input,
.clla-preset-note {
    width: 100%;
    box-sizing: border-box;
    padding: 5px 7px;
    background: #252525;
    color: #ddd;
    border: 1px solid #444;
    border-radius: 3px;
    font-family: sans-serif;
    font-size: 12px;
    outline: none;
}

.clla-preset-input:focus,
.clla-preset-note:focus {
    border-color: #4a90d9;
}

.clla-preset-note {
    resize: vertical;
    min-height: 60px;
}

.clla-preset-msg {
    min-height: 15px;
    font-size: 11px;
    color: #d98a4a;
}

.clla-preset-msg.error {
    color: #d96a6a;
}

.clla-preset-list {
    flex: 1 1 auto;
    min-height: 60px;
    overflow: auto;
    border: 1px solid #3a3a3a;
    border-radius: 3px;
    padding: 2px 0;
}

.clla-preset-row {
    display: flex;
    align-items: center;
    gap: 6px;
    padding: 4px 8px;
    cursor: pointer;
    user-select: none;
}

.clla-preset-row:hover {
    background: #333;
}

.clla-preset-row.selected {
    background: #2a4a6a;
    color: #fff;
}

.clla-preset-row.off .clla-preset-name {
    opacity: 0.55;
}

.clla-preset-name {
    flex: 1 1 auto;
    min-width: 0;
    overflow: hidden;
    text-overflow: ellipsis;
    white-space: nowrap;
}

.clla-preset-badge {
    flex: 0 0 auto;
    padding: 0 6px;
    border-radius: 7px;
    font-size: 10px;
    line-height: 14px;
    background: #444;
    color: #aaa;
}

.clla-preset-badge.on {
    background: #2a5a8a;
    color: #e0eefc;
}

.clla-preset-str {
    flex: 0 0 auto;
    font-size: 11px;
    color: #999;
    font-variant-numeric: tabular-nums;
    white-space: nowrap;
}

.clla-preset-tools {
    display: flex;
    align-items: center;
    gap: 6px;
}

.clla-preset-tools .clla-tree-btn,
.clla-preset-rename .clla-tree-btn {
    padding: 2px 10px;
    font-size: 11px;
}

.clla-preset-rename {
    display: flex;
    align-items: center;
    gap: 6px;
}

.clla-preset-preview {
    flex: 0 1 auto;
    max-height: 35%;
    overflow: auto;
    border-top: 1px solid #3a3a3a;
    padding-top: 6px;
}

.clla-preset-note-view {
    white-space: pre-wrap;
    color: #bbb;
    font-style: italic;
    margin-bottom: 6px;
}

.clla-preset-check {
    display: flex;
    align-items: center;
    gap: 5px;
    user-select: none;
    cursor: pointer;
    font-size: 12px;
}

/* Trigger words button (T), at the end of each row */
.clla-trig {
    flex: 0 0 20px;
    height: 20px;
    padding: 0;
    border: 1px solid #444;
    border-radius: 3px;
    background: var(--comfy-input-bg, #1a1a1a);
    color: #666;
    font-family: serif;
    font-size: 12px;
    font-weight: bold;
    line-height: 18px;
    text-align: center;
    cursor: pointer;
    user-select: none;
}

.clla-trig:hover {
    border-color: #777;
    color: #aaa;
}

.clla-trig.has {
    color: #f0b030;
    border-color: #8a6a20;
}

.clla-trig.has:hover {
    color: #ffc850;
}

/* Trigger words dialog */
.clla-trig-lora {
    overflow: hidden;
    text-overflow: ellipsis;
    white-space: nowrap;
}

.clla-trig-box {
    border: 1px solid #3a3a3a;
    border-radius: 4px;
    padding: 4px 6px 6px;
}

.clla-trig-caption {
    font-size: 10px;
    color: #888;
    letter-spacing: 0.04em;
    margin-bottom: 4px;
    user-select: none;
}

.clla-trig-chips {
    display: flex;
    flex-wrap: wrap;
    gap: 6px;
    max-height: 22vh;
    overflow: auto;
}

.clla-trig-chip {
    max-width: 100%;
    padding: 3px 10px;
    border: 1px solid #4a4a4a;
    border-radius: 12px;
    background: #2a2a2a;
    color: #ccc;
    font-family: sans-serif;
    font-size: 12px;
    text-align: left;
    white-space: normal;
    cursor: pointer;
    user-select: none;
}

.clla-trig-chip:hover {
    border-color: #777;
    background: #333;
}

.clla-trig-chip.selected {
    background: #2a5a8a;
    border-color: #4a90d9;
    color: #fff;
}
`;

let _stylesInjected = false;
function injectStyles() {
    if (_stylesInjected) return;
    _stylesInjected = true;
    const s = document.createElement("style");
    s.textContent = CSS;
    document.head.appendChild(s);
}

// ── Context menu ──────────────────────────────────────────────────────────────

function openContextMenu(e, items) {
    document.querySelector(".clla-ctx-menu")?.remove();

    const menu = document.createElement("div");
    menu.className = "clla-ctx-menu";
    menu.style.left = e.clientX + "px";
    menu.style.top  = e.clientY + "px";

    for (const item of items) {
        if (item === null) {
            const sep = document.createElement("div");
            sep.className = "clla-ctx-sep";
            menu.appendChild(sep);
        } else {
            const el = document.createElement("div");
            el.className = "clla-ctx-item" + (item.disabled ? " dim" : "");
            el.textContent = item.label;
            if (!item.disabled) {
                el.addEventListener("click", () => { menu.remove(); item.callback(); });
            }
            menu.appendChild(el);
        }
    }

    document.body.appendChild(menu);

    requestAnimationFrame(() => {
        const r = menu.getBoundingClientRect();
        if (r.right  > innerWidth)  menu.style.left = (e.clientX - r.width)  + "px";
        if (r.bottom > innerHeight) menu.style.top  = (e.clientY - r.height) + "px";
    });

    const dismiss = ev => {
        if (!menu.contains(ev.target)) {
            menu.remove();
            document.removeEventListener("pointerdown", dismiss, true);
        }
    };
    setTimeout(() => document.addEventListener("pointerdown", dismiss, true), 0);
}

// ── LoRA list API ─────────────────────────────────────────────────────────────

let _loraCache = null;
let _loraFetch = null;

function fetchLoraList() {
    if (_loraCache) return Promise.resolve(_loraCache);
    if (_loraFetch) return _loraFetch;
    _loraFetch = fetch(`/${API_PREFIX}/get_loras_list`)
        .then(r => {
            if (!r.ok) throw new Error(`get_loras_list HTTP ${r.status}`);
            return r.json();
        })
        .then(list => { _loraCache = ["none", ...list]; return _loraCache; })
        .catch(err => {
            // Don't cache failures — a later render() retries the fetch.
            console.warn("[LoraStackAdvanced] failed to fetch LoRA list:", err);
            _loraFetch = null;
            return ["none"];
        });
    return _loraFetch;
}

// Force the backend to re-scan the loras folder on disk and replace the cache.
// On failure the previous cache is kept so the UI keeps working with the old list.
function reloadLoraList() {
    const previous = _loraCache;
    _loraFetch = fetch(`/${API_PREFIX}/reload_loras_list`, { method: "POST" })
        .then(r => {
            if (!r.ok) throw new Error(`reload_loras_list HTTP ${r.status}`);
            return r.json();
        })
        .then(list => { _loraCache = ["none", ...list]; return _loraCache; })
        .catch(err => {
            console.warn("[LoraStackAdvanced] failed to reload LoRA list:", err);
            _loraFetch = null;
            _loraCache = previous;
            return previous ?? ["none"];
        });
    return _loraFetch;
}

// Comparison key for lora names: path-separator and case insensitive, so
// "ILL\\aaa.safetensors" matches "ill/aaa.safetensors".
function normLoraKey(name) {
    return String(name ?? "").replace(/\\/g, "/").toLowerCase();
}

function toast(severity, summary, detail) {
    try { app.extensionManager?.toast?.add({ severity, summary, detail, life: 4000 }); }
    catch { console.log(`[LoraStackAdvanced] ${summary}: ${detail}`); }
}

// ── LoRA stack presets ────────────────────────────────────────────────────────
// Named sets of LoRAs kept in user/default/NTX-support-nodes/lora_Stack_presets.yaml and served
// by py/loras.py. A preset is {name, note, commonStrength, loras: [...]}, the
// loras using the same keys as the node state. Names are case-insensitive on the
// server, so every name check here compares lowercased names too.

const presetKey = name => String(name ?? "").trim().toLowerCase();

async function fetchPresets() {
    const r = await fetch(`/${API_PREFIX}/load_lora_stack_presets`);
    if (!r.ok) throw new Error(`load_lora_stack_presets HTTP ${r.status}`);
    return await r.json();
}

// POST to one of the preset routes; always resolves to {ok, status, ...}
async function postPreset(route, body) {
    try {
        const r = await fetch(`/${API_PREFIX}/${route}`, {
            method: "POST",
            headers: { "Content-Type": "application/json" },
            body: JSON.stringify(body),
        });
        if (!r.ok) return { ok: false, status: `HTTP ${r.status}` };
        return await r.json();
    } catch (err) {
        return { ok: false, status: String(err?.message ?? err) };
    }
}

// One LoRA as a list row: name, on/off badge, M (and C unless common strength).
function buildPresetLoraRow(lora, commonStrength) {
    const row = document.createElement("div");
    row.className = "clla-preset-row" + (lora.enabled ? "" : " off");

    const name = document.createElement("span");
    name.className = "clla-preset-name";
    name.textContent = lora.name;
    name.title = lora.name;

    const badge = document.createElement("span");
    badge.className = "clla-preset-badge" + (lora.enabled ? " on" : "");
    badge.textContent = lora.enabled ? "on" : "off";

    const m = (+(lora.modelStrength ?? 1)).toFixed(2);
    const c = (+(lora.clipStrength ?? lora.modelStrength ?? 1)).toFixed(2);
    const str = document.createElement("span");
    str.className = "clla-preset-str";
    str.textContent = commonStrength ? `M ${m}` : `M ${m}  C ${c}`;

    row.append(name, badge, str);
    return row;
}

// Shared overlay + panel scaffolding of the two preset dialogs. onKey receives
// every keydown while the dialog is open (capture phase, so the graph canvas
// never sees them); close() removes the dialog and the key handler.
function openPresetOverlay(titleText, onKey, tall = false) {
    injectStyles();
    document.querySelector(".clla-tree-overlay")?.remove();

    const overlay = document.createElement("div");
    overlay.className = "clla-tree-overlay";

    const dlg = document.createElement("div");
    dlg.className = "clla-tree-dlg clla-preset-dlg" + (tall ? " tall" : "");
    overlay.appendChild(dlg);

    const title = document.createElement("div");
    title.className = "clla-tree-title";
    title.textContent = titleText;
    dlg.appendChild(title);

    const btns = document.createElement("div");
    btns.className = "clla-tree-btns";

    const keyHandler = e => onKey(e);
    function close() {
        overlay.remove();
        document.removeEventListener("keydown", keyHandler, true);
    }
    overlay.addEventListener("mousedown", e => { if (e.target === overlay) close(); });
    document.addEventListener("keydown", keyHandler, true);

    return { overlay, dlg, btns, close, show() { dlg.appendChild(btns); document.body.appendChild(overlay); } };
}

function makeBtn(text, cls = "") {
    const b = document.createElement("button");
    b.className = "clla-tree-btn" + (cls ? " " + cls : "");
    b.textContent = text;
    return b;
}

// Save dialog. Step 1 asks for the name (flagging an existing one, which the
// final button then overwrites) and an optional note; step 2 lists the node's
// LoRAs as checkboxes, all ticked, to choose which ones go into the preset.
async function openSavePresetDialog(state) {
    const candidates = state.loras.filter(l => l.name && l.name !== "none");
    if (!candidates.length) { toast("warn", "Save preset", "The node has no LoRAs to save"); return; }

    // the existing presets give the name check and the note of a preset being overwritten
    let existing = [];
    try { existing = await fetchPresets(); } catch { /* the server still refuses a taken name */ }
    const findExisting = name => existing.find(p => presetKey(p.name) === presetKey(name));

    let step = 1;
    let forceOverwrite = false;   // set when the server reports a name taken after the dialog opened
    let noteTouched = false;      // once the user types a note, it is no longer auto-filled

    const ui = openPresetOverlay("Save LoRA preset", onKey);

    // ── step 1: name + note
    const step1 = document.createElement("div");
    step1.className = "clla-preset-step";

    const nameLbl = document.createElement("div");
    nameLbl.className = "clla-preset-lbl";
    nameLbl.textContent = "Preset name";
    const nameEl = document.createElement("input");
    nameEl.className = "clla-preset-input";
    nameEl.type = "text";
    nameEl.setAttribute("autocomplete", "off");

    const noteLbl = document.createElement("div");
    noteLbl.className = "clla-preset-lbl";
    noteLbl.textContent = "Note (optional)";
    const noteEl = document.createElement("textarea");
    noteEl.className = "clla-preset-note";
    noteEl.rows = 4;

    const msg1 = document.createElement("div");
    msg1.className = "clla-preset-msg";
    step1.append(nameLbl, nameEl, noteLbl, noteEl, msg1);

    // ── step 2: LoRA selection
    const step2 = document.createElement("div");
    step2.className = "clla-preset-step";
    step2.style.display = "none";

    const tools = document.createElement("div");
    tools.className = "clla-preset-tools";
    const selLbl = document.createElement("span");
    selLbl.className = "clla-preset-lbl";
    selLbl.style.flex = "1 1 auto";
    selLbl.textContent = "LoRAs to save";
    const allBtn = makeBtn("All");
    const noneBtn = makeBtn("None");
    tools.append(selLbl, allBtn, noneBtn);

    const list = document.createElement("div");
    list.className = "clla-preset-list";
    const checks = candidates.map(lora => {
        const row = buildPresetLoraRow(lora, state.commonStrength);
        const chk = document.createElement("input");
        chk.type = "checkbox";
        chk.checked = true;
        row.prepend(chk);
        row.addEventListener("click", e => {
            if (e.target !== chk) chk.checked = !chk.checked;
            updateButtons();
        });
        list.appendChild(row);
        return chk;
    });

    const msg2 = document.createElement("div");
    msg2.className = "clla-preset-msg";
    step2.append(tools, list, msg2);

    ui.dlg.append(step1, step2);

    // ── buttons
    const backBtn = makeBtn("Back");
    const spacer = document.createElement("span");
    spacer.style.flex = "1 1 auto";
    const cancelBtn = makeBtn("Cancel");
    const okBtn = makeBtn("Next", "primary");
    ui.btns.append(backBtn, spacer, cancelBtn, okBtn);

    function isOverwrite() {
        return forceOverwrite || !!findExisting(nameEl.value);
    }

    function updateButtons() {
        backBtn.style.display = step === 2 ? "" : "none";
        if (step === 1) {
            okBtn.textContent = "Next";
            okBtn.disabled = !nameEl.value.trim();
        } else {
            okBtn.textContent = isOverwrite() ? "Overwrite" : "Save";
            okBtn.disabled = !checks.some(c => c.checked);
        }
    }

    function onNameInput() {
        forceOverwrite = false;
        const match = findExisting(nameEl.value);
        msg1.className = "clla-preset-msg";
        msg1.textContent = match ? `"${match.name}" already exists: saving will overwrite it.` : "";
        if (!noteTouched) noteEl.value = match?.note ?? "";
        updateButtons();
    }

    function goTo(n) {
        step = n;
        step1.style.display = n === 1 ? "" : "none";
        step2.style.display = n === 2 ? "" : "none";
        msg2.textContent = "";
        updateButtons();
        (n === 1 ? nameEl : okBtn).focus();
    }

    async function save() {
        const selected = candidates.filter((_, i) => checks[i].checked);
        if (!selected.length) return;
        okBtn.disabled = true;
        const result = await postPreset("save_lora_stack_preset", {
            name: nameEl.value.trim(),
            overwrite: isOverwrite(),
            preset: {
                note: noteEl.value,
                commonStrength: !!state.commonStrength,
                loras: selected.map(l => ({
                    name: l.name,
                    enabled: !!l.enabled,
                    modelStrength: l.modelStrength ?? 1,
                    clipStrength: l.clipStrength ?? l.modelStrength ?? 1,
                    ...(l.triggers ? { triggers: l.triggers } : {}),
                    ...(l.selectedTriggers?.length ? { selectedTriggers: l.selectedTriggers } : {}),
                })),
            },
        });
        if (result?.ok) {
            ui.close();
            toast("success", "Save preset",
                `Preset "${result.name}" saved (${selected.length} LoRA${selected.length === 1 ? "" : "s"})`);
            return;
        }
        if (result?.status === "exists") {
            // saved from elsewhere since the dialog opened: ask for an explicit overwrite
            forceOverwrite = true;
            msg2.className = "clla-preset-msg";
            msg2.textContent = `"${result.name}" already exists: press Overwrite to replace it.`;
        } else {
            msg2.className = "clla-preset-msg error";
            msg2.textContent = `Could not save: ${result?.status ?? "unknown error"}`;
        }
        updateButtons();
    }

    function onOk() {
        if (okBtn.disabled) return;
        if (step === 1) goTo(2);
        else save();
    }

    function onKey(e) {
        if (e.key === "Escape") {
            e.preventDefault(); e.stopPropagation(); ui.close();
        } else if (e.key === "Enter" && e.target !== noteEl && e.target?.tagName !== "BUTTON") {
            e.preventDefault(); e.stopPropagation(); onOk();
        }
    }

    nameEl.addEventListener("input", onNameInput);
    noteEl.addEventListener("input", () => { noteTouched = true; });
    allBtn.addEventListener("click", () => { checks.forEach(c => { c.checked = true; }); updateButtons(); });
    noneBtn.addEventListener("click", () => { checks.forEach(c => { c.checked = false; }); updateButtons(); });
    backBtn.addEventListener("click", () => goTo(1));
    cancelBtn.addEventListener("click", ui.close);
    okBtn.addEventListener("click", onOk);

    ui.show();
    goTo(1);
}

// Trained words of a LoRA, read by the server from its sidecar files.
// Resolves to {found, groups}, groups being [{source, words}, ...] with source
// "ntxdata" (.ntxdata), "metadata.json" (.metadata.json), "civitai.info"
// (.civitai.info) or "file" (the LoRA file's own metadata), in display order; found is
// null when the request itself failed.
async function fetchTrainedWords(loraName) {
    if (!loraName || loraName === "none") return { found: false, groups: [] };
    try {
        const r = await fetch(`/${API_PREFIX}/get_lora_trained_words?name=${encodeURIComponent(loraName)}`);
        if (!r.ok) throw new Error(`get_lora_trained_words HTTP ${r.status}`);
        const data = await r.json();
        const groups = (Array.isArray(data?.groups) ? data.groups : [])
            .filter(g => g && Array.isArray(g.words) && g.words.length)
            .map(g => ({ source: String(g.source ?? ""), words: g.words.map(String) }));
        return { found: !!data?.found, groups };
    } catch (err) {
        console.warn("[LoraStackAdvanced] failed to fetch trained words:", err);
        return { found: null, groups: [] };
    }
}

// tooltips of the chip group captions
const TRIGGER_SOURCE_TITLES = {
    ntxdata: "Trained words from the LoRA's .ntxdata file — click to select",
    "metadata.json": "Trained words from the LoRA's .metadata.json file — click to select",
    "civitai.info": "Trained words from the LoRA's .civitai.info file — click to select",
    file: "Training tags stored in the LoRA file itself, most used first — click to select",
};

// Trigger words dialog for one LoRA row. The trained words of the LoRA's
// sidecars are shown first, one captioned group of toggleable chips per file
// ("ntxdata", "metadata.json", "civitai.info", "file"); the text field below takes custom words.
// A selection is kept as the word text, so the same word in two groups is
// selected (and output) once. onSave receives
// {custom, selected}: the trimmed custom text ("" for none) and the selected
// trained words, or selected = null to leave the row's selection untouched
// (the sidecar could not be fetched, so the dialog had nothing to show).
// Enter saves, Shift+Enter inserts a newline, Escape cancels.
async function openTriggersDialog(loraName, current, currentSelected, onSave) {
    const trained = await fetchTrainedWords(loraName);

    const ui = openPresetOverlay("Trigger words", onKey);

    const body = document.createElement("div");
    body.className = "clla-preset-step";

    const nameLbl = document.createElement("div");
    nameLbl.className = "clla-preset-lbl clla-trig-lora";
    nameLbl.textContent = (loraName && loraName !== "none") ? loraName : "(no LoRA selected)";
    nameLbl.title = nameLbl.textContent;
    body.appendChild(nameLbl);

    // ── trained words from the sidecars, one group of toggleable chips per file
    const allWords = [...new Set(trained.groups.flatMap(g => g.words))];
    const selected = new Set((currentSelected ?? []).filter(w => allWords.includes(w)));
    const syncChips = word => body.querySelectorAll(".clla-trig-chip").forEach(c => {
        if (c.textContent === word) c.classList.toggle("selected", selected.has(word));
    });
    for (const group of trained.groups) {
        const box = document.createElement("div");
        box.className = "clla-trig-box";

        const caption = document.createElement("div");
        caption.className = "clla-trig-caption";
        caption.textContent = group.source;
        caption.title = TRIGGER_SOURCE_TITLES[group.source] ?? "Trained words — click to select";
        box.appendChild(caption);

        const chips = document.createElement("div");
        chips.className = "clla-trig-chips";
        for (const word of group.words) {
            const chip = document.createElement("button");
            chip.type = "button";
            chip.className = "clla-trig-chip" + (selected.has(word) ? " selected" : "");
            chip.textContent = word;
            chip.title = word;
            chip.addEventListener("click", () => {
                if (selected.has(word)) selected.delete(word);
                else selected.add(word);
                syncChips(word);
            });
            chips.appendChild(chip);
        }
        box.appendChild(chips);
        body.appendChild(box);
    }

    // ── custom words
    const customLbl = document.createElement("div");
    customLbl.className = "clla-preset-lbl";
    customLbl.textContent = "Custom";
    const textEl = document.createElement("textarea");
    textEl.className = "clla-preset-note";
    textEl.rows = 4;
    textEl.placeholder = "Custom trigger words for this LoRA";
    textEl.value = current ?? "";
    body.append(customLbl, textEl);

    ui.dlg.appendChild(body);

    const clearBtn = makeBtn("Clear");
    clearBtn.title = "Clear the custom words and the selection";
    const spacer = document.createElement("span");
    spacer.style.flex = "1 1 auto";
    const cancelBtn = makeBtn("Cancel");
    const okBtn = makeBtn("OK", "primary");
    ui.btns.append(clearBtn, spacer, cancelBtn, okBtn);

    function ok() {
        onSave({
            custom: textEl.value.trim(),
            // keep the sidecar order; a failed fetch leaves the old selection alone
            selected: trained.found === null ? null : allWords.filter(w => selected.has(w)),
        });
        ui.close();
    }

    function onKey(e) {
        if (e.key === "Escape") {
            e.preventDefault(); e.stopPropagation(); ui.close();
        } else if (e.key === "Enter" && !e.shiftKey && e.target?.tagName !== "BUTTON") {
            e.preventDefault(); e.stopPropagation(); ok();
        }
    }

    clearBtn.addEventListener("click", () => {
        textEl.value = "";
        selected.clear();
        body.querySelectorAll(".clla-trig-chip.selected").forEach(c => c.classList.remove("selected"));
        textEl.focus();
    });
    cancelBtn.addEventListener("click", ui.close);
    okBtn.addEventListener("click", ok);

    ui.show();
    textEl.focus();
    textEl.setSelectionRange(textEl.value.length, textEl.value.length);
}

// Load / manage dialog: pick a preset (its note and LoRAs are previewed), then
// Load it into the node with or without overwriting the current list. Rename
// and Delete act on the selected preset and refresh the list in place.
async function openLoadPresetDialog(onLoad) {
    let presets;
    try { presets = await fetchPresets(); }
    catch (err) { toast("error", "Load preset", `Could not read the presets: ${err?.message ?? err}`); return; }
    if (!presets.length) { toast("info", "Load preset", "No presets saved yet"); return; }

    let selected = 0;
    let deleteArmed = false;
    let renaming = false;

    const ui = openPresetOverlay("Load LoRA preset", onKey, true);

    const body = document.createElement("div");
    body.className = "clla-preset-step";

    // inline rename bar, hidden until Rename… is pressed
    const renameBar = document.createElement("div");
    renameBar.className = "clla-preset-rename";
    renameBar.style.display = "none";
    const renameEl = document.createElement("input");
    renameEl.className = "clla-preset-input";
    renameEl.type = "text";
    renameEl.setAttribute("autocomplete", "off");
    const renameOk = makeBtn("Rename", "primary");
    const renameCancel = makeBtn("Cancel");
    renameBar.append(renameEl, renameOk, renameCancel);

    const list = document.createElement("div");
    list.className = "clla-preset-list";

    const msg = document.createElement("div");
    msg.className = "clla-preset-msg";

    const preview = document.createElement("div");
    preview.className = "clla-preset-preview";

    body.append(renameBar, list, msg, preview);
    ui.dlg.appendChild(body);

    const renameBtn = makeBtn("Rename…");
    const deleteBtn = makeBtn("Delete");
    const spacer = document.createElement("span");
    spacer.style.flex = "1 1 auto";
    const owLabel = document.createElement("label");
    owLabel.className = "clla-preset-check";
    owLabel.title = "On: replace the node's LoRAs and Common strength. Off: add the preset's LoRAs after the existing ones.";
    const owChk = document.createElement("input");
    owChk.type = "checkbox";
    owChk.checked = true;
    owLabel.append(owChk, document.createTextNode("Overwrite"));
    const cancelBtn = makeBtn("Cancel");
    const loadBtn = makeBtn("Load", "primary");
    ui.btns.append(renameBtn, deleteBtn, spacer, owLabel, cancelBtn, loadBtn);

    function setMessage(text, error = false) {
        msg.className = "clla-preset-msg" + (error ? " error" : "");
        msg.textContent = text;
    }

    function renderPreview() {
        preview.innerHTML = "";
        const p = presets[selected];
        if (!p) return;
        if (p.note) {
            const note = document.createElement("div");
            note.className = "clla-preset-note-view";
            note.textContent = p.note;
            preview.appendChild(note);
        }
        const lbl = document.createElement("div");
        lbl.className = "clla-preset-lbl";
        lbl.textContent = `${p.loras.length} LoRA${p.loras.length === 1 ? "" : "s"}` +
            (p.commonStrength ? ", common strength" : "");
        preview.appendChild(lbl);
        for (const lora of p.loras) preview.appendChild(buildPresetLoraRow(lora, p.commonStrength));
    }

    function render() {
        list.innerHTML = "";
        if (!presets.length) {
            const empty = document.createElement("div");
            empty.className = "clla-preset-row";
            empty.style.cursor = "default";
            empty.textContent = "No presets";
            list.appendChild(empty);
        }
        presets.forEach((p, i) => {
            const row = document.createElement("div");
            row.className = "clla-preset-row" + (i === selected ? " selected" : "");
            const name = document.createElement("span");
            name.className = "clla-preset-name";
            name.textContent = p.note ? `${p.name}  📝` : p.name;
            const count = document.createElement("span");
            count.className = "clla-preset-str";
            count.textContent = String(p.loras.length);
            row.append(name, count);
            if (p.note) row.title = p.note;
            row.addEventListener("click", () => select(i));
            row.addEventListener("dblclick", () => { select(i); load(); });
            list.appendChild(row);
        });
        list.querySelector(".selected")?.scrollIntoView({ block: "nearest" });

        const has = !!presets[selected];
        loadBtn.disabled = !has || renaming;
        renameBtn.disabled = !has || renaming;
        deleteBtn.disabled = !has || renaming;
        deleteBtn.textContent = deleteArmed ? "Confirm delete" : "Delete";
        renderPreview();
    }

    function select(i) {
        if (renaming || i < 0 || i >= presets.length) return;
        if (i !== selected) deleteArmed = false;
        selected = i;
        setMessage("");
        render();
    }

    // re-read the file after a change, keeping the selection on `name` if given
    async function refresh(name, fallbackIndex) {
        try { presets = await fetchPresets(); }
        catch (err) { setMessage(`Could not read the presets: ${err?.message ?? err}`, true); presets = []; }
        const i = name !== undefined ? presets.findIndex(p => presetKey(p.name) === presetKey(name)) : -1;
        selected = i >= 0 ? i : Math.max(0, Math.min(fallbackIndex ?? 0, presets.length - 1));
        render();
    }

    function load() {
        const p = presets[selected];
        if (!p || renaming) return;
        ui.close();
        onLoad(p, owChk.checked);
        toast("success", "Load preset",
            `${owChk.checked ? "Loaded" : "Added"} preset "${p.name}" (${p.loras.length} LoRA${p.loras.length === 1 ? "" : "s"})`);
    }

    async function doDelete() {
        const p = presets[selected];
        if (!p) return;
        if (!deleteArmed) { deleteArmed = true; render(); return; }
        deleteArmed = false;
        const result = await postPreset("delete_lora_stack_preset", { name: p.name });
        if (result?.ok) setMessage(`Preset "${p.name}" deleted.`);
        else setMessage(`Could not delete: ${result?.status ?? "unknown error"}`, true);
        await refresh(undefined, selected);
    }

    // ── rename
    function renameConflict() {
        const name = renameEl.value.trim();
        if (!name) return "The name cannot be empty.";
        const other = presets.find((p, i) => i !== selected && presetKey(p.name) === presetKey(name));
        return other ? `"${other.name}" already exists.` : "";
    }

    function updateRename() {
        const conflict = renameConflict();
        setMessage(conflict, !!conflict);
        renameOk.disabled = !!conflict;
    }

    function startRename() {
        const p = presets[selected];
        if (!p) return;
        renaming = true;
        deleteArmed = false;
        renameBar.style.display = "";
        renameEl.value = p.name;
        updateRename();
        render();
        renameEl.focus();
        renameEl.select();
    }

    function endRename() {
        renaming = false;
        renameBar.style.display = "none";
        render();
    }

    async function doRename() {
        if (renameConflict()) return;
        const oldName = presets[selected].name;
        const newName = renameEl.value.trim();
        renameOk.disabled = true;
        const result = await postPreset("rename_lora_stack_preset", { old_name: oldName, new_name: newName });
        if (!result?.ok) {
            setMessage(result?.status === "exists"
                ? `"${result.name}" already exists.`
                : `Could not rename: ${result?.status ?? "unknown error"}`, true);
            renameOk.disabled = false;
            return;
        }
        renaming = false;
        renameBar.style.display = "none";
        setMessage(`Renamed to "${result.name}".`);
        await refresh(result.name, selected);
    }

    function onKey(e) {
        if (renaming && e.target === renameEl) {
            if (e.key === "Escape") { e.preventDefault(); e.stopPropagation(); setMessage(""); endRename(); }
            else if (e.key === "Enter") { e.preventDefault(); e.stopPropagation(); doRename(); }
            return;
        }
        if (e.key === "Escape") {
            e.preventDefault(); e.stopPropagation(); ui.close();
        } else if (e.key === "Enter" && e.target?.tagName !== "BUTTON") {
            e.preventDefault(); e.stopPropagation(); load();
        } else if (e.key === "ArrowDown" || e.key === "ArrowUp") {
            e.preventDefault(); e.stopPropagation();
            select(selected + (e.key === "ArrowDown" ? 1 : -1));
        }
    }

    renameEl.addEventListener("input", updateRename);
    renameOk.addEventListener("click", doRename);
    renameCancel.addEventListener("click", () => { setMessage(""); endRename(); });
    renameBtn.addEventListener("click", startRename);
    deleteBtn.addEventListener("click", doDelete);
    cancelBtn.addEventListener("click", ui.close);
    loadBtn.addEventListener("click", load);

    ui.show();
    render();
    loadBtn.focus();
}

// ── Pill number widget ────────────────────────────────────────────────────────
// Looks like ComfyUI's built-in number widget: [◀  0.70  ▶]
// - Click arrows to step ±0.05
// - Drag the value display left/right to scrub
// - Click the value display (without dragging) to type a number directly:
//   Enter/blur confirms, Escape cancels
// - Hold CTRL while clicking the arrows or scrubbing for fine steps (step / 5)

function makeNumPill(initVal, step, onChange) {
    let value = initVal;

    const pill = document.createElement("div");
    pill.className = "clla-num";

    const dec  = document.createElement("span");
    dec.className = "clla-num-arrow";
    dec.textContent = "◀";

    const disp = document.createElement("span");
    disp.className = "clla-num-disp";
    disp.textContent = value.toFixed(2);

    const inc  = document.createElement("span");
    inc.className = "clla-num-arrow";
    inc.textContent = "▶";

    pill.appendChild(dec);
    pill.appendChild(disp);
    pill.appendChild(inc);

    function snap(v, s = step) {
        // Round to avoid floating-point drift
        return parseFloat((Math.round(v / s) * s).toFixed(6));
    }

    function set(v, s = step) {
        value = snap(v, s);
        disp.textContent = value.toFixed(2);
        onChange(value);
    }

    // Arrow clicks (CTRL = fine step)
    dec.addEventListener("click", e => { e.stopPropagation(); const s = e.ctrlKey ? step / 5 : step; set(value - s, s); });
    inc.addEventListener("click", e => { e.stopPropagation(); const s = e.ctrlKey ? step / 5 : step; set(value + s, s); });

    // Inline text input in place of the value display.
    // Enter (or clicking away) confirms, Escape cancels.
    function startEdit() {
        const inp = document.createElement("input");
        inp.className = "clla-num-edit";
        inp.type = "number";
        inp.value = value;
        inp.step = step;
        disp.replaceWith(inp);
        inp.focus();
        inp.select();

        // the `done` guard keeps a blur fired by the Escape removal (browser
        // dependent) from committing the value after the edit was cancelled
        let done = false;
        const finish = commit => {
            if (done) return;
            done = true;
            if (commit) {
                const v = parseFloat(inp.value);
                if (!isNaN(v)) value = v;
            }
            disp.textContent = value.toFixed(2);
            inp.replaceWith(disp);
            if (commit) onChange(value);
        };

        inp.addEventListener("blur", () => finish(true));
        inp.addEventListener("keydown", ev => {
            if (ev.key === "Enter")  { inp.blur(); }
            if (ev.key === "Escape") { finish(false); }
            ev.stopPropagation();
        });
    }

    // Mouse on the value display: moving past a small threshold scrubs the
    // value; releasing without having moved opens the inline editor instead.
    // Document-level listeners avoid losing capture to the canvas.
    disp.addEventListener("mousedown", e => {
        if (e.button !== 0) return;
        e.preventDefault();
        e.stopPropagation();

        const startX   = e.clientX;
        const startVal = value;
        let scrubbing  = false;

        const onMove = ev => {
            if (!scrubbing && Math.abs(ev.clientX - startX) < 4) return;
            scrubbing = true;
            const fine = ev.ctrlKey;
            const delta = (ev.clientX - startX) * step * (fine ? 0.08 : 0.4);
            set(startVal + delta, fine ? step / 5 : step);
        };
        const onUp = () => {
            document.removeEventListener("mousemove", onMove);
            document.removeEventListener("mouseup",   onUp);
            if (!scrubbing) startEdit();   // plain click → direct edit
        };

        document.addEventListener("mousemove", onMove);
        document.addEventListener("mouseup",   onUp);
    });

    // Allow external reads/writes
    pill.getValue = () => value;
    pill.setValue = v => { value = v; disp.textContent = value.toFixed(2); };

    return pill;
}

// ── Tree selector ─────────────────────────────────────────────────────────────
// SHIFT+click on the lora field opens a modal tree organised by subdirectory
// (e.g. "ILL\\aaa\\bbb.safetensors" → ILL > aaa > bbb.safetensors). Confirm
// with OK or double-click on a lora; dismiss with Cancel / Escape / backdrop.

function buildLoraTree(loraNames) {
    const root = { folders: new Map(), files: [] };
    for (const name of loraNames) {
        if (typeof name !== "string" || !name) continue;
        const parts = name.split(/[\\/]/).filter(p => p !== "");
        if (!parts.length) continue;
        let node = root;
        for (let i = 0; i < parts.length - 1; i++) {
            let child = node.folders.get(parts[i]);
            if (!child) {
                child = { folders: new Map(), files: [] };
                node.folders.set(parts[i], child);
            }
            node = child;
        }
        node.files.push({ label: parts[parts.length - 1], full: name });
    }
    return root;
}

function openTreeSelector(currentName, loraNames, onConfirm) {
    document.querySelector(".clla-tree-overlay")?.remove();

    const overlay = document.createElement("div");
    overlay.className = "clla-tree-overlay";

    const dlg = document.createElement("div");
    dlg.className = "clla-tree-dlg";
    overlay.appendChild(dlg);

    const title = document.createElement("div");
    title.className = "clla-tree-title";
    title.textContent = "Select LoRA";
    dlg.appendChild(title);

    const filterInput = document.createElement("input");
    filterInput.className = "clla-tree-filter";
    filterInput.type = "text";
    filterInput.placeholder = "Search…";
    filterInput.setAttribute("autocomplete", "off");
    dlg.appendChild(filterInput);

    const body = document.createElement("div");
    body.className = "clla-tree-body";
    dlg.appendChild(body);

    const btns = document.createElement("div");
    btns.className = "clla-tree-btns";

    const refreshBtn = document.createElement("button");
    refreshBtn.className = "clla-tree-btn";
    refreshBtn.textContent = "Refresh";
    refreshBtn.title = "Re-scan the loras folder on disk";

    const spacer = document.createElement("span");
    spacer.style.flex = "1 1 auto";

    const cancelBtn = document.createElement("button");
    cancelBtn.className = "clla-tree-btn";
    cancelBtn.textContent = "Cancel";

    const okBtn = document.createElement("button");
    okBtn.className = "clla-tree-btn primary";
    okBtn.textContent = "OK";
    okBtn.disabled = true;

    btns.appendChild(refreshBtn);
    btns.appendChild(spacer);
    btns.appendChild(cancelBtn);
    btns.appendChild(okBtn);
    dlg.appendChild(btns);

    let selectedName = null;
    let selectedRow = null;

    function setSelected(row, name) {
        selectedRow?.classList.remove("selected");
        selectedRow = row;
        selectedName = name;
        row.classList.add("selected");
        okBtn.disabled = false;
    }

    function close() {
        overlay.remove();
        document.removeEventListener("keydown", onKey, true);
    }

    function confirm() {
        if (!selectedName) return;
        const name = selectedName;
        close();
        try { onConfirm(name); }
        catch (err) { console.warn("[LoraStackAdvanced] tree selection failed:", err); }
    }

    const onKey = e => {
        if (e.key === "Escape") { e.preventDefault(); e.stopPropagation(); close(); }
        if (e.key === "Enter")  { e.preventDefault(); e.stopPropagation(); confirm(); }
    };

    const collator = new Intl.Collator(undefined, { sensitivity: "base", numeric: true });

    // preselectRow / preselectExpand are captured while rendering so the
    // current lora (if still present in the list) starts selected and visible.
    let preselectRow = null;
    let preselectExpand = null;

    function renderLevel(treeNode, container, depth, ancestors, expandAll, target) {
        const indent = 8 + depth * 14;

        for (const fname of [...treeNode.folders.keys()].sort(collator.compare)) {
            const row = document.createElement("div");
            row.className = "clla-tree-row";
            row.style.paddingLeft = indent + "px";

            const caret = document.createElement("span");
            caret.className = "clla-tree-caret";
            caret.textContent = expandAll ? "▼" : "▶";
            row.appendChild(caret);

            const lbl = document.createElement("span");
            lbl.className = "clla-tree-folder-lbl";
            lbl.textContent = fname;
            row.appendChild(lbl);
            container.appendChild(row);

            const kids = document.createElement("div");
            kids.style.display = expandAll ? "" : "none";
            container.appendChild(kids);

            const expand = () => { kids.style.display = ""; caret.textContent = "▼"; };
            row.addEventListener("click", () => {
                const open = kids.style.display !== "none";
                kids.style.display = open ? "none" : "";
                caret.textContent = open ? "▶" : "▼";
            });

            renderLevel(treeNode.folders.get(fname), kids, depth + 1, [...ancestors, expand], expandAll, target);
        }

        for (const file of [...treeNode.files].sort((a, b) => collator.compare(a.label, b.label))) {
            const row = document.createElement("div");
            row.className = "clla-tree-row";
            row.style.paddingLeft = indent + "px";
            row.title = file.full;

            const caret = document.createElement("span");
            caret.className = "clla-tree-caret";
            row.appendChild(caret);

            const lbl = document.createElement("span");
            lbl.textContent = file.label;
            row.appendChild(lbl);
            container.appendChild(row);

            row.addEventListener("click", () => setSelected(row, file.full));
            row.addEventListener("dblclick", () => { setSelected(row, file.full); confirm(); });

            if (file.full === target && !preselectRow) {
                preselectRow = row;
                preselectExpand = () => ancestors.forEach(fn => fn());
            }
        }
    }

    function rebuild(term) {
        body.innerHTML = "";
        preselectRow = null;
        preselectExpand = null;
        selectedRow = null;

        const lower = term.trim().toLowerCase();
        const names = lower
            ? loraNames.filter(n => typeof n === "string" && n.toLowerCase().includes(lower))
            : loraNames;

        // While filtering, expand everything so matches are visible. Keep the
        // user's pick highlighted if it survived the filter, else fall back to
        // the current lora; if neither is visible, OK stays disabled.
        const target = selectedName ?? currentName;
        renderLevel(buildLoraTree(names), body, 0, [], !!lower, target);

        if (preselectRow) {
            // Guarded so a stale/missing name can't break the dialog — it just
            // opens with nothing selected.
            try {
                preselectExpand?.();
                setSelected(preselectRow, target);
                preselectRow.scrollIntoView({ block: "center" });
            } catch (err) {
                console.warn("[LoraStackAdvanced] tree preselect failed:", err);
            }
        } else {
            selectedName = null;
            okBtn.disabled = true;
        }
    }

    rebuild("");
    filterInput.addEventListener("input", () => rebuild(filterInput.value));

    refreshBtn.addEventListener("click", async () => {
        refreshBtn.disabled = true;
        refreshBtn.textContent = "Refreshing…";
        const fresh = await reloadLoraList();
        // Mutate the array in place: the flat dropdown behind the dialog holds
        // the same reference, so it picks up the new list as well.
        loraNames.length = 0;
        loraNames.push(...fresh);
        refreshBtn.disabled = false;
        refreshBtn.textContent = "Refresh";
        rebuild(filterInput.value);
        try {
            app.extensionManager?.toast?.add({
                severity: "success",
                summary: "LoRA list reloaded",
                detail: "Re-scanned the loras folder on disk",
                life: 4000,
            });
        } catch { console.log("[LoraStackAdvanced] LoRA list reloaded"); }
    });
    okBtn.addEventListener("click", confirm);
    cancelBtn.addEventListener("click", close);
    overlay.addEventListener("pointerdown", e => {
        if (e.target === overlay) close();   // backdrop click cancels
    });

    document.addEventListener("keydown", onKey, true);
    document.body.appendChild(overlay);
    filterInput.focus();
}

// ── Filterable name combo ─────────────────────────────────────────────────────
// Replaces the plain <select> for LoRA names with a panel that has a live
// filter input so the user can type to narrow a long list.

function makeNameCombo(currentName, loraNames, onChange) {
    const wrap = document.createElement("div");
    wrap.className = "clla-dd-wrap";

    const arrPrev = document.createElement("span");
    arrPrev.className = "clla-dd-arr";
    arrPrev.textContent = "◀";
    wrap.appendChild(arrPrev);

    const display = document.createElement("div");
    display.className = "clla-dd-display";
    display.textContent = currentName || "none";
    display.title = currentName || "none";
    wrap.appendChild(display);

    const arrNext = document.createElement("span");
    arrNext.className = "clla-dd-arr";
    arrNext.textContent = "▶";
    wrap.appendChild(arrNext);

    const treeBtn = document.createElement("span");
    treeBtn.className = "clla-dd-arr clla-dd-tree";
    treeBtn.textContent = "📂";
    treeBtn.title = "Browse the LoRA folder tree (Shift+click the name does the same)";
    wrap.appendChild(treeBtn);

    let panel = null;
    let dismissListener = null;

    function closePanel() {
        panel?.remove();
        panel = null;
        if (dismissListener) {
            document.removeEventListener("pointerdown", dismissListener, true);
            dismissListener = null;
        }
    }

    function selectValue(name) {
        display.textContent = name;
        display.title = name;
        onChange(name);
        closePanel();
    }

    function selectAdjacent(delta) {
        const idx = loraNames.indexOf(display.textContent);
        if (idx === -1) return;
        const next = loraNames[idx + delta];
        if (next !== undefined) selectValue(next);
    }

    arrPrev.addEventListener("click", e => { e.stopPropagation(); selectAdjacent(-1); });
    arrNext.addEventListener("click", e => { e.stopPropagation(); selectAdjacent(+1); });

    function openPanel() {
        if (panel) { closePanel(); return; }

        panel = document.createElement("div");
        panel.className = "clla-dd-panel";

        const filterInput = document.createElement("input");
        filterInput.className = "clla-dd-filter";
        filterInput.placeholder = "Filter…";
        filterInput.type = "text";
        filterInput.setAttribute("autocomplete", "off");
        panel.appendChild(filterInput);

        const list = document.createElement("div");
        list.className = "clla-dd-list";
        panel.appendChild(list);

        function renderList(term) {
            list.innerHTML = "";
            const lower = term.toLowerCase();
            const filtered = lower
                ? loraNames.filter(n => n.toLowerCase().includes(lower))
                : loraNames;

            for (const name of filtered) {
                const item = document.createElement("div");
                item.className = "clla-dd-item" + (name === display.textContent ? " selected" : "");
                item.textContent = name;
                item.tabIndex = -1;

                item.addEventListener("mousedown", e => { e.preventDefault(); selectValue(name); });
                item.addEventListener("keydown", e => {
                    if (e.key === "Enter")     { e.preventDefault(); selectValue(name); }
                    if (e.key === "Escape")    { closePanel(); }
                    if (e.key === "ArrowDown") { e.preventDefault(); (item.nextElementSibling ?? list.firstElementChild)?.focus(); }
                    if (e.key === "ArrowUp")   { e.preventDefault(); item.previousElementSibling ? item.previousElementSibling.focus() : filterInput.focus(); }
                    e.stopPropagation();
                });

                list.appendChild(item);
            }

            list.querySelector(".selected")?.scrollIntoView({ block: "nearest" });
        }

        filterInput.addEventListener("input", () => renderList(filterInput.value));
        filterInput.addEventListener("keydown", e => {
            if (e.key === "Escape")    { closePanel(); }
            if (e.key === "ArrowDown") { e.preventDefault(); list.firstElementChild?.focus(); }
            e.stopPropagation();
        });

        renderList("");
        document.body.appendChild(panel);
        list.querySelector(".selected")?.scrollIntoView({ block: "center" });

        const rect = display.getBoundingClientRect();
        panel.style.left  = rect.left + "px";
        panel.style.top   = rect.bottom + "px";
        panel.style.width = Math.max(rect.width, 200) + "px";

        requestAnimationFrame(() => {
            const pr = panel.getBoundingClientRect();
            if (pr.bottom > innerHeight) panel.style.top  = (rect.top - pr.height) + "px";
            if (pr.right  > innerWidth)  panel.style.left = (innerWidth - pr.width - 4) + "px";
        });

        filterInput.focus();

        dismissListener = ev => {
            if (!panel.contains(ev.target) && !wrap.contains(ev.target)) closePanel();
        };
        setTimeout(() => document.addEventListener("pointerdown", dismissListener, true), 0);
    }

    function openTree() {
        closePanel();
        try {
            openTreeSelector(display.textContent, loraNames, selectValue);
        } catch (err) {
            // Fall back to the flat dropdown rather than leaving the user stuck
            console.warn("[LoraStackAdvanced] tree selector failed, falling back:", err);
            openPanel();
        }
    }

    treeBtn.addEventListener("click", e => { e.stopPropagation(); openTree(); });

    display.addEventListener("click", e => {
        if (e.shiftKey) {
            e.preventDefault();
            e.stopPropagation();
            openTree();
            return;
        }
        openPanel();
    });

    wrap.getValue = () => display.textContent;
    wrap.setValue = name => { display.textContent = name; display.title = name; };
    // let the row overwrite the hover tooltip (used for missing/duplicate hints)
    wrap.setTitle = t => { display.title = t; };

    return wrap;
}

// ── Widget factory ────────────────────────────────────────────────────────────

function makeLoraWidget(node, inputName, defaultValue) {
    injectStyles();

    // State — kept as a single object so it serialises atomically
    let state = { commonStrength: false, loras: [] };
    try {
        const parsed = JSON.parse(defaultValue || "[]");
        if (Array.isArray(parsed)) {
            state.loras = parsed;                      // backward-compat
        } else if (parsed && typeof parsed === "object") {
            state = { commonStrength: false, ...parsed };
        }
    } catch { /* leave defaults */ }

    let loraNames = ["none"];

    const wrap = document.createElement("div");
    wrap.className = "clla-wrap";

    // ── Common-strength header ────────────────────────────────────────────────
    const header = document.createElement("div");
    header.className = "clla-header";

    const hToggleLabel = document.createElement("label");
    hToggleLabel.className = "clla-toggle";
    hToggleLabel.title = "Use model strength for clip as well";

    const hChk = document.createElement("input");
    hChk.type = "checkbox";
    hChk.checked = !!state.commonStrength;

    const hKnob = document.createElement("span");
    hKnob.className = "clla-knob";

    hToggleLabel.appendChild(hChk);
    hToggleLabel.appendChild(hKnob);
    header.appendChild(hToggleLabel);

    const hLbl = document.createElement("span");
    hLbl.className = "clla-header-lbl";
    hLbl.textContent = "Common strength";
    header.appendChild(hLbl);

    hChk.addEventListener("change", () => {
        state.commonStrength = hChk.checked;
        render();
        commit();
    });

    wrap.appendChild(header);

    // ── LoRA rows ─────────────────────────────────────────────────────────────
    const rowsEl = document.createElement("div");
    wrap.appendChild(rowsEl);

    const addBtn = document.createElement("button");
    addBtn.className = "clla-add";
    addBtn.textContent = "+ Add LoRA";
    wrap.appendChild(addBtn);

    // right-click outside a row (header, add button, padding) → stack-level menu
    wrap.addEventListener("contextmenu", e => {
        e.preventDefault();
        e.stopPropagation();
        if (e.target.matches?.("input.clla-num-edit")) return;   // typing a value — no menu
        openContextMenu(e, stackMenuItems());
    });

    function commit() {
        widget.value = JSON.stringify(state);
        app.graph?.setDirtyCanvas(true, true);
    }

    // ── Stack-level actions (bulk toggles, copy/paste as <lora:…> text) ──────

    function formatLoraAsText(lora) {
        const m = +(lora.modelStrength ?? 1).toFixed(2);
        const c = state.commonStrength ? m : +(lora.clipStrength ?? 1).toFixed(2);
        return m === c ? `<lora:${lora.name}:${m}>` : `<lora:${lora.name}:${m}:${c}>`;
    }

    function copyStackAsText() {
        const rows = state.loras.filter(l => l.enabled && l.name && l.name !== "none");
        if (!rows.length) { toast("warn", "Copy stack", "No enabled LoRAs to copy"); return; }
        const text = rows.map(formatLoraAsText).join("\n");
        const fallback = () => window.prompt("Stack as text (copy manually):", text);
        try {
            navigator.clipboard.writeText(text).then(
                () => toast("success", "Copy stack", `Copied ${rows.length} LoRA${rows.length === 1 ? "" : "s"} to the clipboard`),
                fallback,
            );
        } catch { fallback(); }
    }

    // resolve a pasted name against the known list: exact path match first, then
    // basename match inside subfolders; unknown names are kept as typed (the row
    // will show the missing-file warning)
    function resolvePastedName(name) {
        if (!/\.[^\\/]+$/.test(name)) name += ".safetensors";
        const key = normLoraKey(name);
        return loraNames.find(n => normLoraKey(n) === key)
            ?? loraNames.find(n => normLoraKey(n).endsWith("/" + key))
            ?? name;
    }

    function parseLoraText(text) {
        const out = [];
        const re = /<lora:([^:>]+):([^:>]+?)(?::([^>]+))?>/g;
        let m;
        while ((m = re.exec(text))) {
            const ms = parseFloat(m[2]);
            if (isNaN(ms)) continue;
            const cs = m[3] !== undefined ? parseFloat(m[3]) : NaN;
            out.push({
                enabled: true,
                name: resolvePastedName(m[1].trim()),
                modelStrength: ms,
                clipStrength: isNaN(cs) ? ms : cs,
            });
        }
        return out;
    }

    async function pasteFromText() {
        let text = "";
        try { text = await navigator.clipboard.readText(); } catch { /* denied/unavailable */ }
        if (!/<lora:/i.test(text)) {
            text = window.prompt("Paste <lora:name:strength[:clip]> text:", "") ?? "";
        }
        const entries = parseLoraText(text);
        if (!entries.length) {
            if (text) toast("warn", "Paste LoRAs", "No <lora:…> tags found in the text");
            return;
        }
        state.loras.push(...entries);
        render();
        commit();
        toast("success", "Paste LoRAs", `Added ${entries.length} LoRA${entries.length === 1 ? "" : "s"}`);
    }

    // ── Presets ──────────────────────────────────────────────────────────────

    function savePreset() {
        openSavePresetDialog(JSON.parse(JSON.stringify(state)));
    }

    // overwrite: the preset replaces the LoRAs and the common-strength flag;
    // otherwise its LoRAs are appended and the flag is left alone. A preset saved
    // with common strength ignored its clip strengths, so they are aligned with
    // the model strengths to keep its LoRAs behaving the same in any node.
    function applyPreset(preset, overwrite) {
        const loras = (preset.loras ?? []).map(l => {
            const m = l.modelStrength ?? 1;
            const entry = {
                enabled: l.enabled !== false,
                name: l.name,
                modelStrength: m,
                clipStrength: preset.commonStrength ? m : (l.clipStrength ?? m),
            };
            if (l.triggers) entry.triggers = l.triggers;
            if (Array.isArray(l.selectedTriggers) && l.selectedTriggers.length) entry.selectedTriggers = [...l.selectedTriggers];
            return entry;
        });
        if (overwrite) {
            state.commonStrength = !!preset.commonStrength;
            state.loras = loras;
        } else {
            state.loras.push(...loras);
        }
        render();
        commit();
    }

    function loadPreset() {
        openLoadPresetDialog(applyPreset);
    }

    const canSavePreset = () => state.loras.some(l => l.name && l.name !== "none");

    function stackMenuItems() {
        return [
            {
                label: "Enable all",
                disabled: !state.loras.some(l => !l.enabled),
                callback() { state.loras.forEach(l => { l.enabled = true; }); render(); commit(); },
            },
            {
                label: "Disable all",
                disabled: !state.loras.some(l => l.enabled),
                callback() { state.loras.forEach(l => { l.enabled = false; }); render(); commit(); },
            },
            {
                label: "Remove disabled",
                disabled: !state.loras.some(l => !l.enabled),
                callback() { state.loras = state.loras.filter(l => l.enabled); render(); commit(); },
            },
            null,
            { label: "Copy stack as text", disabled: !state.loras.length, callback: copyStackAsText },
            { label: "Paste from text", callback: pasteFromText },
            null,
            { label: "Save preset…", disabled: !canSavePreset(), callback: savePreset },
            { label: "Load preset…", callback: loadPreset },
        ];
    }

    // ── Drag reorder ──────────────────────────────────────────────────────────

    // index of the row currently being dragged (null when no drag in progress)
    let dragIndex = null;

    function clearDropMarkers() {
        rowsEl.querySelectorAll(".clla-row").forEach(r =>
            r.classList.remove("clla-drop-before", "clla-drop-after"));
    }

    // move the lora at `from` so it lands at array position `to` (0..length)
    function moveLora(from, to) {
        if (from < 0 || from >= state.loras.length) return;
        const [item] = state.loras.splice(from, 1);
        if (from < to) to -= 1;             // removal shifted later indices down
        to = Math.max(0, Math.min(to, state.loras.length));
        state.loras.splice(to, 0, item);
        render();
        commit();
    }

    function buildRow(lora, idx) {
        const row = document.createElement("div");
        row.className = "clla-row" + (lora.enabled ? "" : " off");

        // ── Drag handle ───────────────────────────────────────────────────────
        const handle = document.createElement("div");
        handle.className = "clla-drag";
        handle.textContent = "⠿";
        handle.title = "Drag to reorder";
        handle.draggable = true;
        handle.addEventListener("dragstart", ev => {
            dragIndex = idx;
            row.classList.add("clla-dragging");
            ev.dataTransfer.effectAllowed = "move";
            // Firefox requires some data to be set for the drag to start
            try { ev.dataTransfer.setData("text/plain", String(idx)); } catch { /* ignore */ }
            try { ev.dataTransfer.setDragImage(row, 0, 0); } catch { /* ignore */ }
        });
        handle.addEventListener("dragend", () => {
            dragIndex = null;
            row.classList.remove("clla-dragging");
            clearDropMarkers();
        });
        row.appendChild(handle);

        // a drop lands relative to whichever row the cursor is over
        row.addEventListener("dragover", ev => {
            if (dragIndex === null) return;
            ev.preventDefault();
            ev.dataTransfer.dropEffect = "move";
            const rect = row.getBoundingClientRect();
            const after = ev.clientY > rect.top + rect.height / 2;
            clearDropMarkers();
            row.classList.add(after ? "clla-drop-after" : "clla-drop-before");
        });
        row.addEventListener("drop", ev => {
            if (dragIndex === null) return;
            ev.preventDefault();
            const rect = row.getBoundingClientRect();
            const after = ev.clientY > rect.top + rect.height / 2;
            const from = dragIndex;
            dragIndex = null;
            clearDropMarkers();
            moveLora(from, after ? idx + 1 : idx);
        });

        // ── Per-lora toggle ───────────────────────────────────────────────────
        const toggleLabel = document.createElement("label");
        toggleLabel.className = "clla-toggle";
        toggleLabel.title = "Toggle LoRA on / off";

        const chk = document.createElement("input");
        chk.type = "checkbox";
        chk.checked = !!lora.enabled;
        chk.addEventListener("change", () => {
            state.loras[idx].enabled = chk.checked;
            row.classList.toggle("off", !chk.checked);
            commit();
        });

        const knob = document.createElement("span");
        knob.className = "clla-knob";
        toggleLabel.appendChild(chk);
        toggleLabel.appendChild(knob);
        row.appendChild(toggleLabel);

        // ── Name combo ────────────────────────────────────────────────────────
        const names = loraNames.includes(lora.name) || !lora.name
            ? loraNames
            : [lora.name, ...loraNames];

        const combo = makeNameCombo(lora.name || "none", names, name => {
            const entry = state.loras[idx];
            if (!entry) return;
            // trigger words belong to the LoRA they were set for: a different
            // LoRA starts with none (re-picking the same one keeps them)
            if (normLoraKey(name) !== normLoraKey(entry.name)) {
                delete entry.triggers;
                delete entry.selectedTriggers;
            }
            entry.name = name;
            updateTrigBtn();
            commit();
        });
        row.appendChild(combo);

        // flag rows whose file is missing from the fetched list, or that repeat
        // an earlier row (ApplyLoraStack would silently skip the duplicate)
        if (lora.name && lora.name !== "none") {
            const key = normLoraKey(lora.name);
            const listReady = loraNames.length > 1;   // backend list fetched
            if (listReady && !loraNames.some(n => normLoraKey(n) === key)) {
                combo.classList.add("clla-missing");
                combo.setTitle(`Not found in the loras folder: ${lora.name}`);
            } else if (state.loras.some((l, j) => j < idx && normLoraKey(l.name) === key)) {
                combo.classList.add("clla-dup");
                combo.setTitle(`Duplicate of an earlier row: ${lora.name}`);
            }
        }

        // ── Model strength pill ───────────────────────────────────────────────
        const lblM = document.createElement("span");
        lblM.className = "clla-lbl";
        lblM.textContent = "M";
        row.appendChild(lblM);

        const pillM = makeNumPill(
            lora.modelStrength ?? 1,
            0.05,
            v => { state.loras[idx].modelStrength = v; commit(); },
        );
        pillM.title = "Model strength — click to type, drag to scrub, CTRL for fine steps";
        row.appendChild(pillM);

        // ── Clip strength pill (hidden when commonStrength is on) ─────────────
        const lblC = document.createElement("span");
        lblC.className = "clla-lbl";
        lblC.textContent = "C";

        const pillC = makeNumPill(
            lora.clipStrength ?? 1,
            0.05,
            v => { state.loras[idx].clipStrength = v; commit(); },
        );
        pillC.title = "Clip strength — click to type, drag to scrub, CTRL for fine steps";

        if (!state.commonStrength) {
            row.appendChild(lblC);
            row.appendChild(pillC);
        }

        // ── Trigger words button ──────────────────────────────────────────────
        // highlighted once the row has trigger words; they are not part of the
        // LORA_STACK, the node collects them into its separate "triggers" output
        const trigBtn = document.createElement("button");
        trigBtn.type = "button";
        trigBtn.textContent = "T";
        const updateTrigBtn = () => {
            const l = state.loras[idx];
            const words = [...(l?.selectedTriggers ?? []), (l?.triggers ?? "").trim()].filter(Boolean);
            trigBtn.className = "clla-trig" + (words.length ? " has" : "");
            trigBtn.title = words.length ? `Trigger words: ${words.join(", ")}` : "Set trigger words";
        };
        updateTrigBtn();
        trigBtn.addEventListener("click", e => {
            e.stopPropagation();
            const l = state.loras[idx];
            openTriggersDialog(l?.name, l?.triggers ?? "", l?.selectedTriggers ?? [], ({ custom, selected }) => {
                const entry = state.loras[idx];
                if (!entry) return;
                if (custom) entry.triggers = custom;
                else delete entry.triggers;
                if (selected !== null) {
                    if (selected.length) entry.selectedTriggers = selected;
                    else delete entry.selectedTriggers;
                }
                updateTrigBtn();
                commit();
            });
        });
        row.appendChild(trigBtn);

        // ── Right-click context menu ──────────────────────────────────────────
        row.addEventListener("contextmenu", e => {
            if (e.target.matches("input.clla-num-edit")) return;
            e.preventDefault();
            e.stopPropagation();

            const i = idx;
            openContextMenu(e, [
                {
                    label: "Delete",
                    callback() { state.loras.splice(i, 1); render(); commit(); },
                },
                null,
                {
                    label: "Move up",
                    disabled: i === 0,
                    callback() {
                        [state.loras[i - 1], state.loras[i]] = [state.loras[i], state.loras[i - 1]];
                        render(); commit();
                    },
                },
                {
                    label: "Move down",
                    disabled: i === state.loras.length - 1,
                    callback() {
                        [state.loras[i + 1], state.loras[i]] = [state.loras[i], state.loras[i + 1]];
                        render(); commit();
                    },
                },
                null,
                ...stackMenuItems(),
            ]);
        });

        return row;
    }

    function render() {
        hChk.checked = !!state.commonStrength;
        rowsEl.innerHTML = "";
        state.loras.forEach((lora, i) => rowsEl.appendChild(buildRow(lora, i)));
        // After the DOM updates, snap the node to exactly fit its content.
        requestAnimationFrame(() => {
            const h = node.computeSize()[1];
            if (h > 40 && node.size[1] !== h) {
                node.size[1] = h;
                app.graph?.setDirtyCanvas(true, true);
            }
        });
    }

    addBtn.addEventListener("click", () => {
        state.loras.push({ enabled: true, name: "none", modelStrength: 1, clipStrength: 1 });
        render();
        commit();
    });

    const widget = node.addDOMWidget(inputName, "LORA_LIST_ADVANCED", wrap, {
        getValue() { return JSON.stringify(state); },
        setValue(v) {
            try {
                const parsed = JSON.parse(v);
                if (Array.isArray(parsed)) {
                    state = { commonStrength: false, loras: parsed };
                } else if (parsed && typeof parsed === "object") {
                    state = { commonStrength: false, ...parsed };
                }
            } catch { state = { commonStrength: false, loras: [] }; }
            render();
        },
    });

    // Override computeSize to always report the full content height.
    // We sum direct child heights instead of using wrap.scrollHeight because
    // ComfyUI sets an explicit style.height on the widget element each draw
    // frame — that makes scrollHeight === clientHeight (the forced value) rather
    // than the actual content height, causing a runaway inflation feedback loop.
    // Child offsetHeights are unaffected by the parent's explicit height.
    // +14: wrap vertical padding (10 px) + flex gap between 3 children (4 px).
    // +14: LiteGraph draw-margin compensation (see original comment above).
    widget.computeSize = function(width) {
        const h = header.offsetHeight + rowsEl.offsetHeight + addBtn.offsetHeight + 14;
        return [width, h + 14];
    };

    // Tag the widget so we can tell it apart from the plain STRING widget the
    // frontend falls back to when the LORA_LIST_ADVANCED def patch wasn't applied, and
    // expose render() so the UI can be refreshed externally.
    widget.__isLoraStackAdvancedUI = true;
    widget.cllaRender = render;
    // preset actions, also reached from the node's RMB menu
    widget.cllaSavePreset = savePreset;
    widget.cllaLoadPreset = loadPreset;
    widget.cllaCanSavePreset = canSavePreset;

    // Node-level hooks are installed once — rebuildLoraUI() may call
    // makeLoraWidget() again on the same node, and re-wrapping would stack.
    if (!node.__cllaNodeHooksInstalled) {
        node.__cllaNodeHooksInstalled = true;

        // Prevent manual resize from hiding content
        const origOnResize = node.onResize?.bind(node);
        node.onResize = function(size) {
            origOnResize?.apply(this, arguments);
            const minH = node.computeSize()[1];
            if (size[1] < minH) {
                size[1] = minH;   // size IS node.size by reference in LiteGraph
            }
        };

        // After paste/load, snap height to content — the node may arrive with an
        // inflated size from the serialised data before the DOM is laid out.
        const origOnConfigure = node.onConfigure?.bind(node);
        node.onConfigure = function(info) {
            origOnConfigure?.call(this, info);
            requestAnimationFrame(() => {
                const h = node.computeSize()[1];
                if (h > 50 && node.size[1] !== h) {
                    node.size[1] = h;
                    app.graph?.setDirtyCanvas(true, true);
                }
            });
        };
    }

    render();
    fetchLoraList().then(names => { loraNames = names; render(); });

    return widget;
}

// ── UI rebuild ────────────────────────────────────────────────────────────────
// When ComfyUI restores a workflow (e.g. switching back to another workflow
// tab), the node can be re-created from the unpatched Python definition, where
// loras_data is a plain STRING — the user then sees a raw-JSON text widget
// instead of the LoRA list. rebuildLoraUI() replaces whatever widget currently
// holds loras_data with a fresh custom widget, preserving the value.

// True while the node is still part of its graph. `node.graph` alone is not a
// liveness test: the frontend reuses a single LGraph instance for every
// workflow tab and LGraph.clear() leaves `node.graph` pointing at it, so a node
// dropped by a graph reload still looks attached. Rebuilding such a node would
// register a new DOM widget for it (addDOMWidget registers whenever
// `node.graph` is set), and the orphan element then renders on top of the live
// nodes — the ghost widget seen after loading a template workflow.
function isNodeAlive(node) {
    return !!node?.graph && node.graph.getNodeById(node.id) === node;
}

function rebuildLoraUI(node, force = false) {
    if (!node.widgets || !isNodeAlive(node)) return;
    const idx = node.widgets.findIndex(w => w.name === "loras_data");
    if (idx === -1) return;

    const old = node.widgets[idx];
    if (!force && old.__isLoraStackAdvancedUI) return;   // already the custom UI

    let value = old.value ?? "[]";
    if (typeof value !== "string") {
        try { value = JSON.stringify(value); } catch { value = "[]"; }
    }

    // Remove the stale widget (and its DOM element, if any)
    try { old.onRemove?.(); } catch { /* ignore */ }
    old.element?.remove?.();
    node.widgets.splice(idx, 1);

    // addDOMWidget appends at the end — move the new widget back to the
    // original slot so widgets_values serialisation order is preserved.
    const widget = makeLoraWidget(node, "loras_data", value);
    const newIdx = node.widgets.indexOf(widget);
    if (newIdx !== -1 && newIdx !== idx) {
        node.widgets.splice(newIdx, 1);
        node.widgets.splice(idx, 0, widget);
    }

    requestAnimationFrame(() => {
        const h = node.computeSize()[1];
        if (h > node.size[1]) node.size[1] = h;
        app.graph?.setDirtyCanvas(true, true);
    });
}

// ── Extension registration ────────────────────────────────────────────────────

const LORA_STACK_ADVANCED_NODE_ID = ADDON_PREFIX + "LoraStackAdvanced";

// RMB entries for LoraStack nodes, grouped into the addon submenu.
registerNodeMenu((node) => {
    if (node?.comfyClass !== LORA_STACK_ADVANCED_NODE_ID) return [];
    const ui = node.widgets?.find(w => w.name === "loras_data" && w.__isLoraStackAdvancedUI);
    return [
        ui && {
            content: "Save preset…",
            disabled: !ui.cllaCanSavePreset(),
            callback: () => ui.cllaSavePreset(),
        },
        ui && {
            content: "Load preset…",
            callback: () => ui.cllaLoadPreset(),
        },
        {
            content: "Rebuild LoraStackAdvanced UI",
            callback: () => rebuildLoraUI(node, true),
        },
        {
            content: "Reload Lora List from disk",
            callback: () => {
                reloadLoraList().then(() => {
                    // rebuild so the widget picks up the fresh list immediately
                    rebuildLoraUI(node, true);
                    try {
                        app.extensionManager?.toast?.add({
                            severity: "success",
                            summary: "LoRA list reloaded",
                            detail: "Re-scanned the loras folder on disk",
                            life: 4000,
                        });
                    } catch { console.log("[LoraStackAdvanced] LoRA list reloaded"); }
                });
            },
        },
    ];
});
app.registerExtension({
	name: API_PREFIX + ".loras.lora_stack_advanced",

    // addCustomNodeDefs(defs) {
    //     if (defs[LORA_STACK_ADVANCED_NODE_ID]) {
    //         defs[LORA_STACK_ADVANCED_NODE_ID].input.required["loras_data"] = [
    //             "LORA_LIST_ADVANCED",
    //             { default: "[]" },
    //         ];
    //     }
    // },
    // Patch the loras_data input to the custom widget type. Done here rather
    // than in addCustomNodeDefs because beforeRegisterNodeDef also runs when the
    // frontend re-fetches the definitions after a backend restart (reloadNodeDefs),
    // while addCustomNodeDefs only runs on the initial page load.
    beforeRegisterNodeDef(nodeType, nodeData) {
        if (nodeData?.name !== LORA_STACK_ADVANCED_NODE_ID || !nodeData.input) return;
        for (const group of ["required", "optional"]) {
            if (nodeData.input[group]?.["loras_data"]) {
                nodeData.input[group]["loras_data"] = ["LORA_LIST_ADVANCED", { default: "[]" }];
            }
        }
    },

    getCustomWidgets() {
        return {
            LORA_LIST_ADVANCED(node, inputName, inputData) {
                const widget = makeLoraWidget(
                    node,
                    inputName,
                    inputData[1]?.default ?? "[]",
                );
                return { widget };
            },
        };
    },

    nodeCreated(node) {
        if (node.comfyClass !== LORA_STACK_ADVANCED_NODE_ID) return;
        if (node.size[0] < 380) {
            node.setSize([380, node.size[1]]);
        }
    },

    // Called for every node each time a graph is (re)loaded — including when
    // switching back to a workflow tab. Repair the UI if deserialisation
    // produced the raw-JSON fallback widget, or if the custom widget's DOM
    // element never got (re)attached to the document.
    loadedGraphNode(node) {
        if (node.comfyClass !== LORA_STACK_ADVANCED_NODE_ID) return;
        rebuildLoraUI(node);
        // DOM widgets mount asynchronously after load; verify shortly after
        // and force a rebuild if the element never attached.
        setTimeout(() => {
            if (!isNodeAlive(node)) return;   // graph reloaded / tab switched away
            const w = node.widgets?.find(x => x.name === "loras_data");
            if (!w) return;
            if (!w.__isLoraStackAdvancedUI || (w.element && !w.element.isConnected)) {
                rebuildLoraUI(node, true);
            } else {
                w.cllaRender?.();
            }
        }, 300);
    },
});
