// CREATED WITH CLAUDE
//
// Workflow-wide maintenance commands, shown in the addon section of the
// empty-canvas RMB menu (see menu.js):
//
//   - "Fix path separators for this OS"
//       Scans every node of the open workflow (root graph and all subgraphs)
//       and rewrites file references so they use the separator of the OS the
//       ComfyUI *server* runs on ('\' on Windows, '/' elsewhere). A workflow
//       saved on Linux then loads its models on Windows and vice versa.
//       What gets rewritten:
//         * combo widgets (model / lora / vae / image pickers ...): the value is
//           switched only when it is missing from the widget's list and the
//           separator-flipped form is in it — so only real, existing entries
//           are ever selected;
//         * plain string widgets holding a model file path (by extension);
//         * JSON strings and object values that carry such paths, e.g. the LoRA
//           Stack nodes of this addon (JSON state) or rgthree's Power Lora
//           Loader (object value with a `lora` field).
//       URLs ("://") are never touched.
//
//   - "Unpin all"
//       Unpins every node and every group, in the root graph and all subgraphs.
//
// Both commands are recorded as a single undo step and report a summary toast.

import { app } from "../../../scripts/app.js";
import { api } from "../../../scripts/api.js";
import { ADDON_NAME } from "./config.js";
import { registerCanvasMenu } from "./menu.js";

// Extensions that mark a free string (not a combo) as a model file path.
const MODEL_EXTENSIONS = [
    ".safetensors", ".sft", ".ckpt", ".pt", ".pth", ".bin", ".gguf", ".onnx", ".pkl",
];

// --- helpers ------------------------------------------------------------------

function toast(severity, summary, detail) {
    try {
        app.extensionManager?.toast?.add({ severity, summary, detail, life: 5000 });
    } catch {
        console.log(`[${ADDON_NAME}] ${summary}: ${detail}`);
    }
}

// The root graph plus every subgraph definition, so nodes hidden inside
// subgraphs are reached too.
function allGraphs() {
    const root = app.rootGraph ?? app.graph;
    if (!root) return [];
    const graphs = [root];
    const subs = root.subgraphs;
    if (subs && typeof subs.values === "function") graphs.push(...subs.values());
    return graphs;
}

// Record the changes as one undo step and mark the workflow as modified.
function commitChange() {
    const tracker = app.extensionManager?.workflow?.activeWorkflow?.changeTracker;
    try {
        if (typeof tracker?.captureCanvasState === "function") tracker.captureCanvasState();
        else tracker?.checkState?.();
    } catch (err) {
        console.warn(`[${ADDON_NAME}] could not record the change`, err);
    }
    app.canvas?.setDirty?.(true, true);
    app.graph?.setDirtyCanvas?.(true, true);
}

// --- separator fix ------------------------------------------------------------

// Server OS, from ComfyUI's own /system_stats. `system.os` is sys.platform
// ("win32", "linux", "darwin") on current ComfyUI; older builds sent os.name
// ("nt" / "posix"), so both Windows spellings are accepted.
async function serverIsWindows() {
    const res = await api.fetchApi("/system_stats");
    if (!res.ok) throw new Error(`/system_stats returned ${res.status}`);
    const data = await res.json();
    const os = String(data?.system?.os ?? "").toLowerCase();
    if (!os) throw new Error("/system_stats has no system.os");
    return os === "nt" || os.startsWith("win");
}

function looksLikeModelPath(s, wrongSep) {
    if (typeof s !== "string" || !s.includes(wrongSep) || s.includes("://")) return false;
    const lower = s.toLowerCase();
    return MODEL_EXTENSIONS.some((ext) => lower.endsWith(ext));
}

// Walk a parsed JSON / object value, rewriting every path-like string in place.
// Returns how many strings were changed.
function fixPathsInObject(obj, wrongSep, rightSep, seen = new Set()) {
    if (!obj || typeof obj !== "object" || seen.has(obj)) return 0;
    seen.add(obj);
    let changed = 0;
    for (const key of Object.keys(obj)) {
        const v = obj[key];
        if (typeof v === "string") {
            if (looksLikeModelPath(v, wrongSep)) {
                obj[key] = v.replaceAll(wrongSep, rightSep);
                changed++;
            }
        } else if (v && typeof v === "object") {
            changed += fixPathsInObject(v, wrongSep, rightSep, seen);
        }
    }
    return changed;
}

function comboValues(widget, node) {
    let values = widget.options?.values;
    if (typeof values === "function") {
        try { values = values(widget, node); } catch { values = null; }
    }
    return Array.isArray(values) ? values : null;
}

