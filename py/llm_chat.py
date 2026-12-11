"""An interactive chat with an OpenAI v1 compatible LLM, held in a panel on the node.

The panel talks to the server through the routes below, without going through the queue, and the
answers stream in as they are generated. Each conversation is a JSON file in
input/ntx_llm_chats/<chat_name>.json, so it survives restarts and is never
written into the workflow or the metadata of saved images; the node only stores the chat name.
Images attached in the panel are uploaded to the same folder (input/ntx_llm_chats) and the
conversation keeps a reference to them, not their pixels. Conversations saved before the images moved
there may point to the temp folder, which ComfyUI empties at startup: such missing images are left out
and their turns are sent as text only.

When the workflow is queued the node outputs the conversation, so its last answer (or the whole
history, for an OpenAI Compatible Chat node) can feed the rest of the graph.

Images can also come from the graph: the panel's 'Collect media' button runs only this node (and what
feeds its image inputs), the node saves the images to the same folder and reports them in its
UI output, and the panel adds them to the message being written. A normal run reports them too, but the
panel ignores them unless it asked.

A stored conversation is a list of turns:
    {"role": "user", "text": "...", "images": [{"filename": "...", "subfolder": "ntx_llm_chats", "type": "input"}]}
    {"role": "assistant", "text": "...", "reasoning": "...", "model": "...", "stopped": true}
An image ref may also carry a "label": the text sent right before that image (OpenAI Chat's
"Reference image 1:", or a video's header and frame timestamp).

The OpenAI Compatible Chat node keeps its chats as trees of exchanges instead (version 2, see TREE CHATS below).
This panel shows such a chat down to its saved exchange, and does not change it.
"""

import asyncio
import base64
import hashlib
import json
import os
import re
import threading

from datetime import datetime
from pathlib import Path

import aiohttp
import numpy as np
from aiohttp import web
from PIL import Image
from comfy_api.latest import io
from server import PromptServer
import folder_paths

from ..config_variables import ADDON_PREFIX, ADDON_CATEGORY, API_PREFIX
from .logging import logger
from .utils import LLM_HISTORY_TYPE
from .llm_openai import (DEFAULT_BASE_URL, build_body, content_to_text, normalize_base_url, pil_to_data_url,
                         resolve_api_key, split_images, split_reasoning, with_system, user_message)

# ===== STORAGE ============================================================================================================================

CHATS_DIR = Path(folder_paths.get_input_directory()) / "ntx_llm_chats"
IMAGES_SUBFOLDER = "ntx_llm_chats"     # input subfolder of the chat images, next to the chats (as the panel uploads)
CHAT_NAME_RE = re.compile(r"[\w][\w .\-]{0,99}")

def chat_path(name: str):
    name = (name or "").strip()
    if not CHAT_NAME_RE.fullmatch(name) or name.endswith("."):
        raise ValueError(f"Invalid chat name '{name}': use letters, digits, spaces, '_', '-' and '.' (up to 100 characters)")
    return CHATS_DIR / f"{name}.json"

def read_chat_file(name: str):
    """The raw content of the chat file, or None when there is no such file."""
    path = chat_path(name)
    if not path.is_file():
        return None
    try:
        return json.loads(path.read_text(encoding="utf-8"))
    except Exception as e:
        raise ValueError(f"Cannot read chat '{name}': {e}") from None

def is_tree(data) -> bool:
    return isinstance(data, dict) and data.get("version") == 2

def is_tree_chat(name: str) -> bool:
    try:
        return is_tree(read_chat_file(name))
    except ValueError:
        return False

def load_turns(name: str) -> list[dict]:
    """The conversation as a list of turns. A tree chat (version 2) gives the path to its head."""
    data = read_chat_file(name)
    if data is None:
        return []
    if is_tree(data):
        tree = clean_tree(data)
        return path_turns(tree, tree["head"])
    return clean_turns(data.get("turns", []) if isinstance(data, dict) else data)

def write_chat_file(name: str, data: dict):
    path = chat_path(name)
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_suffix(".json_new")
    tmp.write_text(json.dumps(data, indent=2, ensure_ascii=False), encoding="utf-8")
    os.replace(tmp, path)

def save_turns(name: str, turns: list[dict]):
    if is_tree_chat(name):
        raise ValueError(TREE_READ_ONLY)
    write_chat_file(name, {"version": 1, "turns": turns})

def clean_image_ref(ref) -> dict | None:
    if not isinstance(ref, dict) or not isinstance(ref.get("filename"), str) or not ref["filename"]:
        return None
    clean = {"filename": ref["filename"], "subfolder": str(ref.get("subfolder") or ""), "type": str(ref.get("type") or "input")}
    if ref.get("label"):
        clean["label"] = str(ref["label"])   # text sent right before the image (e.g. "Reference video 1 ...: 0.0 s")
    return clean

