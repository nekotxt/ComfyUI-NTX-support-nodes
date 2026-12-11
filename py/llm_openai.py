"""Chat with any remote LLM that speaks the OpenAI v1 API (/v1/chat/completions).

Works with OpenAI itself and with every server exposing the same API: LM Studio, llama.cpp's
llama-server, vLLM, Ollama (/v1), OpenRouter, Groq, Together, DeepInfra, ...

The API key widget is saved inside the workflow (and in the metadata of every image saved by it),
so it accepts the *name* of a key instead of the key itself. The name is looked up first in the
`tokens:` section of the node pack's config.yaml, then in the environment variables; only when
neither knows it is the text sent as the key itself.

chat_name ties the node to a chat file (input/ntx_llm_chats, shared with the LLM Chat node), kept as a tree of
exchanges (see llm_chat.py, TREE CHATS). Every run records its prompt and answer there, as a new child of the exchange
named by chat_id; an empty chat_id makes a new root, whose context is the 'history' input. The Save button sets
chat_id to the exchange just rolled, so the next run continues from it; Pick sets it to any recorded exchange.
With an empty chat_name nothing is recorded and the node only follows its 'history' input.
The images and videos of a chat always sit in the message of its root exchange: at every run they are replaced by
the ones currently connected (none connected = none sent), so adding a third image to the inputs makes it
'Reference image 3' of the whole chat. Keeping them coherent with the conversation is up to the user.
"""

import base64
import io as pyio
import json
import os
import re
import urllib.error
import urllib.parse
import urllib.request

from datetime import datetime

import numpy as np
from PIL import Image
from aiohttp import web
from comfy_api.latest import io
from server import PromptServer

from ..config_variables import ADDON_PREFIX, ADDON_CATEGORY, API_PREFIX, API_TOKENS
from .logging import logger
from .utils import DICT_TYPE, LLM_HISTORY_TYPE

# ===== HELPERS ============================================================================================================================

DEFAULT_BASE_URL = "http://127.0.0.1:1234/v1"
THINK_RE = re.compile(r"<think>(.*?)</think>", re.DOTALL | re.IGNORECASE)

def resolve_api_key(api_key: str) -> str:
    """Turn the widget value into the key to send: config.yaml token name, env var name, or the key itself."""
    name = (api_key or "").strip()
    if name == "":
        return ""
    token = (API_TOKENS or {}).get(name)
    if token:
        return str(token).strip()
    env = os.environ.get(name)
    if env:
        return env.strip()
    return name

def normalize_base_url(base_url: str) -> str:
    """Accept a bare host, a .../v1 root or a full .../chat/completions URL, and return the API root."""
    url = (base_url or "").strip().rstrip("/")
    if url == "":
        url = DEFAULT_BASE_URL
    if "://" not in url:
        url = "http://" + url
    for suffix in ("/chat/completions", "/completions", "/models"):
        if url.lower().endswith(suffix):
            url = url[: -len(suffix)].rstrip("/")
            break
    # a bare host gets the standard /v1 root; any other path (/api/v1, /openai/v1, ...) is kept as given
    if urllib.parse.urlsplit(url).path in ("", "/"):
        url += "/v1"
    return url

def http_json(method: str, url: str, api_key: str, body: dict | None, timeout: float) -> dict:
    headers = {"Accept": "application/json"}
    data = None
    if body is not None:
        headers["Content-Type"] = "application/json"
        data = json.dumps(body).encode("utf-8")
    if api_key:
        headers["Authorization"] = f"Bearer {api_key}"
    request = urllib.request.Request(url, data=data, headers=headers, method=method)
    try:
        with urllib.request.urlopen(request, timeout=timeout) as response:
            return json.loads(response.read().decode("utf-8"))
    except urllib.error.HTTPError as e:
        detail = e.read().decode("utf-8", errors="replace")[:1000]
        raise RuntimeError(f"HTTP {e.code} from {url}: {detail}") from None
    except urllib.error.URLError as e:
        raise RuntimeError(f"Cannot reach {url}: {e.reason}") from None

