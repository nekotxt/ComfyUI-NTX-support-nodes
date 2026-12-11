// CREATED WITH CLAUDE
//
// Central RMB (right-click) menu grouping for the whole addon.
//
// Every addon menu entry used to be pushed straight onto LiteGraph's node or
// canvas context menu from its own feature file, so the entries ended up
// scattered among the native menu items. Instead each feature file now
// registers its entries here, and this module injects them all under a single
// submenu named after ADDON_NAME (config.js) — one tidy section per menu.
//
// Feature files call registerNodeMenu()/registerCanvasMenu() at import time
// with a contributor function:
//   - node contributors receive the right-clicked node and return the menu
//     items to show for it (or an empty array when they don't apply to it),
//   - canvas contributors take no argument and return the empty-canvas items.
// A contributor may return a single item or an array of items; falsy results
// are ignored.
//
// The canvas section additionally starts with a built-in "Add node" entry that
// opens the addon's own node tree (the same one found under the native
// "Add Node" > ADDON_NAME submenu), so the addon's nodes can be added from the
// top-level canvas menu without digging through every installed pack, and ends
// with a "Restart ComfyUI" entry (see the Restart section below).

import { app } from "../../../scripts/app.js";
import { api } from "../../../scripts/api.js";
import { ADDON_NAME, API_PREFIX } from "./config.js";

const nodeContributors = [];
const canvasContributors = [];

export function registerNodeMenu(fn) {
    if (typeof fn === "function") nodeContributors.push(fn);
}

export function registerCanvasMenu(fn) {
    if (typeof fn === "function") canvasContributors.push(fn);
}

// Run every contributor and flatten their results into one item list.
function collect(contributors, arg) {
    const items = [];
    for (const fn of contributors) {
        let produced;
        try {
            produced = fn(arg);
        } catch (err) {
            console.error(`[${ADDON_NAME}] menu contributor failed`, err);
            continue;
        }
        if (Array.isArray(produced)) {
            for (const item of produced) if (item) items.push(item);
        } else if (produced) {
            items.push(produced);
        }
    }
    return items;
}

// Append the collected items to a menu as one inline section: a separator, a
// greyed non-clickable header (a `disabled` item), then the items themselves —
// so every option stays directly visible instead of hidden behind a submenu.
function appendGroup(options, items) {
    if (!items.length) return;
    options.push(null);                                     // separator above the section
    options.push({ content: ADDON_NAME, disabled: true });  // section header
    for (const item of items) options.push(item);           // a null item is a separator
    options.push(null);                                     // separator below the section
}

// Root category the python side registers every node under (ADDON_CATEGORY in
// config_variables.py, which equals ADDON_NAME) — with the trailing slash the
// litegraph category helpers expect for a path prefix.
const ROOT_CATEGORY = ADDON_NAME + "/";

const compareByContent = (a, b) =>
    (a.content ?? "").localeCompare(b.content ?? "", undefined, { numeric: true, sensitivity: "base" });

// Open a submenu listing the sub-categories and nodes found directly under
// `baseCategory` (a "path/" prefix). Mirrors the closure litegraph uses for its
// own "Add Node" menu (LGraphCanvas.onMenuAdd), which cannot be started from a
// category other than the root, so it is re-implemented here scoped to the
// addon's tree. Nodes are created at the position of the initial right-click.
function openAddNodeSubmenu(baseCategory, e, prevMenu) {
    const canvas = app.canvas;
    const graph = canvas?.graph;
    if (!graph) return;
    const filter = canvas.filter || graph.filter;

    const categoryEntries = [];
    for (const category of LiteGraph.getNodeTypesCategories(filter)) {
        if (!category.startsWith(baseCategory)) continue;
        const name = category.slice(baseCategory.length).split("/", 1)[0];
        if (!name) continue;
        const path = baseCategory + name + "/";
        if (categoryEntries.some((entry) => entry.value === path)) continue;
        categoryEntries.push({
            value: path,
            content: name,
            has_submenu: true,
            callback: (value, _event, _mouseEvent, contextMenu) =>
                openAddNodeSubmenu(value.value, e, contextMenu),
        });
    }
    categoryEntries.sort(compareByContent);

    const nodeEntries = [];
    for (const type of LiteGraph.getNodeTypesInCategory(baseCategory.slice(0, -1), filter)) {
        if (type.skip_list) continue;
        nodeEntries.push({
            value: type.type,
            content: type.title,
            has_submenu: false,
            callback: (value, _event, _mouseEvent, contextMenu) => {
                const firstEvent = contextMenu.getFirstEvent();
                graph.beforeChange();
                const node = LiteGraph.createNode(value.value);
                if (node) {
                    node.pos = canvas.convertEventToCanvasOffset(firstEvent);
                    graph.add(node);
                } else {
                    console.warn(`[${ADDON_NAME}] failed to create node of type:`, value.value);
                }
                graph.afterChange();
            },
        });
    }
    nodeEntries.sort(compareByContent);

    new LiteGraph.ContextMenu([...categoryEntries, ...nodeEntries], { event: e, parentMenu: prevMenu });
}

// The "Add node" entry that heads the addon's canvas section.
function addNodeEntry() {
    return {
        content: "Add node",
        has_submenu: true,
        callback: (_value, _options, e, prevMenu) => {
            openAddNodeSubmenu(ROOT_CATEGORY, e, prevMenu);
            return false;
        },
    };
}

// --- Restart ComfyUI -----------------------------------------------------------
//
// ComfyUI has no restart of its own: the entry goes through ComfyUI-Manager's
// reboot route (the one behind the Manager's own RESTART buttons), or through
// the desktop app's restartApp() when running inside it. The route moved from
// /manager/reboot to /v2/manager/reboot in newer Managers, so the prefix is
// found once at setup by probing the matching GET .../version route; with no
// Manager (and no desktop app) the entry is not shown at all.