def clean_turns(turns) -> list[dict]:
    """Keep only well formed turns and fields, whatever the client or the file holds."""
    result = []
    for turn in turns if isinstance(turns, list) else []:
        if not isinstance(turn, dict) or turn.get("role") not in ("user", "assistant"):
            continue
        clean = {"role": turn["role"], "text": str(turn.get("text") or "")}
        if turn["role"] == "user":
            clean["images"] = [r for r in map(clean_image_ref, turn.get("images") or []) if r]
        else:
            for key in ("reasoning", "model"):
                if turn.get(key):
                    clean[key] = str(turn[key])
            if turn.get("stopped"):
                clean["stopped"] = True
        result.append(clean)
    return result

def image_ref_path(ref: dict) -> str:
    base = folder_paths.get_directory_by_type(ref.get("type", "input"))
    if base is None:
        raise ValueError(f"Unknown image folder type '{ref.get('type')}'")
    base = os.path.abspath(base)
    path = os.path.abspath(os.path.join(base, ref.get("subfolder", ""), ref["filename"]))
    if os.path.commonpath([base, path]) != base:
        raise ValueError(f"Image path outside the {ref.get('type')} folder: {ref['filename']}")
    return path

def trim_turns(turns: list[dict], max_turns: int) -> list[dict]:
    """Keep the last max_turns user turns and what follows each of them (0 = everything)."""
    if max_turns <= 0:
        return turns
    user_idx = [i for i, t in enumerate(turns) if t["role"] == "user"]
    if len(user_idx) <= max_turns:
        return turns
    return turns[user_idx[-max_turns]:]

def turns_to_messages(turns: list[dict], max_image_size: int, image_format: str, warnings: list | None = None) -> list[dict]:
    """Stored turns to OpenAI messages; images are read from disk and inlined as data URLs.
    Images whose file is gone (deleted, or in the temp folder emptied at startup) are left out with a single notice."""
    messages = []
    missing = 0
    for turn in turns:
        if turn["role"] == "assistant":
            messages.append({"role": "assistant", "content": turn["text"]})
            continue
        urls = []
        for ref in turn.get("images", []):
            try:
                with Image.open(image_ref_path(ref)) as pil:
                    urls.append((ref.get("label", ""), pil_to_data_url(pil, max_image_size, image_format)))
            except FileNotFoundError:
                missing += 1
            except Exception as e:
                message = f"image {ref['filename']} skipped: {e}"
                logger.warning(f"LLMChat: {message}")
                if warnings is not None:
                    warnings.append(message)
        messages.append(user_message(turn["text"], urls))
    if missing:
        message = f"{missing} image(s) of earlier messages are no longer available and were left out"
        logger.info(f"LLMChat: {message}")
        if warnings is not None:
            warnings.append(message)
    return merge_same_role(messages)

def merge_same_role(messages: list[dict]) -> list[dict]:
    """Join consecutive messages of the same role (left by deleted turns): many chat templates require
    user and assistant to alternate and reject the request otherwise."""
    def parts(content):
        return [{"type": "text", "text": content}] if isinstance(content, str) else list(content)
    merged = []
    for message in messages:
        if merged and merged[-1]["role"] == message["role"]:
            previous = merged[-1]["content"]
            if isinstance(previous, str) and isinstance(message["content"], str):
                merged[-1] = {"role": message["role"], "content": f"{previous}\n\n{message['content']}"}
            else:
                merged[-1] = {"role": message["role"], "content": parts(previous) + parts(message["content"])}
        else:
            merged.append(message)
    return merged

def transcript(turns: list[dict]) -> str:
    parts = []
    for turn in turns:
        label = "User" if turn["role"] == "user" else "Assistant"
        images = f" [{len(turn['images'])} image(s)]" if turn.get("images") else ""
        parts.append(f"{label}{images}:\n{turn['text']}")
    return "\n\n".join(parts)

# ===== TREE CHATS (version 2) =============================================================================================================
#
# The OpenAI Compatible Chat node records every exchange it rolls (its prompt and the answer) under an id that is the
# path from the root of the chat: roots are 1, 2, 3 ...; the children of 2.2 are 2.2.1, 2.2.2 ... so the linear
# conversation leading to any exchange is the chain of its prefixes (2.2.1 -> 2, 2.2, 2.2.1).
#     {"version": 2, "head": "2.2", "nodes": {"2": {"user": {"text": "...", "images": [...]},
#                                                   "assistant": {"text": "...", "reasoning": "...", "model": "..."},
#                                                   "context": [turns], "created": "..."}, ...}}
# "context" (root exchanges only) holds the conversation that came from the node's history input before it.
# The node's Duplicate button copies an exchange as its next sibling, with the prompt and answer as edited in its dialog:
# the copy also holds "copied_from" (the source id) and, when its text differs from the model's roll, "edited": true.
# Stored exchanges are never changed in place.
# "head" is the exchange saved last: opening the chat starts from there, and the LLM Chat panel shows the path to it.
# Linear chats (version 1) are read as a single chain 1, 1.1, 1.1.1 ... and rewritten as trees on the first new exchange.