def list_models(base_url: str, api_key: str, timeout: float = 15) -> list[str]:
    result = http_json("GET", normalize_base_url(base_url) + "/models", resolve_api_key(api_key), None, timeout)
    models = result.get("data", result.get("models", [])) if isinstance(result, dict) else result
    names = []
    for model in models or []:
        name = (model.get("id") or model.get("name")) if isinstance(model, dict) else model
        if name:
            names.append(str(name))
    return sorted(set(names), key=str.lower)

def split_images(image_inputs: dict) -> list:
    """Flatten the connected image slots, in slot order, into a list of single [H, W, C] images."""
    images = []
    for name in sorted(image_inputs, key=lambda n: int(n.removeprefix("image") or 0)):
        batch = image_inputs[name]
        if batch is not None:
            images.extend(batch[i] for i in range(batch.shape[0]))
    return images

def split_videos(video_inputs: dict) -> list:
    """The connected video slots, in slot order: each one a [T, H, W, C] batch of frames."""
    return [video_inputs[name] for name in sorted(video_inputs, key=lambda n: int(n.removeprefix("video") or 0))
            if video_inputs[name] is not None]

def sample_video(frames, video_fps: float, parsed_fps: float, max_frames: int = 0) -> list[tuple[float, object]]:
    """(time in seconds, frame) pairs, parsed_fps frames for each second of a video played at video_fps.
    A parsed_fps at or above video_fps keeps every frame. When that makes more than max_frames (0 = no cap),
    max_frames frames are taken instead, spread evenly from the first frame to the last."""
    total = int(frames.shape[0])
    step = max(video_fps, 0.001) / max(parsed_fps, 0.001)
    if step <= 1:
        indices = list(range(total))
    else:
        indices, k = [], 0
        while (i := round(k * step)) < total:
            indices.append(i)
            k += 1
    if 0 < max_frames < len(indices):
        indices = [0] if max_frames == 1 else [round(k * (total - 1) / (max_frames - 1)) for k in range(max_frames)]
    return [(i / max(video_fps, 0.001), frames[i]) for i in indices]

def format_seconds(t: float) -> str:
    """0.0, 1.5, 0.33: one decimal at least, two at most"""
    s = f"{t:.2f}".rstrip("0")
    return s + "0" if s.endswith(".") else s

def labelled_media(images: list, videos: list, video_fps: float, parsed_fps: float, max_frames: int,
                   to_url) -> list[tuple[str, str]]:
    """(label, data URL) pairs in sending order. Images alone go unlabelled, as always; once a video is
    connected every image is labelled 'Reference image i:' and every video 'Reference video k (...):', each of
    its frames after its timestamp, so the model can tell the pictures from the clips (and the prompt can name them)."""
    if not videos:
        return [("", to_url(img)) for img in images]
    media = [(f"Reference image {i}:", to_url(img)) for i, img in enumerate(images, 1)]
    for k, frames in enumerate(videos, 1):
        samples = sample_video(frames, video_fps, parsed_fps, max_frames)
        duration = format_seconds(frames.shape[0] / max(video_fps, 0.001))
        header = f"Reference video {k} ({len(samples)} frame(s) of a {duration} s clip, in time order):"
        for j, (t, frame) in enumerate(samples):
            stamp = f"{format_seconds(t)} s"
            media.append((f"{header}\n{stamp}" if j == 0 else stamp, to_url(frame)))
    return media

def image_to_data_url(image, max_size: int, image_format: str) -> str:
    """One [H, W, C] image tensor to a base64 data URL, the long side capped to max_size (0 = original size)."""
    array = (image[..., :3].clamp(0, 1).cpu().numpy() * 255).round().astype(np.uint8)
    return pil_to_data_url(Image.fromarray(array), max_size, image_format)

def pil_to_data_url(pil: Image.Image, max_size: int, image_format: str) -> str:
    """A PIL image to a base64 data URL, the long side capped to max_size (0 = original size)."""
    pil = pil.convert("RGB")
    if max_size > 0 and max(pil.size) > max_size:
        scale = max_size / max(pil.size)
        pil = pil.resize((max(1, round(pil.width * scale)), max(1, round(pil.height * scale))), Image.LANCZOS)
    buffer = pyio.BytesIO()
    if image_format == "jpeg":
        pil.save(buffer, format="JPEG", quality=92)
        mime = "image/jpeg"
    else:
        pil.save(buffer, format="PNG")
        mime = "image/png"
    return f"data:{mime};base64,{base64.b64encode(buffer.getvalue()).decode('ascii')}"

