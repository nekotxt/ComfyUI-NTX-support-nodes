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
"""

import asyncio
import base64
import hashlib
import json
import os
import re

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
from .llm_openai import (DEFAULT_BASE_URL, LAST_HISTORY, build_body, content_to_text, normalize_base_url, pil_to_data_url,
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

def load_turns(name: str) -> list[dict]:
    path = chat_path(name)
    if not path.is_file():
        return []
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except Exception as e:
        raise ValueError(f"Cannot read chat '{name}': {e}") from None
    return clean_turns(data.get("turns", []) if isinstance(data, dict) else data)

def save_turns(name: str, turns: list[dict]):
    path = chat_path(name)
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_suffix(".json_new")
    tmp.write_text(json.dumps({"version": 1, "turns": turns}, indent=2, ensure_ascii=False), encoding="utf-8")
    os.replace(tmp, path)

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

def load_chat_history(name: str, max_image_size: int, image_format: str, drop_first_images: bool = False) -> list[dict] | None:
    """The saved chat as OpenAI messages, or None when there is no such chat (no name, not saved yet, invalid name).
    drop_first_images leaves out the images of the first user message (OpenAI Chat replaces them with its inputs)."""
    name = (name or "").strip()
    if not name:
        return None
    try:
        path = chat_path(name)
    except ValueError as e:
        logger.warning(f"OpenAIChat: {e}; using the inputs")
        return None
    if not path.is_file():
        return None
    turns = load_turns(name)
    if drop_first_images:
        first = next((t for t in turns if t["role"] == "user"), None)
        if first is not None:
            first["images"] = []
    return turns_to_messages(turns, max_image_size, image_format)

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
        return web.json_response({"turns": load_turns(request.query.get("name", ""))})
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

@PromptServer.instance.routes.post(f"/{API_PREFIX}/llm_chat/save_history")
async def llm_chat_save_history(request):
    """Save the history output of an OpenAIChat node's latest run as a chat: {workflow_id, node_id, name, overwrite}."""
    data = await request.json()
    name = data.get("name", "")
    try:
        last = LAST_HISTORY.get((str(data.get("workflow_id") or ""), str(data.get("node_id") or "")))
        if last is None:
            return error_response(RuntimeError("This node has no history yet: run the workflow first "
                                               "(the history is kept in memory until ComfyUI restarts)"), 404)
        path = chat_path(name)
        if path.exists() and not data.get("overwrite"):
            return web.json_response({"exists": True}, status=409)
        if CHAT_LOCKS.get(name) and CHAT_LOCKS[name].locked():
            return error_response(RuntimeError("An answer is still being generated for this chat"), 409)
        turns, skipped = messages_to_turns(last["history"], last.get("reasoning", ""), last.get("model", ""))
        save_turns(name, turns)
        return web.json_response({"name": name, "turns": len(turns), "skipped_images": skipped, "turn_id": last.get("turn_id", "")})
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