TREE_READ_ONLY = ("This chat has branches (it was made by an OpenAI Compatible Chat node): "
                  "it can be read here, but not changed")
CHAT_ID_RE = re.compile(r"[1-9]\d{0,5}(?:\.[1-9]\d{0,5})*")
TREE_LOCKS: dict[str, threading.Lock] = {}
TREE_LOCKS_GUARD = threading.Lock()

def tree_lock(name: str) -> threading.Lock:
    with TREE_LOCKS_GUARD:
        return TREE_LOCKS.setdefault(name.strip().lower(), threading.Lock())   # file names are case-insensitive on Windows

def id_key(chat_id: str) -> tuple:
    return tuple(int(p) for p in chat_id.split("."))

def parent_id(chat_id: str) -> str:
    return chat_id.rpartition(".")[0]

def path_ids(chat_id: str) -> list[str]:
    """2.2.1 -> [2, 2.2, 2.2.1]; '' -> []"""
    if not chat_id:
        return []
    parts = chat_id.split(".")
    return [".".join(parts[:k]) for k in range(1, len(parts) + 1)]

def clean_entry(entry) -> dict | None:
    if not isinstance(entry, dict):
        return None
    user = entry.get("user") if isinstance(entry.get("user"), dict) else {}
    clean = {"user": clean_turns([{**user, "role": "user"}])[0]}
    clean["user"].pop("role")
    answer = entry.get("assistant")
    if isinstance(answer, dict):
        clean["assistant"] = clean_turns([{**answer, "role": "assistant"}])[0]
        clean["assistant"].pop("role")
    context = clean_turns(entry.get("context"))
    if context:
        clean["context"] = context
    if entry.get("created"):
        clean["created"] = str(entry["created"])
    if isinstance(entry.get("copied_from"), str) and CHAT_ID_RE.fullmatch(entry["copied_from"]):
        clean["copied_from"] = entry["copied_from"]
    if entry.get("edited"):
        clean["edited"] = True
    return clean

def empty_tree() -> dict:
    return {"version": 2, "head": "", "nodes": {}}

def clean_tree(data: dict) -> dict:
    """Well formed exchanges only, in id order; an exchange whose ancestors are missing cannot be reached and is left out."""
    raw = data.get("nodes") if isinstance(data.get("nodes"), dict) else {}
    nodes = {}
    for chat_id in sorted((k for k in raw if isinstance(k, str) and CHAT_ID_RE.fullmatch(k)), key=id_key):
        entry = clean_entry(raw[chat_id])
        if entry is not None and (not parent_id(chat_id) or parent_id(chat_id) in nodes):
            nodes[chat_id] = entry
    head = data.get("head") if data.get("head") in nodes else ""
    return {"version": 2, "head": head, "nodes": nodes}

def turns_to_tree(turns: list[dict]) -> dict:
    """A linear chat (version 1) as a single chain 1, 1.1, 1.1.1 ...: each user turn with the answers after it.
    The tree is marked 'legacy' (not saved): until it is rewritten, an empty chat_id continues from its head."""
    exchanges = []
    for turn in turns:
        if turn["role"] == "user" or not exchanges:
            user = {"text": turn["text"], "images": turn.get("images", [])} if turn["role"] == "user" else {"text": "", "images": []}
            exchanges.append({"user": user})
            if turn["role"] == "user":
                continue
        answer = {k: v for k, v in turn.items() if k != "role"}
        if "assistant" in exchanges[-1]:      # consecutive answers (left by deleted turns): joined
            previous = exchanges[-1]["assistant"]
            answer = {**previous, **answer, "text": "\n\n".join(t for t in (previous["text"], answer["text"]) if t)}
        exchanges[-1]["assistant"] = answer
    tree, chat_id = empty_tree(), ""
    for entry in exchanges:
        chat_id = f"{chat_id}.1" if chat_id else "1"
        tree["nodes"][chat_id] = entry
    tree["head"] = chat_id
    tree["legacy"] = True
    return tree

def load_tree(name: str) -> dict:
    """The chat as a tree: empty when it does not exist yet, a single chain when it is a linear (version 1) chat."""
    data = read_chat_file(name)
    if data is None:
        return empty_tree()
    if is_tree(data):
        return clean_tree(data)
    return turns_to_tree(clean_turns(data.get("turns", []) if isinstance(data, dict) else data))

def save_tree(name: str, tree: dict):
    write_chat_file(name, {"version": 2, "head": tree.get("head", ""), "nodes": tree["nodes"]})

def check_chat_id(tree: dict, name: str, chat_id: str):
    if chat_id and chat_id not in tree["nodes"]:
        raise ValueError(f"The chat '{name}' has no exchange '{chat_id}': use Pick to choose one, or New")