def content_to_text(content) -> str:
    """message.content is a string for most servers, a list of typed parts for some."""
    if content is None:
        return ""
    if isinstance(content, str):
        return content
    if isinstance(content, list):
        return "".join(part.get("text", "") if isinstance(part, dict) else str(part) for part in content)
    return str(content)

def user_message(prompt: str, images: list) -> dict:
    """A user turn: plain text, or the images (in order) followed by the text. Each image is a data URL, or a
    (label, data URL) pair whose label, when not empty, is sent as a text part right before the image."""
    if not images:
        return {"role": "user", "content": prompt}
    content = []
    for image in images:
        label, url = image if isinstance(image, tuple) else ("", image)
        if label:
            content.append({"type": "text", "text": label})
        content.append({"type": "image_url", "image_url": {"url": url}})
    content.append({"type": "text", "text": prompt})
    return {"role": "user", "content": content}

def replace_media(message: dict, media: list) -> dict:
    """The user message with its images (and the label text part right before each of them) replaced by media."""
    content = message.get("content")
    parts = [{"type": "text", "text": content_to_text(content)}] if not isinstance(content, list) else content
    texts = []
    for i, part in enumerate(parts):
        if not isinstance(part, dict) or part.get("type") != "text":
            continue
        following = parts[i + 1] if i + 1 < len(parts) else None
        if isinstance(following, dict) and following.get("type") == "image_url":
            continue                                   # an image's label goes with the image
        if part.get("text"):
            texts.append(str(part["text"]))
    return user_message("\n\n".join(texts), media)

def with_system(system_prompt: str, messages: list[dict]) -> list[dict]:
    """Prepend the system prompt, unless it is empty or the conversation already opens with its own."""
    if not system_prompt.strip() or (messages and messages[0].get("role") == "system"):
        return list(messages)
    return [{"role": "system", "content": system_prompt}, *messages]

def build_body(messages: list[dict], model: str, temperature: float, max_tokens: int, seed: int, extra_body: str) -> dict:
    """The chat completions request body; optional fields only when set, extra_body merged last (null removes a key)."""
    body = {"messages": messages, "stream": False}
    if model.strip():
        body["model"] = model.strip()
    if temperature >= 0:
        body["temperature"] = temperature
    if max_tokens > 0:
        body["max_tokens"] = max_tokens
    if seed > 0:
        body["seed"] = seed
    if extra_body.strip():
        try:
            extra = json.loads(extra_body)
        except json.JSONDecodeError as e:
            raise ValueError(f"extra_body is not valid JSON: {e}") from None
        if not isinstance(extra, dict):
            raise ValueError("extra_body must be a JSON object")
        for k, v in extra.items():
            if v is None:
                body.pop(k, None)
            else:
                body[k] = v
    return body

def split_reasoning(text: str, reasoning: str, split_thinking: bool) -> tuple[str, str]:
    """Move inline <think>...</think> blocks out of the answer into the reasoning."""
    if not split_thinking:
        return text, reasoning.strip()
    thoughts = THINK_RE.findall(text)
    if thoughts:
        text = THINK_RE.sub("", text)
        reasoning = "\n\n".join([t for t in [reasoning.strip(), *[t.strip() for t in thoughts]] if t])
    elif "</think>" in text:  # opening tag consumed by the chat template
        thought, _, text = text.partition("</think>")
        reasoning = "\n\n".join([t for t in [reasoning.strip(), thought.strip()] if t])
    return text.strip(), reasoning.strip()

def fill_parameters(text: str, parameters) -> str:
    """Replace each {key} of the parameters dictionary in text with str(value). Plain text replacement, so other
    braces (JSON examples, unknown tags) are left untouched."""
    if not text or not isinstance(parameters, dict):
        return text
    for key, value in parameters.items():
        text = text.replace("{" + str(key) + "}", "" if value is None else str(value))
    return text