// Fix one widget; returns { changed, unresolved } where `unresolved` is a combo
// value that contains the wrong separator but matches no list entry either way.
function fixWidget(widget, node, wrongSep, rightSep) {
    const value = widget.value;

    // Combo: pick the flipped entry only if it really exists in the list.
    const values = widget.type === "combo" ? comboValues(widget, node) : null;
    if (values) {
        if (typeof value !== "string" || !value.includes(wrongSep) || values.includes(value)) {
            return { changed: 0 };
        }
        const flipped = value.replaceAll(wrongSep, rightSep);
        if (values.includes(flipped)) {
            widget.value = flipped;
            return { changed: 1 };
        }
        return { changed: 0, unresolved: value };
    }

    if (typeof value === "string") {
        // JSON state (e.g. the addon's LoRA Stack widgets).
        const trimmed = value.trim();
        if ((trimmed.startsWith("{") || trimmed.startsWith("[")) && value.includes(wrongSep)) {
            let parsed;
            try { parsed = JSON.parse(trimmed); } catch { parsed = undefined; }
            if (parsed && typeof parsed === "object") {
                const n = fixPathsInObject(parsed, wrongSep, rightSep);
                if (n) widget.value = JSON.stringify(parsed);
                return { changed: n };
            }
        }
        // Plain path string.
        if (looksLikeModelPath(value, wrongSep)) {
            widget.value = value.replaceAll(wrongSep, rightSep);
            return { changed: 1 };
        }
        return { changed: 0 };
    }

    // Object value (e.g. rgthree Power Lora Loader: { on, lora, strength }).
    if (value && typeof value === "object") {
        const n = fixPathsInObject(value, wrongSep, rightSep);
        if (n) {
            try { widget.value = value; } catch { /* read-only value: mutated in place */ }
        }
        return { changed: n };
    }

    return { changed: 0 };
}

async function fixPathSeparators() {
    let isWindows;
    try {
        isWindows = await serverIsWindows();
    } catch (err) {
        console.error(`[${ADDON_NAME}] cannot read the server OS`, err);
        toast("error", "Fix path separators", "Could not read the server OS from /system_stats.");
        return;
    }
    const rightSep = isWindows ? "\\" : "/";
    const wrongSep = isWindows ? "/" : "\\";
    const osLabel = isWindows ? "Windows" : "Linux/macOS";

    let paths = 0;
    const touchedNodes = new Set();
    const unresolved = [];

    for (const graph of allGraphs()) {
        for (const node of graph.nodes ?? graph._nodes ?? []) {
            for (const widget of node.widgets ?? []) {
                let result;
                try {
                    result = fixWidget(widget, node, wrongSep, rightSep);
                } catch (err) {
                    console.warn(`[${ADDON_NAME}] path fix failed on #${node.id} ${widget.name}`, err);
                    continue;
                }
                if (result.changed) {
                    paths += result.changed;
                    touchedNodes.add(node);
                }
                if (result.unresolved) {
                    unresolved.push(`#${node.id} ${node.title ?? node.type} › ${widget.name}: ${result.unresolved}`);
                }
            }
        }
    }

    if (paths) commitChange();

    if (unresolved.length) {
        console.warn(`[${ADDON_NAME}] paths not found in their list (left unchanged):\n` + unresolved.join("\n"));
    }

    const parts = [
        paths
            ? `Fixed ${paths} path${paths === 1 ? "" : "s"} in ${touchedNodes.size} node${touchedNodes.size === 1 ? "" : "s"} (${osLabel}).`
            : `No path needed fixing (${osLabel}).`,
    ];
    if (unresolved.length) {
        parts.push(`${unresolved.length} value${unresolved.length === 1 ? "" : "s"} not found in their list, left unchanged (see console).`);
    }
    toast(unresolved.length ? "warn" : paths ? "success" : "info", "Fix path separators", parts.join(" "));
}

// --- unpin all ----------------------------------------------------------------

function unpinItem(item) {
    if (!item?.pinned && !item?.flags?.pinned) return false;
    if (typeof item.unpin === "function") item.unpin();
    else if (typeof item.pin === "function") item.pin(false);
    else if (item.flags) delete item.flags.pinned;
    return true;
}

function unpinAll() {
    let nodes = 0;
    let groups = 0;
    for (const graph of allGraphs()) {
        for (const node of graph.nodes ?? graph._nodes ?? []) if (unpinItem(node)) nodes++;
        for (const group of graph.groups ?? graph._groups ?? []) if (unpinItem(group)) groups++;
    }
    if (nodes || groups) commitChange();
    toast(
        nodes || groups ? "success" : "info",
        "Unpin all",
        nodes || groups
            ? `Unpinned ${nodes} node${nodes === 1 ? "" : "s"}, ${groups} group${groups === 1 ? "" : "s"}.`
            : "Nothing was pinned.",
    );
}

// --- registration -------------------------------------------------------------

registerCanvasMenu(() => [
    { content: "Fix path separators for this OS", callback: () => { fixPathSeparators(); } },
    { content: "Unpin all", callback: () => unpinAll() },
]);