def path_turns(tree: dict, chat_id: str) -> list[dict]:
    """The linear conversation from the root down to chat_id (included), as stored turns."""
    turns = []
    for i in path_ids(chat_id):
        entry = tree["nodes"][i]
        turns.extend(dict(t) for t in entry.get("context", []))
        turns.append({"role": "user", **entry["user"]})
        if entry.get("assistant"):
            turns.append({"role": "assistant", **entry["assistant"]})
    return turns

def next_child_id(tree: dict, parent: str) -> str:
    siblings = [int(i.rpartition(".")[2]) for i in tree["nodes"] if parent_id(i) == parent]
    n = max(siblings, default=0) + 1
    return f"{parent}.{n}" if parent else str(n)

def add_exchange(name: str, parent: str, entry: dict) -> str:
    """Store a new exchange as the next child of parent ('' = a new root); returns its id."""
    with tree_lock(name):
        tree = load_tree(name)
        check_chat_id(tree, name, parent)
        chat_id = next_child_id(tree, parent)
        tree["nodes"][chat_id] = clean_entry(entry)
        save_tree(name, tree)
        return chat_id

def set_head(name: str, chat_id: str) -> dict:
    with tree_lock(name):
        tree = load_tree(name)
        check_chat_id(tree, name, chat_id)
        tree["head"] = chat_id
        save_tree(name, tree)
        return tree

def duplicate_exchange(name: str, chat_id: str, user_text: str | None = None, answer_text: str | None = None) -> dict:
    """Copy exchange chat_id (or, for a linear chat, its last one) as the next child of its parent, with the prompt and
    the answer replaced by user_text / answer_text when given, and make the copy the chat's saved exchange.
    An answer that changes loses its reasoning and its 'stopped' mark (they belonged to the model's roll); an empty
    answer leaves the copy without one. Returns the copy's id."""
    with tree_lock(name):
        tree = load_tree(name)
        source_id = effective_chat_id(tree, chat_id)
        if not source_id:
            raise ValueError("No exchange to duplicate: Pick one first")
        check_chat_id(tree, name, source_id)
        source = tree["nodes"][source_id]
        copy = json.loads(json.dumps(source))                       # the image refs and the context are copied as they are
        edited = bool(source.get("edited"))
        if user_text is not None and str(user_text) != source["user"]["text"]:
            copy["user"]["text"] = str(user_text)
            edited = True
        old_answer = (source.get("assistant") or {}).get("text", "")
        if answer_text is not None and str(answer_text) != old_answer:
            edited = True
            if str(answer_text).strip():
                copy["assistant"] = {"text": str(answer_text), **({"model": source["assistant"]["model"]}
                                     if (source.get("assistant") or {}).get("model") else {})}
            else:
                copy.pop("assistant", None)                         # an empty answer would reach the model as an empty message
        copy["copied_from"] = source_id
        copy["created"] = datetime.now().isoformat(timespec="seconds")
        copy.pop("edited", None)
        if edited:
            copy["edited"] = True
        new_id = next_child_id(tree, parent_id(source_id))
        tree["nodes"][new_id] = clean_entry(copy)
        tree["head"] = new_id
        save_tree(name, tree)
        return {"id": new_id, "source": source_id}

def effective_chat_id(tree: dict, chat_id: str) -> str:
    """The exchange the next one follows: chat_id, or for a linear chat not yet rewritten as a tree, its last exchange."""
    chat_id = (chat_id or "").strip()
    return chat_id or (tree["head"] if tree.get("legacy") else "")

def path_fingerprint(name: str, chat_id: str):
    """Changes when the conversation leading to the exchange changes, not when other branches grow."""
    name = (name or "").strip()
    if not name:
        return None
    try:
        tree = load_tree(name)
        chat_id = effective_chat_id(tree, chat_id)
        check_chat_id(tree, name, chat_id)
    except ValueError:
        return None
    path = [tree["nodes"][i] for i in path_ids(chat_id)]
    return f"{chat_id}:{hashlib.sha1(json.dumps(path, sort_keys=True).encode('utf-8')).hexdigest()}"

def clip(text: str, size: int) -> str:
    text = " ".join((text or "").split())
    return text if len(text) <= size else text[:size - 1] + "…"

def tree_summary(tree: dict) -> dict:
    """What the Pick menu shows: every exchange with the start of its prompt and answer."""
    children = {}
    for i in tree["nodes"]:
        children[parent_id(i)] = children.get(parent_id(i), 0) + 1
    nodes = []
    for chat_id, entry in tree["nodes"].items():
        nodes.append({"id": chat_id, "user": clip(entry["user"]["text"], 120),
                      "answer": clip((entry.get("assistant") or {}).get("text", ""), 120),
                      "images": len(entry["user"].get("images", [])), "children": children.get(chat_id, 0),
                      "created": entry.get("created", ""), "copied_from": entry.get("copied_from", ""),
                      "edited": bool(entry.get("edited"))})
    return {"head": tree["head"], "legacy": bool(tree.get("legacy")), "nodes": nodes}