let managerPrefix = null;   // "/manager" or "/v2/manager" once detected

async function detectManager() {
    for (const prefix of ["/manager", "/v2/manager"]) {
        try {
            const res = await api.fetchApi(prefix + "/version");
            if (res.ok) { managerPrefix = prefix; return; }
        } catch { /* try the next one */ }
    }
}

function toast(severity, detail, life = 6000) {
    const t = app.extensionManager?.toast;
    if (t?.add) t.add({ severity, summary: "Restart ComfyUI", detail, life });
    else if (severity === "error") alert(detail);
}

// ask the user to confirm, through the frontend's dialog when it is there
async function confirmDialog(title, message) {
    const dialog = app.extensionManager?.dialog;
    if (typeof dialog?.confirm === "function") return (await dialog.confirm({ title, message, type: "default" })) === true;
    return window.confirm(`${title}\n\n${message}`);
}

// Running + pending prompts, or null when the queue cannot be read.
async function busyJobs() {
    try {
        const q = await api.getQueue();
        return (q?.Running?.length ?? 0) + (q?.Pending?.length ?? 0);
    } catch {
        return null;
    }
}

// Whether the server answers right now (short timeout, never cached).
async function serverUp() {
    try {
        const res = await fetch(api.apiURL("/system_stats") + "?t=" + Date.now(), {
            cache: "no-store",
            signal: AbortSignal.timeout(2000),
        });
        return res.ok;
    } catch {
        return false;
    }
}

const sleep = (ms) => new Promise((r) => setTimeout(r, ms));

// After the reboot request: wait for the old server to go away, then for the
// new one to answer, then reload the page so the frontend (and every addon's
// JavaScript) is loaded fresh against the restarted server.
async function waitAndReload() {
    let down = false;
    for (let i = 0; i < 60 && !down; i++) {     // up to ~1 min to go down
        down = !(await serverUp());
        if (!down) await sleep(1000);
    }
    if (!down) {
        toast("error", "The server did not shut down: the restart did not happen. Check the ComfyUI console.", 0);
        return;
    }
    for (let i = 0; i < 600; i++) {             // up to ~10 min to come back
        await sleep(1000);
        if (await serverUp()) {
            location.reload();
            return;
        }
    }
    toast("error", "The server has not come back after 10 minutes. Check the ComfyUI console.", 0);
}

let restarting = false;
async function restartComfyUI() {
    if (restarting) return;

    const jobs = await busyJobs();
    const warning = jobs
        ? `\n\n${jobs} job${jobs === 1 ? " is" : "s are"} running or queued and will be lost.`
        : "";
    if (!(await confirmDialog("Restart ComfyUI", "Restart the ComfyUI server? The page reloads once it is back." + warning))) return;

    if ("electronAPI" in window) {
        window.electronAPI.restartApp();
        return;
    }
    if (!managerPrefix) {
        toast("error", "ComfyUI-Manager was not found: it provides the restart.");
        return;
    }

    restarting = true;
    try {
        // Recent Managers reject a body-less POST that is not declared as JSON
        // (400, a CSRF guard), so the request carries the header and an empty
        // JSON body, as the Manager's own RESTART button does.
        const res = await api.fetchApi(managerPrefix + "/reboot", {
            method: "POST",
            headers: { "Content-Type": "application/json" },
            body: "{}",
        });
        if (res.status === 403) {
            toast("error", "ComfyUI-Manager refused the restart: its security_level is too strict (needs 'middle' or lower).", 0);
            restarting = false;
            return;
        }
        if (!res.ok) {
            const text = (await res.text().catch(() => "")).trim();
            toast("error", `ComfyUI-Manager refused the restart (HTTP ${res.status})${text ? ": " + text : "."}`, 0);
            restarting = false;
            return;
        }
    } catch {
        // the server usually drops the connection while restarting: expected
    }
    toast("info", "Restarting… the page reloads when the server is back.", 0);
    await waitAndReload();
    restarting = false;
}

function restartEntry() {
    if (!managerPrefix && !("electronAPI" in window)) return null;
    // red exclamation emoji: flags the entry as one that drops the server
    return { content: "❗ Restart ComfyUI", callback: () => { restartComfyUI(); } };
}

let installed = false;
function installGroupedMenu() {
    const LGraphCanvas = window.LGraphCanvas || app.canvas?.constructor;
    if (installed || !LGraphCanvas?.prototype) return;
    installed = true;

    // Every node's RMB menu.
    const origNodeMenu = LGraphCanvas.prototype.getNodeMenuOptions;
    LGraphCanvas.prototype.getNodeMenuOptions = function (node) {
        const options = origNodeMenu.apply(this, arguments);
        appendGroup(options, collect(nodeContributors, node));
        return options;
    };

    // The empty-canvas RMB menu (no node).
    const origCanvasMenu = LGraphCanvas.prototype.getCanvasMenuOptions;
    LGraphCanvas.prototype.getCanvasMenuOptions = function () {
        const options = origCanvasMenu.apply(this, arguments);
        const items = [addNodeEntry(), ...collect(canvasContributors, null)];
        const restart = restartEntry();
        if (restart) items.push(null, restart);   // separator, then Restart last
        appendGroup(options, items);
        return options;
    };
}

app.registerExtension({
    name: API_PREFIX + ".menu",
    // setup() runs after all feature files have imported and registered their
    // contributors, and after LGraphCanvas exists, so the patch is safe here.
    setup() {
        installGroupedMenu();
        detectManager();
    },
});