# ===== NODES ==============================================================================================================================

class OpenAIChat(io.ComfyNode):
    @classmethod
    def define_schema(cls):
        return io.Schema(
            node_id=f"{ADDON_PREFIX}OpenAIChat",
            display_name=f"{ADDON_PREFIX} OpenAI Compatible Chat",
            description="Send a prompt (and optional images and videos) to any server exposing the OpenAI v1 chat completions API. "
                        "Chain several nodes through 'history' for a multi-turn conversation.",
            category=f"{ADDON_CATEGORY}/llm",
            inputs=[
                DICT_TYPE.Input("parameters", optional=True,
                    tooltip="Values for {tags} in the system prompt and the prompt: each key replaces {key} with its value, "
                            "e.g. {\"charname\": \"Mario\"} turns {charname} into Mario. Unknown tags are left as they are."),
                LLM_HISTORY_TYPE.Input("history", optional=True,
                    tooltip="The conversation so far, from the 'history' output of another chat node. This turn is added after it."),
                io.String.Input("base_url", default=DEFAULT_BASE_URL,
                    tooltip="API root, e.g. https://api.openai.com/v1, http://192.168.1.10:1234/v1, https://openrouter.ai/api/v1. "
                            "A bare host gets /v1 appended; a full .../chat/completions URL is accepted too."),
                io.String.Input("api_key", default="",
                    tooltip="Name of a key in the 'tokens:' section of config.yaml, or of an environment variable. "
                            "A raw key works too, but it is saved inside the workflow and image metadata. Empty = no key."),
                io.String.Input("model", default="",
                    tooltip="Model id as the server names it. Use the 'List models' button to pick one."),
                io.String.Input("system_prompt", multiline=True, default="You are a helpful assistant."),
                io.String.Input("prompt", multiline=True, default=""),
                io.Float.Input("temperature", default=0.7, min=-1.0, max=2.0, step=0.05,
                    tooltip="Negative = not sent (server default). Some reasoning models reject it."),
                io.Int.Input("max_tokens", default=1024, min=0, max=1_000_000,
                    tooltip="0 = not sent (server default)."),
                io.Int.Input("seed", default=0, min=0, max=0x7FFFFFFF, control_after_generate=True,
                    tooltip="0 = not sent. Any other value is sent to the server and also forces a new request when it changes."),
                io.Boolean.Input("split_thinking", default=True,
                    tooltip="Move <think>...</think> blocks out of the text into the 'reasoning' output."),
                io.Int.Input("max_image_size", default=1536, min=0, max=8192, step=64, advanced=True,
                    tooltip="Long side images are scaled down to before sending. 0 = original size."),
                io.Combo.Input("image_format", options=["png", "jpeg"], default="jpeg", advanced=True),
                io.Int.Input("timeout", default=300, min=5, max=3600, advanced=True,
                    tooltip="Seconds to wait for the answer."),
                io.String.Input("extra_body", multiline=True, default="", advanced=True,
                    tooltip="JSON object merged into the request body, e.g. {\"top_p\": 0.9} or "
                            "{\"max_completion_tokens\": 2000, \"max_tokens\": null}. A null value removes the key."),
                # shown under the 'List models' button (moved there by web/js/llm_openai.js)
                io.String.Input("chat_name", default="", optional=True,
                    tooltip="The chat file every run is recorded in (see the New / Load / Save / Pick buttons). "
                            "Empty = nothing is recorded and only the 'history' input is the context."),
                io.Autogrow.Input("images", template=io.Autogrow.TemplatePrefix(
                    io.Image.Input("image", optional=True,
                        tooltip="An image or a batch of images; every image is sent on its own, at its own size. Needs a vision model."),
                    prefix="image", min=1, max=16,
                )),
                # shown at the bottom of the node (moved there by web/js/llm_openai.js), so older workflows load unchanged
                io.Float.Input("video_fps", default=24.0, min=1.0, max=240.0, step=0.01, round=0.001, optional=True,
                    tooltip="Frame rate of the videos connected to the video inputs: it turns frame numbers into seconds."),
                io.Float.Input("parsed_fps", default=1.0, min=0.1, max=60.0, step=0.1, round=0.01, optional=True,
                    tooltip="Frames sent to the model for each second of video. A value at or above video_fps sends every frame. "
                            "Capped by video_max_frames."),
                io.Autogrow.Input("videos", template=io.Autogrow.TemplatePrefix(
                    io.Image.Input("video", optional=True,
                        tooltip="The frames of a video (an IMAGE batch). parsed_fps frames per second of it are sent (at most "
                                "video_max_frames), each after its timestamp, under the label 'Reference video k'; images are then labelled 'Reference image i'."),
                    prefix="video", min=1, max=8,
                )),
                # the last widget, so the positional values of older workflows still line up
                io.String.Input("chat_id", default="", optional=True,
                    tooltip="The exchange of the chat this run continues from (e.g. 2.2: the conversation 2 -> 2.2); the run is "
                            "recorded as its next child (2.2.1, 2.2.2 ...). Empty = a new root, after the 'history' input. "
                            "Set by Save (the exchange just rolled) and Pick."),
                # after chat_id, so the positional values of older workflows still line up; chat_id is hidden, so it
                # shows right under parsed_fps
                io.Int.Input("video_max_frames", default=0, min=0, max=1024, optional=True,
                    tooltip="The most frames sent for each video. When parsed_fps would send more, this many are sent "
                            "instead, spread evenly from the first frame to the last. 0 = no cap."),
            ],
            outputs=[
                io.String.Output("text"),
                io.String.Output("reasoning"),
                io.String.Output("raw_response"),
                LLM_HISTORY_TYPE.Output("history",
                    tooltip="The incoming history plus this turn's question and answer (without the system prompt and the reasoning)."),
                io.String.Output("system_prompt", tooltip="The system prompt as sent, after the parameters were filled in."),
                io.String.Output("user_prompt", tooltip="The prompt as sent, after the parameters were filled in."),
            ],
        )

    @classmethod
    def fingerprint_inputs(cls, chat_name="", chat_id="", **kwargs):
        # the conversation is read from the chat file at run time: run again when the path to chat_id changes. Every run
        # adds an exchange to the file, so its modification time would make every queue roll again
        from .llm_chat import path_fingerprint
        return path_fingerprint(chat_name, chat_id)

    @classmethod
    def execute(cls, base_url, api_key, model, system_prompt, prompt, temperature, max_tokens, seed,
                split_thinking, max_image_size, image_format, timeout, extra_body,
                chat_name="", images: io.Autogrow.Type = None, videos: io.Autogrow.Type = None,
                video_fps=24.0, parsed_fps=1.0, history=None, parameters=None, chat_id="",
                video_max_frames=0) -> io.NodeOutput:
        # llm_chat imports this module: imported late
        from .llm_chat import (add_exchange, chat_path, check_chat_id, effective_chat_id, load_tree, merge_same_role,
                               messages_to_turns, path_turns, save_data_url_image, turns_to_messages)
        url = normalize_base_url(base_url) + "/chat/completions"
        key = resolve_api_key(api_key)

        # the context: the conversation down to chat_id in the chat file, or the history input for a new root
        chat_name = (chat_name or "").strip()
        parent = ""
        if chat_name:
            chat_path(chat_name)                           # an invalid name fails here, before the request
            tree = load_tree(chat_name)
            parent = effective_chat_id(tree, chat_id)
            check_chat_id(tree, chat_name, parent)
        elif (chat_id or "").strip():
            raise ValueError("chat_id is set but chat_name is empty")
        if parent:
            # the root exchange's context (from the history input when it was rolled), then the rest of the path, whose
            # first message is the root's own: its media are replaced by the current inputs below, so not read from disk
            root = tree["nodes"][parent.split(".")[0]]
            context = turns_to_messages(root.get("context", []), max_image_size, image_format)
            turns = path_turns(tree, parent)[len(root.get("context", [])):]
            turns[0] = {**turns[0], "images": []}
            past = turns_to_messages(turns, max_image_size, image_format)
        else:
            context, past = [], list(history or [])

        image_list = split_images(images or {})
        video_list = split_videos(videos or {})
        system_prompt = fill_parameters(system_prompt, parameters)
        prompt = fill_parameters(prompt, parameters)
        media = labelled_media(image_list, video_list, video_fps, parsed_fps, video_max_frames,
                               lambda img: image_to_data_url(img, max_image_size, image_format))
        # a chat's media always sit in the message of its root exchange, rebuilt from the current inputs at every run
        # (none connected = none sent); the new message carries only the prompt
        if parent:
            past = [*context, replace_media(past[0], media), *past[1:]]
            turn = user_message(prompt, [])
        else:
            turn = user_message(prompt, media)
        body = build_body(with_system(system_prompt, merge_same_role([*past, turn])), model, temperature, max_tokens, seed, extra_body)

        sizes = [tuple(img.shape[:2]) for img in image_list]
        frames = [f"{len(sample_video(v, video_fps, parsed_fps, video_max_frames))}/{v.shape[0]}" for v in video_list]
        logger.info(f"OpenAIChat: {url} model={body.get('model', '<server default>')} "
                    f"history={len(past)}{f' (chat {chat_name!r} at {parent!r})' if parent else ''} "
                    f"images={sizes}{f' video frames={frames}' if frames else ''} key={'yes' if key else 'no'}")
        result = http_json("POST", url, key, body, timeout)

        choices = result.get("choices") or []
        if not choices:
            raise RuntimeError(f"No choices in the response: {json.dumps(result)[:1000]}")
        message = choices[0].get("message") or {}
        text, reasoning = split_reasoning(content_to_text(message.get("content")),
                                          content_to_text(message.get("reasoning_content") or message.get("reasoning")),
                                          split_thinking)

        if choices[0].get("finish_reason") == "length":
            logger.warning("OpenAIChat: the answer was cut by max_tokens")

        # the answer goes back without its reasoning: models expect earlier turns as plain answers
        new_history = [*merge_same_role([*past, turn]), {"role": "assistant", "content": text}]

        # record the exchange as the next child of parent (or a new root): the frontend's Save then makes it chat_id
        ui = {}
        if chat_name:
            entry = {"user": {"text": prompt, "images": []}, "created": datetime.now().isoformat(timespec="seconds"),
                     "assistant": {"text": text, "reasoning": reasoning, "model": result.get("model") or body.get("model", "")}}
            if choices[0].get("finish_reason") == "length":
                entry["assistant"]["stopped"] = True
            if not parent:
                # a root keeps its media (shown by the LLM Chat panel; at run time the inputs replace them) and the
                # conversation that came from the history input before it
                for label, data_url in media:
                    ref = save_data_url_image(data_url)
                    if ref:
                        if label:
                            ref["label"] = label
                        entry["user"]["images"].append(ref)
                if history:
                    entry["context"], skipped = messages_to_turns(history)
                    if skipped:
                        logger.warning(f"OpenAIChat: {skipped} image(s) of the history input given by URL were not recorded")
            new_id = add_exchange(chat_name, parent, entry)
            logger.info(f"OpenAIChat: recorded as exchange {new_id} of chat {chat_name!r}")
            # a cached run re-sends this same id, so only a real new exchange marks the node as unsaved
            ui = {"ntx_turn": [{"chat": chat_name, "id": new_id, "parent": parent}]}
        return io.NodeOutput(text, reasoning, json.dumps(result, indent=2, ensure_ascii=False), new_history, system_prompt, prompt,
                             ui=ui)

# ===== API ROUTES =========================================================================================================================

@PromptServer.instance.routes.post(f"/{API_PREFIX}/llm_list_models")
async def llm_list_models(request):
    data = await request.json()
    try:
        import asyncio
        models = await asyncio.to_thread(list_models, data.get("base_url", ""), data.get("api_key", ""))
        return web.json_response({"models": models})
    except Exception as e:
        return web.json_response({"error": str(e)}, status=502)

# ===== INITIALIZATION =====================================================================================================================

def get_nodes_list() -> list[type[io.ComfyNode]]:
    return [
        OpenAIChat,
    ]