# ===== STREAMING REQUEST ==================================================================================================================

async def stream_completion(settings: dict, messages: list[dict], on_delta):
    """POST the conversation with stream=true; on_delta(kind, text) gets every 'content' / 'reasoning' piece.
    Returns (content, reasoning, finish_reason, model). Servers that ignore 'stream' and answer with
    plain JSON are handled too."""
    url = normalize_base_url(settings.get("base_url", "")) + "/chat/completions"
    key = resolve_api_key(settings.get("api_key", ""))
    body = build_body(messages, str(settings.get("model", "")), float(settings.get("temperature", -1)),
                      int(settings.get("max_tokens", 0)), int(settings.get("seed", 0)), str(settings.get("extra_body", "")))
    body["stream"] = True
    headers = {"Content-Type": "application/json", "Accept": "text/event-stream, application/json"}
    if key:
        headers["Authorization"] = f"Bearer {key}"
    timeout = aiohttp.ClientTimeout(total=None, sock_connect=30, sock_read=max(5, int(settings.get("timeout", 300))))

    logger.info(f"LLMChat: {url} model={body.get('model', '<server default>')} messages={len(messages)} key={'yes' if key else 'no'}")
    content, reasoning, finish_reason, model = [], [], None, body.get("model", "")
    try:
        async with aiohttp.ClientSession(timeout=timeout) as session:
            async with session.post(url, json=body, headers=headers) as response:
                if response.status >= 400:
                    detail = (await response.text(errors="replace"))[:1000]
                    raise RuntimeError(f"HTTP {response.status} from {url}: {detail}")

                if "text/event-stream" not in response.headers.get("Content-Type", ""):
                    result = await response.json(content_type=None)
                    choices = result.get("choices") or []
                    if not choices:
                        raise RuntimeError(f"No choices in the response: {json.dumps(result)[:1000]}")
                    message = choices[0].get("message") or {}
                    text = content_to_text(message.get("content"))
                    thought = content_to_text(message.get("reasoning_content") or message.get("reasoning"))
                    if thought:
                        await on_delta("reasoning", thought)
                    if text:
                        await on_delta("content", text)
                    return text, thought, choices[0].get("finish_reason"), result.get("model", model)

                async for raw in response.content:
                    line = raw.decode("utf-8", errors="replace").strip()
                    if not line.startswith("data:"):
                        continue
                    data = line[5:].strip()
                    if data == "[DONE]":
                        break
                    try:
                        chunk = json.loads(data)
                    except json.JSONDecodeError:
                        continue
                    if chunk.get("error"):
                        raise RuntimeError(f"Server error: {json.dumps(chunk['error'])[:1000]}")
                    model = chunk.get("model") or model
                    for choice in chunk.get("choices") or []:
                        delta = choice.get("delta") or {}
                        thought = content_to_text(delta.get("reasoning_content") or delta.get("reasoning"))
                        if thought:
                            reasoning.append(thought)
                            await on_delta("reasoning", thought)
                        text = content_to_text(delta.get("content"))
                        if text:
                            content.append(text)
                            await on_delta("content", text)
                        finish_reason = choice.get("finish_reason") or finish_reason
    except aiohttp.ClientConnectorError as e:
        raise RuntimeError(f"Cannot reach {url}: {e}") from None
    except asyncio.TimeoutError:
        raise RuntimeError(f"No answer from {url} within {settings.get('timeout', 300)} seconds") from None
    return "".join(content), "".join(reasoning), finish_reason, model

# ===== API ROUTES =========================================================================================================================

CHAT_LOCKS: dict[str, asyncio.Lock] = {}

def error_response(e: Exception, status: int = 400):
    return web.json_response({"error": str(e)}, status=status)

@PromptServer.instance.routes.get(f"/{API_PREFIX}/llm_chat/list")
async def llm_chat_list(request):
    if not CHATS_DIR.is_dir():
        return web.json_response({"chats": []})
    files = sorted(CHATS_DIR.glob("*.json"), key=lambda p: p.stat().st_mtime, reverse=True)
    return web.json_response({"chats": [p.stem for p in files]})

@PromptServer.instance.routes.get(f"/{API_PREFIX}/llm_chat/load")
async def llm_chat_load(request):
    try:
        name = request.query.get("name", "")
        return web.json_response({"turns": load_turns(name), "read_only": is_tree_chat(name)})
    except Exception as e:
        return error_response(e)

@PromptServer.instance.routes.post(f"/{API_PREFIX}/llm_chat/save")
async def llm_chat_save(request):
    data = await request.json()
    name = data.get("name", "")
    try:
        if CHAT_LOCKS.get(name) and CHAT_LOCKS[name].locked():
            return error_response(RuntimeError("An answer is still being generated for this chat"), 409)
        turns = clean_turns(data.get("turns", []))
        save_turns(name, turns)
        return web.json_response({"turns": turns})
    except Exception as e:
        return error_response(e)

def save_data_url_image(url: str) -> dict | None:
    """A base64 data URL to a file in input/ntx_llm_chats, named by its content. None for other URLs."""
    match = re.match(r"data:image/(png|jpeg|jpg|webp|gif);base64,(.*)", url or "", re.S)
    if not match:
        return None
    raw = base64.b64decode(match[2])
    ext = "jpg" if match[1] in ("jpeg", "jpg") else match[1]
    name = f"history_{hashlib.sha1(raw).hexdigest()[:20]}.{ext}"
    folder = os.path.join(folder_paths.get_input_directory(), IMAGES_SUBFOLDER)
    path = os.path.join(folder, name)
    if not os.path.isfile(path):
        os.makedirs(folder, exist_ok=True)
        with open(path + ".new", "wb") as f:
            f.write(raw)
        os.replace(path + ".new", path)
    return {"filename": name, "subfolder": IMAGES_SUBFOLDER, "type": "input"}

def messages_to_turns(messages: list, last_reasoning: str = "", model: str = "") -> tuple[list[dict], int]:
    """OpenAI messages (an LLM_HISTORY) to stored chat turns; images in data URLs become files in input/ntx_llm_chats.
    Returns the turns and how many images could not be kept (remote URLs)."""
    turns, skipped = [], 0
    for message in messages or []:
        role = message.get("role") if isinstance(message, dict) else None
        if role not in ("user", "assistant"):
            continue                                   # system prompts belong to the node, not the chat
        content = message.get("content")
        texts, images = [], []
        if isinstance(content, list):
            # text parts before an image are its label (kept with it); those after the last image are the message text
            for part in content:
                if not isinstance(part, dict):
                    continue
                if part.get("type") == "text":
                    texts.append(str(part.get("text") or ""))
                elif part.get("type") == "image_url":
                    url = part.get("image_url", {}).get("url") if isinstance(part.get("image_url"), dict) else part.get("image_url")
                    ref = save_data_url_image(url)
                    label = "\n".join(t for t in texts if t)
                    texts = []
                    if ref:
                        if label:
                            ref["label"] = label
                        images.append(ref)
                    else:
                        skipped += 1
        else:
            texts.append(content_to_text(content))
        turn = {"role": role, "text": "\n\n".join(t for t in texts if t)}
        if role == "user":
            turn["images"] = images
        turns.append(turn)
    if turns and turns[-1]["role"] == "assistant":
        if last_reasoning:
            turns[-1]["reasoning"] = last_reasoning
        if model:
            turns[-1]["model"] = model
    return clean_turns(turns), skipped

@PromptServer.instance.routes.get(f"/{API_PREFIX}/llm_chat/tree")
async def llm_chat_tree(request):
    """The exchanges of a chat for the OpenAI Compatible Chat node's Pick menu (a linear chat as one chain)."""
    try:
        tree = await asyncio.to_thread(load_tree, request.query.get("name", ""))
        return web.json_response(tree_summary(tree))
    except Exception as e:
        return error_response(e)

@PromptServer.instance.routes.get(f"/{API_PREFIX}/llm_chat/exchange")
async def llm_chat_exchange(request):
    """The full text of one exchange ({name, id}; an empty id = a linear chat's last exchange), for the Duplicate dialog."""
    def read(name, chat_id):
        tree = load_tree(name)
        chat_id = effective_chat_id(tree, chat_id)
        if not chat_id:
            raise ValueError("No exchange to duplicate: Pick one first")
        check_chat_id(tree, name, chat_id)
        entry = tree["nodes"][chat_id]
        answer = entry.get("assistant") or {}
        return {"id": chat_id, "user": entry["user"]["text"], "answer": answer.get("text", ""),
                "reasoning": bool(answer.get("reasoning")), "model": answer.get("model", ""),
                "images": len(entry["user"].get("images", [])), "context": len(entry.get("context", [])),
                "edited": bool(entry.get("edited"))}
    try:
        return web.json_response(await asyncio.to_thread(read, request.query.get("name", ""), request.query.get("id", "").strip()))
    except Exception as e:
        return error_response(e)

@PromptServer.instance.routes.post(f"/{API_PREFIX}/llm_chat/duplicate")
async def llm_chat_duplicate(request):
    """Copy {name, chat_id} as its next sibling with {user, answer} as its texts (absent = unchanged); the copy becomes
    the chat's saved exchange. Answers {id, source}."""
    data = await request.json()
    try:
        user = data.get("user")
        answer = data.get("answer")
        result = await asyncio.to_thread(duplicate_exchange, str(data.get("name") or ""), str(data.get("chat_id") or "").strip(),
                                         None if user is None else str(user), None if answer is None else str(answer))
        return web.json_response(result)
    except Exception as e:
        return error_response(e)

@PromptServer.instance.routes.post(f"/{API_PREFIX}/llm_chat/set_head")
async def llm_chat_set_head(request):
    """Record {name, chat_id} as the chat's saved exchange, where opening the chat starts from."""
    data = await request.json()
    try:
        tree = await asyncio.to_thread(set_head, str(data.get("name") or ""), str(data.get("chat_id") or "").strip())
        return web.json_response({"head": tree["head"]})
    except Exception as e:
        return error_response(e)

@PromptServer.instance.routes.post(f"/{API_PREFIX}/llm_chat/send")
async def llm_chat_send(request):
    """Add the user's message (or, with regenerate, drop the last answer) and stream the reply as NDJSON events:
    {"t": "reasoning"|"content", "d": text}, {"t": "warning", "d": text}, then {"t": "done", "turns": [...]}
    or {"t": "error", "d": message}."""
    data = await request.json()
    name = data.get("name", "")
    settings = data.get("settings") or {}
    try:
        if is_tree_chat(name):
            raise ValueError(TREE_READ_ONLY)
        turns = load_turns(name)
    except Exception as e:
        return error_response(e)

    lock = CHAT_LOCKS.setdefault(name, asyncio.Lock())
    if lock.locked():
        return error_response(RuntimeError("An answer is already being generated for this chat"), 409)

    async with lock:
        if data.get("regenerate"):
            while turns and turns[-1]["role"] == "assistant":
                turns.pop()
            if not turns:
                return error_response(ValueError("Nothing to regenerate"))
        else:
            text = str(data.get("text") or "")
            images = [r for r in map(clean_image_ref, data.get("images") or []) if r]
            if not text.strip() and not images:
                return error_response(ValueError("Empty message"))
            turns.append({"role": "user", "text": text, "images": images})
        save_turns(name, turns)

        response = web.StreamResponse(headers={"Content-Type": "application/x-ndjson", "Cache-Control": "no-cache"})
        await response.prepare(request)

        async def send(event: dict):
            await response.write((json.dumps(event, ensure_ascii=False) + "\n").encode("utf-8"))

        async def on_delta(kind, text):
            await send({"t": kind, "d": text})

        partial = {"content": [], "reasoning": []}
        async def collect(kind, text):
            partial[kind].append(text)
            await on_delta(kind, text)

        split_thinking = bool(settings.get("split_thinking", True))
        try:
            warnings = []
            context = trim_turns(turns, int(settings.get("max_turns", 0)))
            messages = await asyncio.to_thread(turns_to_messages, context, int(settings.get("max_image_size", 1536)),
                                               str(settings.get("image_format", "jpeg")), warnings)
            for w in warnings:
                await send({"t": "warning", "d": w})
            messages = with_system(str(settings.get("system_prompt", "")), messages)

            content, reasoning, finish_reason, model = await stream_completion(settings, messages, collect)
            text, reasoning = split_reasoning(content, reasoning, split_thinking)
            answer = {"role": "assistant", "text": text}
            if reasoning:
                answer["reasoning"] = reasoning
            if model:
                answer["model"] = model
            turns.append(answer)
            save_turns(name, turns)
            if finish_reason == "length":
                await send({"t": "warning", "d": "The answer was cut by max_tokens"})
            await send({"t": "done", "turns": turns, "finish_reason": finish_reason})
        except (ConnectionResetError, asyncio.CancelledError) as e:
            # the panel stopped the answer (or went away): keep what arrived, marked as stopped
            text, reasoning = split_reasoning("".join(partial["content"]), "".join(partial["reasoning"]), split_thinking)
            if text or reasoning:
                answer = {"role": "assistant", "text": text, "stopped": True}
                if reasoning:
                    answer["reasoning"] = reasoning
                turns.append(answer)
                save_turns(name, turns)
            logger.info(f"LLMChat: answer stopped for chat '{name}'")
            if isinstance(e, asyncio.CancelledError):
                raise
        except Exception as e:
            logger.warning(f"LLMChat: {e}")
            try:
                await send({"t": "error", "d": str(e), "turns": turns})
            except ConnectionResetError:
                pass
        return response

# ===== NODES ==============================================================================================================================

def save_collected_image(image) -> dict:
    """One [H, W, C] image tensor to a PNG in input/ntx_llm_chats, named by its content so a rerun reuses the file."""
    array = (image[..., :3].clamp(0, 1).cpu().numpy() * 255).round().astype(np.uint8)
    name = f"collected_{hashlib.sha1(array.tobytes() + str(array.shape).encode()).hexdigest()[:20]}.png"
    folder = os.path.join(folder_paths.get_input_directory(), IMAGES_SUBFOLDER)
    path = os.path.join(folder, name)
    if not os.path.isfile(path):
        os.makedirs(folder, exist_ok=True)
        Image.fromarray(array).save(path + ".new.png", compress_level=4)
        os.replace(path + ".new.png", path)
    return {"filename": name, "subfolder": IMAGES_SUBFOLDER, "type": "input"}

class LLMChat(io.ComfyNode):
    @classmethod
    def define_schema(cls):
        return io.Schema(
            node_id=f"{ADDON_PREFIX}LLMChat",
            display_name=f"{ADDON_PREFIX} LLM Chat",
            description="An interactive chat with an OpenAI v1 compatible LLM, in a panel on the node. The conversation is kept "
                        "on the server under its chat name; queueing the workflow outputs it to the graph.",
            category=f"{ADDON_CATEGORY}/llm",
            inputs=[
                io.String.Input("chat_name", default="",
                    tooltip="Name of the conversation, stored in input/ntx_llm_chats. Nodes with the same "
                            "name share the conversation."),
                io.String.Input("base_url", default=DEFAULT_BASE_URL,
                    tooltip="API root, e.g. https://api.openai.com/v1, http://192.168.1.10:1234/v1, https://openrouter.ai/api/v1."),
                io.String.Input("api_key", default="",
                    tooltip="Name of a key in the 'tokens:' section of config.yaml, or of an environment variable. "
                            "A raw key works too, but it is saved inside the workflow and image metadata. Empty = no key."),
                io.String.Input("model", default="",
                    tooltip="Model id as the server names it. Use the 'List models' button to pick one."),
                io.String.Input("system_prompt", multiline=True, default="You are a helpful assistant."),
                io.Float.Input("temperature", default=0.7, min=-1.0, max=2.0, step=0.05,
                    tooltip="Negative = not sent (server default)."),
                io.Int.Input("max_tokens", default=0, min=0, max=1_000_000,
                    tooltip="0 = not sent (server default)."),
                io.Int.Input("max_turns", default=0, min=0, max=1000,
                    tooltip="How many of the latest questions (with their answers) are sent as context. 0 = the whole conversation."),
                io.Boolean.Input("split_thinking", default=True,
                    tooltip="Move <think>...</think> blocks out of the answer into its reasoning."),
                # control_after_generate=False: the frontend would otherwise add one to any 'seed' and randomize it on queue
                io.Int.Input("seed", default=0, min=0, max=0x7FFFFFFF, advanced=True, control_after_generate=False,
                    tooltip="0 = not sent."),
                io.Int.Input("max_image_size", default=1536, min=0, max=8192, step=64, advanced=True,
                    tooltip="Long side images are scaled down to before sending. 0 = original size."),
                io.Combo.Input("image_format", options=["png", "jpeg"], default="jpeg", advanced=True),
                io.Int.Input("timeout", default=300, min=5, max=3600, advanced=True,
                    tooltip="Seconds to wait for the server, before the first word and between words."),
                io.String.Input("extra_body", multiline=True, default="", advanced=True,
                    tooltip="JSON object merged into the request body. A null value removes the key."),
                io.Autogrow.Input("images", template=io.Autogrow.TemplatePrefix(
                    io.Image.Input("image", optional=True,
                        tooltip="Images to attach to the next message. Press 'Collect media' on the node to run this branch "
                                "and pick them up; queueing the workflow does not attach them."),
                    prefix="image", min=1, max=16,
                )),
            ],
            # an output node, so 'Collect media' can run this node alone (partial execution needs an output node)
            is_output_node=True,
            outputs=[
                io.String.Output("last_reply"),
                LLM_HISTORY_TYPE.Output("history",
                    tooltip="The whole conversation as OpenAI messages (without the system prompt and the reasoning)."),
                io.String.Output("transcript"),
            ],
        )

    @classmethod
    def fingerprint_inputs(cls, chat_name, **kwargs):
        # the conversation lives in a file: run again whenever it changed
        try:
            stat = chat_path(chat_name).stat()
            return (stat.st_mtime_ns, stat.st_size)
        except (OSError, ValueError):
            return None

    @classmethod
    def execute(cls, chat_name, base_url, api_key, model, system_prompt, temperature, max_tokens, max_turns,
                split_thinking, seed, max_image_size, image_format, timeout, extra_body,
                images: io.Autogrow.Type = None) -> io.NodeOutput:
        turns = load_turns(chat_name)
        replies = [t for t in turns if t["role"] == "assistant"]
        history = turns_to_messages(turns, max_image_size, image_format)
        # the panel picks these up only after its 'Collect media' button; a normal run leaves them alone
        media = [save_collected_image(img) for img in split_images(images or {})]
        return io.NodeOutput(replies[-1]["text"] if replies else "", history, transcript(turns), ui={"ntx_media": media})

# ===== INITIALIZATION =====================================================================================================================

def get_nodes_list() -> list[type[io.ComfyNode]]:
    return [
        LLMChat,
    ]
