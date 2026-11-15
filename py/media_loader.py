from comfy_api.latest import io

import av
import comfy.utils
import folder_paths
import numpy as np
import torch
from PIL import Image, ImageOps

import asyncio
import gc
import threading
from collections import OrderedDict
import hashlib
import json
import os
import re
import tempfile
import zipfile
from datetime import datetime
from pathlib import Path

from ..config_variables import ADDON_PREFIX, ADDON_CATEGORY, API_PREFIX, USE_MEDIA_LOADER_CACHE, MEDIA_CACHE_MAX_BYTES, SETTINGS_SOLVER
from .logging import logger
from .utils import MEDIA_REFS_TYPE, DICT_TYPE, clone_data

# ===== Media loader utilities =================================================================================================================

# subfolder of the ComfyUI input directory the loader uploads its files into (the frontend uploads
# through the core /upload/image route with this subfolder, see web/js/media_loader.js)
MEDIA_SUBFOLDER = "ntx_media"

# the slots come in rows : each row holds 3 picture slots, 1 video slot and 1 audio slot, and the
# frontend adds or removes rows with its "Add slots" / "Remove slots" buttons
SLOTS_PER_ROW = {"pictures": 3, "videos": 1, "audios": 1}
DEFAULT_ROWS = 3
MIN_ROWS = 1

# the media_state widget holds a JSON object with the number of rows and one list per kind, each
# list being as long as the kind's slot count (rows x SLOTS_PER_ROW), an empty slot being null and
# a filled one a dict :
#   {"name": "clip.mp4", "file": "ntx_media/clip.mp4", "type": "input"}
# where "file" is the path relative to the ComfyUI folder named by "type", and "name" the original
# file name shown in the slot. A picture, a video or an audio may carry the edits recorded by the
# frontend editors (web/js/media_loader.editor.js, media_loader.video_editor.js,
# media_loader.audio_editor.js), as an "edit" dict, see normalize_edit, normalize_video_edit and
# normalize_audio_edit. A filled slot switched off by its toggle carries "enabled": false (the key
# is left out when the slot is on, see is_enabled). A filled slot may also carry a "tag", a name
# unique across the node's slots, see normalize_tag
def parse_media_state(media_state: str) -> dict[str, list]:
    try:
        state = json.loads(media_state or "{}")
    except Exception:
        state = {}
    if not isinstance(state, dict):
        state = {}
    try:
        rows = max(MIN_ROWS, int(state.get("rows", DEFAULT_ROWS)))
    except (TypeError, ValueError):
        rows = DEFAULT_ROWS
    parsed = {}
    for kind, per_row in SLOTS_PER_ROW.items():
        count = rows * per_row
        slots = state.get(kind)
        if not isinstance(slots, list):
            slots = []
        slots = [slot if isinstance(slot, dict) and slot.get("file") else None for slot in slots]
        # keep the slot positions, pad or trim to the kind's count
        slots = (slots + [None] * count)[:count]
        parsed[kind] = slots
    return parsed

# whether a slot (or a bundle entry) is on : only an explicit false switches it off
def is_enabled(slot: dict) -> bool:
    return slot.get("enabled", True) is not False

# the tag of a slot : letters, digits, "_" and "-" only, unique across every slot of the node
# (whatever the kind, case-insensitively). The frontend enforces both rules ; here an invalid tag
# is dropped and a duplicate is left to the first slot holding it (pictures, then videos, then
# audios, in slot order)
TAG_PATTERN = re.compile(r"^[A-Za-z0-9_-]+$")

def normalize_tag(tag) -> str | None:
    return tag if isinstance(tag, str) and TAG_PATTERN.fullmatch(tag) else None

# the tag of every filled slot, as {(kind, index): tag}, invalid and duplicate tags left out
def slot_tags(state: dict[str, list]) -> dict[tuple[str, int], str]:
    tags, seen = {}, set()
    for kind, slots in state.items():
        for index, slot in enumerate(slots):
            tag = normalize_tag(slot.get("tag")) if slot else None
            if tag is None:
                continue
            if tag.lower() in seen:
                logger.warning(f"MediaLoader : tag [{tag}] of {kind[:-1]} slot {index + 1} is already used, ignored")
                continue
            seen.add(tag.lower())
            tags[(kind, index)] = tag
    return tags

# the annotated file name ("subdir/file.png [input]") understood by folder_paths
def annotated_name(slot: dict) -> str:
    return f"{slot['file']} [{slot.get('type', 'input')}]"

# the edits a picture may carry, and the order they are meant to be applied in :
#   1. rotate the original picture clockwise by "rotate" degrees (0, 90, 180, 270)
#   2. mirror it horizontally ("mirror_h") and / or vertically ("mirror_v")
#   3. crop it to "crop" = {x, y, width, height}, in pixels of the rotated and mirrored picture
#      (None : no crop)
#   4. scale it down so that its longer side is at most "max_size" pixels (0 : no limit)
# The record also carries the settings of the editor's crop tool, "crop_aspect" (an aspect ratio
# of EDIT_ASPECTS, "free" for none) and "crop_multiple" (a size multiple of EDIT_MULTIPLES) : they
# do not change the picture, they are the user's preferences for the slot, kept so that the
# editor reopens with them and passed along in the bundle for completeness.
# The loader only records these settings, it never touches the file : applying them is up to the
# node consuming the bundle
EDIT_ROTATIONS = (0, 90, 180, 270)
EDIT_MAX_SIZES = (0, 512, 832, 1024, 1280, 1600, 1920, 2048)
EDIT_ASPECTS = ("free", "1:1", "2:3", "3:2", "3:4", "4:3", "9:16", "16:9", "9:21", "21:9")
EDIT_MULTIPLES = (1, 2, 4, 5, 8, 10, 16, 32, 50, 100)

# the crop tool settings of a record, validated
def normalize_crop_settings(edit) -> dict:
    result = {"crop_aspect": "free", "crop_multiple": 1}
    if not isinstance(edit, dict):
        return result
    aspect = edit.get("crop_aspect")
    if aspect in EDIT_ASPECTS:
        result["crop_aspect"] = aspect
    try:
        multiple = int(edit.get("crop_multiple", 1))
    except (TypeError, ValueError):
        multiple = 1
    if multiple in EDIT_MULTIPLES:
        result["crop_multiple"] = multiple
    return result

def normalize_edit(edit) -> dict:
    result = {"rotate": 0, "mirror_h": False, "mirror_v": False, "crop": None, "max_size": 0,
              "crop_aspect": "free", "crop_multiple": 1}
    if not isinstance(edit, dict):
        return result
    result.update(normalize_crop_settings(edit))
    try:
        rotate = int(edit.get("rotate", 0))
    except (TypeError, ValueError):
        rotate = 0
    if rotate in EDIT_ROTATIONS:
        result["rotate"] = rotate
    result["mirror_h"] = bool(edit.get("mirror_h"))
    result["mirror_v"] = bool(edit.get("mirror_v"))
    crop = edit.get("crop")
    if isinstance(crop, dict):
        try:
            rect = {key: int(round(float(crop.get(key, 0)))) for key in ("x", "y", "width", "height")}
            if rect["width"] > 0 and rect["height"] > 0 and rect["x"] >= 0 and rect["y"] >= 0:
                result["crop"] = rect
        except (TypeError, ValueError):
            pass
    try:
        max_size = int(edit.get("max_size", 0))
    except (TypeError, ValueError):
        max_size = 0
    if max_size in EDIT_MAX_SIZES:
        result["max_size"] = max_size
    return result

# whether the record changes the picture (the crop tool settings do not count)
def is_edited(edit: dict) -> bool:
    return edit["rotate"] != 0 or edit["mirror_h"] or edit["mirror_v"] or edit["crop"] is not None or edit["max_size"] != 0

# the edits a video may carry, and the order they are meant to be applied in :
#   1. keep only the span from "start" to "end" seconds (None : up to the end of the video)
#   2. mirror the frames horizontally ("mirror_h") and / or vertically ("mirror_v")
#   3. crop them to "crop" = {x, y, width, height}, in pixels of the mirrored frame (None : no crop)
#   4. scale them down so that the longer side is at most "max_size" pixels (0 : no limit)
# plus the crop tool settings "crop_aspect" and "crop_multiple", as for pictures
def normalize_video_edit(edit) -> dict:
    result = {"mirror_h": False, "mirror_v": False, "crop": None, "max_size": 0, "start": 0.0, "end": None,
              "crop_aspect": "free", "crop_multiple": 1}
    if not isinstance(edit, dict):
        return result
    # the frame edits are the picture ones without the rotation
    frame = normalize_edit({key: edit.get(key) for key in ("mirror_h", "mirror_v", "crop", "max_size")})
    for key in ("mirror_h", "mirror_v", "crop", "max_size"):
        result[key] = frame[key]
    result.update(normalize_span(edit))
    result.update(normalize_crop_settings(edit))
    return result

def is_video_edited(edit: dict) -> bool:
    return (edit["mirror_h"] or edit["mirror_v"] or edit["crop"] is not None or edit["max_size"] != 0
            or edit["start"] > 0 or edit["end"] is not None)

# the time span an audio may carry : keep only "start" to "end" seconds (None : up to the end)
def normalize_span(edit) -> dict:
    result = {"start": 0.0, "end": None}
    if not isinstance(edit, dict):
        return result
    try:
        start = float(edit.get("start", 0) or 0)
    except (TypeError, ValueError):
        start = 0.0
    if start > 0:
        result["start"] = round(start, 3)
    end = edit.get("end")
    if end is not None:
        try:
            end = float(end)
        except (TypeError, ValueError):
            end = None
    if end is not None and end > result["start"]:
        result["end"] = round(end, 3)
    return result

def normalize_audio_edit(edit) -> dict:
    return normalize_span(edit)

def is_audio_edited(edit: dict) -> bool:
    return edit["start"] > 0 or edit["end"] is not None

# ===== NODES ==================================================================================================================================

class MediaLoader(io.ComfyNode):
    """Collect a set of reference media (pictures, videos, audios) in one node.

    The node is a set of slots, drawn by the frontend half in web/js/media_loader.js : rows of 3
    picture slots, 1 video slot and 1 audio slot (3 rows by default, added and removed on the node).
    A file is loaded in a slot by dropping it on the slot or by picking it in the file dialog the
    slot opens when clicked ; the file is uploaded in the input/ntx_media directory and a preview is
    displayed in the slot.

    A picture can also be edited on the node (rotate, mirror, crop, max size), and so can a video
    (time range, mirror, crop, max size) and an audio (time range) : the editors record the settings
    on the slot, the file is never touched, and the settings travel with the media in the bundle
    (see normalize_edit, normalize_video_edit and normalize_audio_edit) for the consuming node to
    apply.

    A filled slot can be given a tag (letters, digits, "_" and "-", unique on the node) : it is
    shown on the slot and passed in the bundle, on the slot's entry ("tag", None when untagged)
    and in the "tags" map {tag: {"kind", "slot"}} (see slot_tags).

    The slots live in the media_state widget, a JSON object the frontend replaces on the node by
    the slot panel that edits it (see parse_media_state for its layout). The node resolves each file
    and hands the whole set out as one media bundle.
    """

    @classmethod
    def define_schema(cls):
        return io.Schema(
            node_id=f"{ADDON_PREFIX}MediaLoader",
            display_name=f"{ADDON_PREFIX} Media Loader",
            description="Collect pictures, videos and audios, loaded by drag and drop or file dialog on the "
                        f"slots ({DEFAULT_ROWS} rows of 3 pictures, 1 video and 1 audio by default, more or less "
                        "rows on demand), into one media bundle.",
            category=f"{ADDON_CATEGORY}/images",
            inputs=[
                # the slots : the frontend swaps this string widget for its slot panel
                io.String.Input("media_state", default="{}", socketless=True),
            ],
            outputs=[
                MEDIA_REFS_TYPE.Output("media"),
            ],
        )

    @classmethod
    def execute(cls, media_state) -> io.NodeOutput:
        logger.node_name("MediaLoader")

        state = parse_media_state(media_state)
        tags = slot_tags(state)
        media = {}
        for kind, slots in state.items():
            media[kind] = []
            for index, slot in enumerate(slots):
                if slot is None:
                    continue
                path = folder_paths.get_annotated_filepath(annotated_name(slot))
                entry = {
                    "slot": index,
                    "name": slot.get("name") or os.path.basename(slot["file"]),
                    "file": slot["file"],
                    "type": slot.get("type", "input"),
                    "path": path,
                    "enabled": is_enabled(slot),
                    "tag": tags.get((kind, index)),
                }
                if kind == "pictures":
                    entry["edit"] = normalize_edit(slot.get("edit"))
                elif kind == "videos":
                    entry["edit"] = normalize_video_edit(slot.get("edit"))
                else:
                    entry["edit"] = normalize_audio_edit(slot.get("edit"))
                media[kind].append(entry)
            check = {"pictures": is_edited, "videos": is_video_edited, "audios": is_audio_edited}[kind]
            edited = sum(1 for entry in media[kind] if "edit" in entry and check(entry["edit"]))
            off = sum(1 for entry in media[kind] if not entry["enabled"])
            logger.info(f"{kind} : {len(media[kind])} / {len(slots)} slots loaded"
                        + (f", {edited} edited" if edited else "") + (f", {off} off" if off else ""))

        # the tagged slots by tag, for the consumers looking a media up by its tag
        media["tags"] = {tag: {"kind": kind, "slot": index} for (kind, index), tag in tags.items()}
        if tags:
            logger.info(f"tags : {', '.join(media['tags'])}")

        return io.NodeOutput(media)

    @classmethod
    def fingerprint_inputs(cls, media_state):
        # the widget value is part of the cache key already ; what the executor cannot see is the
        # content of the files behind the names, which may be overwritten by a new upload
        state = parse_media_state(media_state)
        digest = hashlib.sha256()
        for kind, slots in state.items():
            for slot in slots:
                if slot is None:
                    digest.update(b"-")
                    continue
                path = folder_paths.get_annotated_filepath(annotated_name(slot))
                digest.update(slot["file"].encode("utf-8"))
                try:
                    stat = os.stat(path)
                    digest.update(f"{stat.st_size}:{stat.st_mtime_ns}".encode("utf-8"))
                except OSError:
                    digest.update(b"missing")
        return digest.hexdigest()

    @classmethod
    def validate_inputs(cls, media_state):
        state = parse_media_state(media_state)
        for kind, slots in state.items():
            for index, slot in enumerate(slots):
                if slot is None:
                    continue
                if not folder_paths.exists_annotated_filepath(annotated_name(slot)):
                    return f"Missing {kind[:-1]} file in slot {index + 1} : {slot['file']}"
        return True

# ===== MEDIA SPLITTER =========================================================================================================================

# The splitter exposes the slots of a loader with the same number of rows : for R rows, its
# outputs are, in this order, 3R pictures, R videos, R video audios and R audios. As the number
# of outputs of a node is fixed, the node declares the outputs of the maximum number of rows as
# untyped outputs, and the frontend (web/js/media_splitter.js) shows the ones of the current
# rows with their names and types ; the row count travels in the "rows" widget.
MAX_SPLIT_ROWS = 10
DEFAULT_SPLIT_ROWS = 3
SPLIT_OUTPUTS_PER_ROW = 6
SPLIT_OUTPUTS = MAX_SPLIT_ROWS * SPLIT_OUTPUTS_PER_ROW

# the outputs of a splitter with `rows` rows, as (name, kind, slot) tuples
def split_layout(rows: int) -> list[tuple[str, str, int]]:
    rows = max(1, min(MAX_SPLIT_ROWS, int(rows)))
    layout = [(f"picture_{i + 1}", "pictures", i) for i in range(3 * rows)]
    layout += [(f"video_{i + 1}", "video_frames", i) for i in range(rows)]
    layout += [(f"video_audio_{i + 1}", "video_audio", i) for i in range(rows)]
    layout += [(f"audio_{i + 1}", "audios", i) for i in range(rows)]
    return layout

# apply the frame edits of a picture or video record to a batch of frames [B, H, W, C] :
# rotate (pictures only), mirror, crop, then scale down to the maximum size
def apply_frame_edits(frames: torch.Tensor, edit: dict) -> torch.Tensor:
    rotate = int(edit.get("rotate", 0) or 0)
    if rotate:
        # k=-1 on (H, W) turns clockwise
        frames = torch.rot90(frames, k=-(rotate // 90), dims=(1, 2))
    if edit.get("mirror_h"):
        frames = torch.flip(frames, dims=[2])
    if edit.get("mirror_v"):
        frames = torch.flip(frames, dims=[1])
    crop = edit.get("crop")
    if crop:
        height, width = frames.shape[1], frames.shape[2]
        x = max(0, min(int(crop["x"]), width))
        y = max(0, min(int(crop["y"]), height))
        w = max(0, min(int(crop["width"]), width - x))
        h = max(0, min(int(crop["height"]), height - y))
        if w > 0 and h > 0:
            frames = frames[:, y:y + h, x:x + w, :]
    max_size = int(edit.get("max_size", 0) or 0)
    height, width = frames.shape[1], frames.shape[2]
    if max_size and max(width, height) > max_size:
        scale = max_size / max(width, height)
        new_width = max(1, int(round(width * scale)))
        new_height = max(1, int(round(height * scale)))
        frames = comfy.utils.common_upscale(frames.movedim(-1, 1), new_width, new_height, "lanczos", "disabled").movedim(1, -1)
    return frames.contiguous()

# load a picture as an IMAGE batch [1, H, W, 3] with its edits applied (the first frame of an
# animated file)
def load_picture(path: str, edit: dict) -> torch.Tensor:
    with Image.open(path) as image:
        image = ImageOps.exif_transpose(image)
        image = image.convert("RGB")
        frames = torch.from_numpy(np.asarray(image).astype(np.float32) / 255.0)[None, ...]
    return apply_frame_edits(frames, edit)

# decode the frames of a video between start and end seconds as an IMAGE batch [T, H, W, 3],
# with its edits applied
def load_video_frames(path: str, edit: dict) -> torch.Tensor | None:
    start = float(edit.get("start", 0) or 0)
    end = edit.get("end")
    end = None if end is None else float(end)
    frames = []
    with av.open(path) as container:
        stream = next((s for s in container.streams if s.type == "video"), None)
        if stream is None:
            return None
        stream.thread_type = "AUTO"
        if start > 0:
            try:
                container.seek(int(max(0.0, start - 1.0) * av.time_base), backward=True)
            except Exception:
                pass
        index = 0
        for frame in container.decode(stream):
            # frames without a timestamp are counted at the stream's rate
            time = frame.time if frame.time is not None else index / float(stream.average_rate or 25)
            index += 1
            if end is not None and time >= end:
                break
            if time < start:
                continue
            frames.append(torch.from_numpy(frame.to_ndarray(format="rgb24")))
    if not frames:
        return None
    batch = torch.stack(frames).float() / 255.0
    return apply_frame_edits(batch, edit)

# the audio of a file (a video or an audio file) between start and end seconds, as an AUDIO
# dict ; None when the file has no audio track or the span is empty
def load_audio_span(path: str, edit: dict) -> dict | None:
    start = float(edit.get("start", 0) or 0)
    end = edit.get("end")
    end = None if end is None else float(end)
    samples, rate = decode_audio_span(path, start, end)
    if samples is None or samples.shape[1] == 0:
        return None
    return {"waveform": torch.from_numpy(samples)[None, ...], "sample_rate": rate}

# ----- media cache ----------------------------------------------------------------------------------------------------------------------------

# The decoded media are kept in memory, shared by every Media Splitter node, so that several
# splitters fed by the same loader (or the same splitter run again with an unchanged bundle) do
# not decode the files and apply the edits over and over. An item is identified by the kind of
# data, the file (relative to its ComfyUI folder, assumed immutable during a session) and the
# edits applied ; it is dropped, least recently used first, when the cache outgrows its byte
# budget. Both come from the "cache" section of config.yaml : "use_for_media_loader" switches
# the cache off altogether (USE_MEDIA_LOADER_CACHE) and "max_gb_for_media_loader" sets the
# budget (MEDIA_CACHE_MAX_BYTES, 4 GB by default).

_media_cache: "OrderedDict[tuple, tuple[object, int]]" = OrderedDict()
_media_cache_bytes = 0
_media_cache_lock = threading.Lock()

# the crop tool settings are preferences, not edits : they are left out of the key
CACHE_KEY_IGNORED = ("crop_aspect", "crop_multiple")

def media_cache_key(kind: str, entry: dict, edit: dict) -> tuple:
    applied = {key: value for key, value in edit.items() if key not in CACHE_KEY_IGNORED}
    return (kind, entry.get("type", "input"), entry["file"], json.dumps(applied, sort_keys=True))

# the memory a cached item takes : the tensors it holds
def media_value_bytes(value) -> int:
    if isinstance(value, torch.Tensor):
        return value.numel() * value.element_size()
    if isinstance(value, dict) and isinstance(value.get("waveform"), torch.Tensor):
        return value["waveform"].numel() * value["waveform"].element_size()
    return 0

# a cached item : a copy of the dict for an AUDIO, so that a consumer editing its keys leaves
# the cache alone (the tensors themselves are shared)
def media_value_share(value):
    return dict(value) if isinstance(value, dict) else value

# load through the cache : `loader` is called only on a miss ; returns the value and whether it
# came from the cache
def cached_media(kind: str, entry: dict, edit: dict, loader):
    global _media_cache_bytes
    if not USE_MEDIA_LOADER_CACHE:
        return loader(), False
    key = media_cache_key(kind, entry, edit)
    with _media_cache_lock:
        hit = _media_cache.get(key)
        if hit is not None:
            _media_cache.move_to_end(key)
            return media_value_share(hit[0]), True
    value = loader()
    size = media_value_bytes(value)
    if size <= MEDIA_CACHE_MAX_BYTES:
        with _media_cache_lock:
            if key in _media_cache:
                _media_cache_bytes -= _media_cache[key][1]
            _media_cache[key] = (value, size)
            _media_cache_bytes += size
            while _media_cache_bytes > MEDIA_CACHE_MAX_BYTES and len(_media_cache) > 1:
                _, (_, dropped) = _media_cache.popitem(last=False)
                _media_cache_bytes -= dropped
    else:
        logger.warning(f"MediaSplitter : [{entry['file']}] ({size / 1024 ** 2:.0f} MB) is too large for the media cache "
                       f"({MEDIA_CACHE_MAX_BYTES / 1024 ** 2:.0f} MB)")
    return media_value_share(value), False

# drop every cached item and give the memory back : the tensors are released as soon as nothing
# references them any more, the collector is run for the cycles they may sit in
def clear_media_cache() -> dict:
    global _media_cache_bytes
    with _media_cache_lock:
        freed = {"items": len(_media_cache), "bytes": _media_cache_bytes}
        _media_cache.clear()
        _media_cache_bytes = 0
    gc.collect()
    if torch.cuda.is_available():
        torch.cuda.empty_cache()
    logger.info(f"MediaSplitter : media cache cleared, {freed['items']} items, {freed['bytes'] / 1024 ** 2:.0f} MB freed")
    return freed

def media_cache_stats() -> dict:
    with _media_cache_lock:
        return {"items": len(_media_cache), "bytes": _media_cache_bytes, "max_bytes": MEDIA_CACHE_MAX_BYTES}

# decode the media of a bundle entry with its edits applied, through the media cache : `kind` is
# "pictures" (IMAGE), "video_frames" (IMAGE), "video_audio" (AUDIO) or "audios" (AUDIO), `name`
# the output it goes to, for the log. None for a video without frames or without audio
def decode_slot(name: str, kind: str, entry: dict):
    cached = lambda hit: " (cached)" if hit else ""
    if kind == "pictures":
        edit = normalize_edit(entry.get("edit"))
        value, hit = cached_media("picture", entry, edit, lambda: load_picture(entry["path"], edit))
        logger.info(f"{name} : [{entry['name']}] -> {value.shape[2]}x{value.shape[1]}{cached(hit)}")
    elif kind == "video_frames":
        edit = normalize_video_edit(entry.get("edit"))
        value, hit = cached_media("video_frames", entry, edit, lambda: load_video_frames(entry["path"], edit))
        logger.info(f"{name} : [{entry['name']}] -> "
                    + (f"{value.shape[0]} frames {value.shape[2]}x{value.shape[1]}" if value is not None else "no frames") + cached(hit))
    elif kind == "video_audio":
        # the audio only depends on the span
        edit = normalize_video_edit(entry.get("edit"))
        span = {"start": edit["start"], "end": edit["end"]}
        value, hit = cached_media("video_audio", entry, span, lambda: load_audio_span(entry["path"], span))
        logger.info(f"{name} : [{entry['name']}] -> "
                    + (f"{value['waveform'].shape[2] / value['sample_rate']:.2f}s at {value['sample_rate']}Hz" if value is not None else "no audio") + cached(hit))
    else:
        edit = normalize_audio_edit(entry.get("edit"))
        value, hit = cached_media("audio", entry, edit, lambda: load_audio_span(entry["path"], edit))
        logger.info(f"{name} : [{entry['name']}] -> "
                    + (f"{value['waveform'].shape[2] / value['sample_rate']:.2f}s at {value['sample_rate']}Hz" if value is not None else "no audio") + cached(hit))
    return value

def log_media_cache_stats():
    if USE_MEDIA_LOADER_CACHE:
        stats = media_cache_stats()
        logger.info(f"media cache : {stats['items']} items, {stats['bytes'] / 1024 ** 2:.0f} / {stats['max_bytes'] / 1024 ** 2:.0f} MB")

# decode every slot of a media bundle switched on into a pipe, like the Media To Pipe does : one key
# per slot named after its kind and number from 1, picture_N, video_N (the frames) with
# video_audio_N (its audio, None when it has none), audio_N, added to a copy of the pipe (a new
# one when None), returned ; the input pipe is not changed. keys, when given, limits the decoding
# to those keys (a video's frames and audio being two keys), the other slots left out. node names
# the caller in the log
def media_to_pipe(node: str, media, pipe: dict | None = None, keys: list[str] | None = None) -> dict:
    media = media if isinstance(media, dict) else {}
    pipe = {} if pipe is None else clone_data(pipe)
    wanted = None if keys is None else set(keys)
    off = 0
    for kind in PARSER_KINDS:
        entries = sorted((entry for entry in media.get(kind, []) if isinstance(entry, dict)), key=lambda entry: int(entry["slot"]))
        for entry in entries:
            number = int(entry["slot"]) + 1
            key = f"{PARSER_KINDS[kind]['key']}_{number}"
            # the keys of the slot and the media they hold : a video has its frames and its audio
            slot_keys = [(key, "video_frames"), (f"video_audio_{number}", "video_audio")] if kind == "videos" else [(key, kind)]
            slot_keys = [(name, what) for name, what in slot_keys if wanted is None or name in wanted]
            if not slot_keys:
                continue
            if not is_enabled(entry):
                off += 1
                continue
            for name, what in slot_keys:
                pipe[name] = decode_slot(name, what, entry)
    if off:
        logger.info(f"{node} : {off} slot{'s' if off > 1 else ''} switched off, left out of the pipe")
    log_media_cache_stats()
    return pipe

# a media bundle (NTX_MEDIA_REFS) rather than a pipe (DICT) : both are dicts, but only a bundle has
# the kinds of slots and the tags as keys
def is_media_bundle(media) -> bool:
    return isinstance(media, dict) and ("tags" in media or any(kind in media for kind in PARSER_KINDS))

class MediaSplitter(io.ComfyNode):
    """Split a media bundle into one output per slot.

    Every picture, video and audio of the bundle is decoded, its recorded edits are applied
    (rotation, mirrors, crop, maximum size for the frames ; the kept span for videos and
    audios) and the result is delivered on the output of its slot. The outputs of the empty
    slots, and of the slots switched off on the loader, are None.

    The input may also be a pipe (DICT) holding the decoded media under the same keys (picture_N,
    video_N, video_audio_N, audio_N), as a Media To Pipe gives it : its keys are output as they are.

    The decoded media are kept in a cache shared by every splitter (see cached_media), keyed by
    file and edits, so that several splitters fed by the same loader decode each file once ;
    the cache is disabled by USE_MEDIA_LOADER_CACHE.
    """

    @classmethod
    def define_schema(cls):
        return io.Schema(
            node_id=f"{ADDON_PREFIX}MediaSplitter",
            display_name=f"{ADDON_PREFIX} Media Splitter",
            description="Split a media bundle of the Media Loader into its slots : the pictures, the videos (frames "
                        "and audio) and the audios of as many rows of slots as the node shows, decoded with their edits "
                        "applied. The outputs of the empty slots, and of the slots switched off on the loader, are None.",
            category=f"{ADDON_CATEGORY}/images",
            inputs=[
                io.MultiType.Input("media", types=[MEDIA_REFS_TYPE, DICT_TYPE],
                                   tooltip="The media bundle of a Media Loader node, or a pipe already holding the decoded "
                                           "media (from a Media To Pipe node)."),
                # the rows of slots the outputs cover ; the frontend edits it with its Add / Remove slots buttons
                io.Int.Input("rows", default=DEFAULT_SPLIT_ROWS, min=1, max=MAX_SPLIT_ROWS, socketless=True),
            ],
            # generic outputs : the frontend names and types the ones of the current rows
            outputs=[io.AnyType.Output(f"output_{i + 1}") for i in range(SPLIT_OUTPUTS)],
        )

    @classmethod
    def execute(cls, media, rows=DEFAULT_SPLIT_ROWS) -> io.NodeOutput:
        logger.node_name("MediaSplitter")
        # the slots decoded into a pipe, keyed by the output names of the layout (picture_N,
        # video_N, video_audio_N, audio_N) ; the slots switched off have no key, as if they were empty
        # (only the slots of the layout's rows)
        # a pipe (DICT) is used as it is ; a media bundle has its kinds of slots and its tags as keys
        layout = split_layout(rows)
        if is_media_bundle(media):
            pipe = media_to_pipe("MediaSplitter", media, keys=[name for name, _, _ in layout])
        else:
            pipe = media if isinstance(media, dict) else {}

        # the outputs of the layout, None for an empty slot, then None on the unused ones
        outputs = [pipe.get(name) for name, _, _ in layout]
        outputs += [None] * (SPLIT_OUTPUTS - len(outputs))
        return io.NodeOutput(*outputs)

class MediaToPipe(io.ComfyNode):
    """Decode every slot of a media bundle into a pipe.

    The same as the Media Splitter, with one pipe key per filled slot instead of one output per
    slot : the slot numbered from 1 gives the key, picture slot 0 becoming picture_1, video slot 1
    video_2 (the frames) and video_audio_2 (its audio, None when it has none), audio slot 0
    audio_1. The edits are applied and the Media Splitter's cache is shared. The empty slots and
    the slots switched off on the loader have no key.
    """

    @classmethod
    def define_schema(cls):
        return io.Schema(
            node_id=f"{ADDON_PREFIX}MediaToPipe",
            display_name=f"{ADDON_PREFIX} Media To Pipe",
            description="Decode the media of a Media Loader (or Media Select By Tag) bundle, with their edits applied, into "
                        "a pipe : picture_N, video_N + video_audio_N and audio_N, N being the slot number. Empty slots and "
                        "slots switched off have no key.",
            category=f"{ADDON_CATEGORY}/images",
            inputs=[
                MEDIA_REFS_TYPE.Input("media", tooltip="The media bundle of a Media Loader or Media Select By Tag node."),
            ],
            outputs=[
                DICT_TYPE.Output("pipe"),
            ],
        )

    @classmethod
    def execute(cls, media) -> io.NodeOutput:
        logger.node_name("MediaToPipe")
        return io.NodeOutput(media_to_pipe("MediaToPipe", media))

# ===== MEDIA PARSER ===========================================================================================================================

# A tag reference in a prompt : "@" and a tag (TAG_PATTERN), the "@" not glued to a word before it
# (so that "me@site.com" is left alone). The tag runs as long as tag characters follow : "@bob."
# is the tag "bob", "@bob-" the tag "bob-"
TAG_REFERENCE = re.compile(r"(?<![A-Za-z0-9_])@([A-Za-z0-9_-]+)")

# per kind of slot : the label written in the prompt, the pipe key prefix, the report name
PARSER_KINDS = {
    "pictures": {"label": "Picture", "key": "picture", "slot": "image"},
    "videos":   {"label": "Video",   "key": "video",   "slot": "video"},
    "audios":   {"label": "Audio",   "key": "audio",   "slot": "audio"},
}

def log_report(lines: list[str]) -> str:
    report = "\n".join(lines) if lines else "no tag reference in the prompt"
    logger.info("report :\n" + report)
    return report

# A slot reference in a prompt : <Picture N>, <Video N> or <Audio N>, N the slot number from 1
SLOT_REFERENCE = re.compile(r"<(Picture|Video|Audio) (\d+)>")

# the slot reference of an entry : <Picture N>, N its slot number from 1
def slot_label(kind: str, entry: dict) -> str:
    return f"<{PARSER_KINDS[kind]['label']} {int(entry['slot']) + 1}>"

# replace the @tag references of a prompt (TAG_REFERENCE) by the slot references of the tagged
# slots of a media bundle : <Picture N> / <Video N> / <Audio N>, N the slot number from 1, as in
# the bundle. The tags are matched case-insensitively ; a reference to a tag no slot holds, or to
# a slot switched off, raises a ValueError naming node (the caller) and listing every unresolved
# reference
def resolve_prompt_tags(node: str, media: dict, prompt: str) -> str:
    media = media if isinstance(media, dict) else {}

    # the tagged slots, by lowercased tag (a duplicate tag left to the first slot holding it)
    tagged = {}
    for kind in PARSER_KINDS:
        for entry in media.get(kind, []):
            tag = normalize_tag(entry.get("tag")) if isinstance(entry, dict) else None
            if tag is not None:
                tagged.setdefault(tag.lower(), (kind, entry))

    # every unresolved reference is collected, so that the error lists them all
    errors = []
    for match in TAG_REFERENCE.finditer(prompt or ""):
        written = match.group(1)
        found = tagged.get(written.lower())
        if found is None:
            message = f"no slot of the Media Loader has this tag @{written}"
        elif not is_enabled(found[1]):
            message = f"@{written} {slot_label(*found)} is switched off"
        else:
            continue
        if message not in errors:
            errors.append(message)
    if errors:
        known = ", ".join(f"@{entry['tag']}" for _, entry in tagged.values()) or "none"
        raise ValueError(f"{node} : unresolved tag references\n" + "\n".join(errors) + f"\n(tags of the Media Loader : {known})")

    return TAG_REFERENCE.sub(lambda match: slot_label(*tagged[match.group(1).lower()]), prompt or "")

# keep the slots of a media bundle referenced by the slot references of a prompt (SLOT_REFERENCE),
# renumbered from 1 per kind in slot order (<Picture 2>, <Picture 4>, <Video 2> become
# <Picture 1>, <Picture 2>, <Video 1>), the prompt renumbered to match. Returns the new bundle,
# its entries copied with their new "slot" and its "tags" map rebuilt, the new prompt, and the
# report (one line per kept slot, also logged). A reference to a slot the bundle does not hold,
# or to a slot switched off, raises a ValueError naming node (the caller) and listing every
# unresolved reference
def extract_used_media(node: str, media: dict, prompt: str) -> tuple[dict, str, str]:
    media = media if isinstance(media, dict) else {}

    # the slots of the bundle, by slot reference
    slots = {}
    for kind in PARSER_KINDS:
        for entry in media.get(kind, []):
            if isinstance(entry, dict):
                slots.setdefault(slot_label(kind, entry), (kind, entry))

    # the referenced slots ; every unresolved reference is collected, so that the error lists them all
    used = {}
    errors = []
    for match in SLOT_REFERENCE.finditer(prompt or ""):
        label = match.group(0)
        key = f"<{match.group(1)} {int(match.group(2))}>"
        found = slots.get(key)
        if found is None:
            message = f"no slot of the Media Loader has this number {label}"
        elif not is_enabled(found[1]):
            message = f"{label} is switched off"
        else:
            used[key] = found
            continue
        if message not in errors:
            errors.append(message)
    if errors:
        known = ", ".join(slots) or "none"
        raise ValueError(f"{node} : unresolved slot references\n" + "\n".join(errors) + f"\n(slots of the Media Loader : {known})")

    # the used entries, copied, renumbered from 0 per kind in slot order ; one report line each :
    # its @tag (its slot reference when untagged), the outputs of a Media Splitter it lands on, the
    # slot it comes from
    final_media = {kind: [] for kind in PARSER_KINDS}
    final_media["tags"] = {}
    renamed = {}            # slot reference in the prompt -> new slot reference
    lines = []
    for kind, spec in PARSER_KINDS.items():
        entries = sorted((found[1] for found in used.values() if found[0] == kind), key=lambda entry: int(entry["slot"]))
        for index, entry in enumerate(entries):
            old_label = slot_label(kind, entry)
            number = int(entry["slot"]) + 1
            entry = clone_data(entry)
            entry["slot"] = index
            final_media[kind].append(entry)
            tagged = normalize_tag(entry.get("tag")) is not None
            if tagged:
                final_media["tags"][entry["tag"]] = {"kind": kind, "slot": index}
            renamed[old_label] = slot_label(kind, entry)

            key = f"{spec['key']}_{index + 1}"
            outputs = f"{key} + video_audio_{index + 1}" if kind == "videos" else key
            source = f"@{entry['tag']}" if tagged else old_label
            lines.append(f"{source} => {outputs} => {spec['slot']} {number} ({entry['name']})")

    # in one pass, so that a new reference is not renamed again
    final_prompt = SLOT_REFERENCE.sub(lambda match: renamed[f"<{match.group(1)} {int(match.group(2))}>"], prompt or "")
    return final_media, final_prompt, log_report(lines)

class MediaParser(io.ComfyNode):
    """Resolve the @tag references of a prompt against a media bundle.

    Each @tag (case-insensitively) becomes the slot reference of its slot on the loader
    (resolve_prompt_tags), then only the referenced slots are kept, renumbered from 1 per kind in
    slot order, the prompt renumbered to match (extract_used_media) : picture slots 2 and 4 become
    <Picture 1> and <Picture 2>, whatever their order in the prompt. A slot reference already
    written in the prompt (<Picture 3>) selects its slot too. The kept media are decoded with their
    edits applied, like the Media Splitter does (sharing its cache), and added to a copy of the
    pipe (media_to_pipe) as picture_N, video_N (the frames) with video_audio_N (the video's audio,
    None when it has none), and audio_N. A reference to a tag no slot holds, or to a slot that does
    not exist or is switched off, fails the prompt.
    """

    @classmethod
    def define_schema(cls):
        return io.Schema(
            node_id=f"{ADDON_PREFIX}MediaParser",
            display_name=f"{ADDON_PREFIX} Media Parser",
            description="Replace the @tag references of a prompt with <Picture N>, <Video N> and <Audio N> labels, numbered "
                        "from 1 in slot order, and put the tagged media of a Media Loader bundle, decoded with their edits "
                        "applied, into the pipe as picture_N, video_N + video_audio_N and audio_N.",
            category=f"{ADDON_CATEGORY}/images",
            inputs=[
                DICT_TYPE.Input("pipe", optional=True, tooltip="A pipe the media are added to (a new one when not connected)."),
                MEDIA_REFS_TYPE.Input("media", tooltip="The media bundle of a Media Loader node."),
                io.String.Input("prompt", multiline=True, dynamic_prompts=False, default="",
                                tooltip="The prompt, referencing the tagged slots of the loader as @tag (case-insensitive)."),
            ],
            outputs=[
                DICT_TYPE.Output("pipe"),
                io.String.Output("final_prompt"),
                io.String.Output("report"),
            ],
        )

    @classmethod
    def execute(cls, media, prompt, pipe=None) -> io.NodeOutput:
        logger.node_name("MediaParser")
        # @tag -> <Picture N> of the loader's slot, then only the used slots, renumbered from 1,
        # decoded into the pipe
        slot_prompt = resolve_prompt_tags("MediaParser", media, prompt)
        final_media, final_prompt, report = extract_used_media("MediaParser", media, slot_prompt)
        pipe = media_to_pipe("MediaParser", final_media, pipe)
        return io.NodeOutput(pipe, final_prompt, report)

class MediaSelectByTag(io.ComfyNode):
    """Keep the media of a bundle referenced by the @tag references of a prompt, renumbered.

    Each @tag becomes the slot reference of its slot on the loader (resolve_prompt_tags), then
    only the referenced slots are kept, renumbered from 1 per kind in slot order, the prompt
    renumbered to match (extract_used_media) : picture slots 2 and 4 become <Picture 1> and
    <Picture 2>. Nothing is decoded : the output is a media bundle holding only those entries,
    their "slot" changed, and the "tags" map rebuilt to match. Fed to a Media Splitter,
    <Picture N> then comes out on picture_N, <Video N> on video_N and video_audio_N, <Audio N>
    on audio_N. A slot reference already written in the prompt (<Picture 3>) selects its slot too.
    """

    @classmethod
    def define_schema(cls):
        return io.Schema(
            node_id=f"{ADDON_PREFIX}MediaSelectByTag",
            display_name=f"{ADDON_PREFIX} Media Select By Tag",
            description="Replace the @tag references of a prompt with <Picture N>, <Video N> and <Audio N> labels, numbered "
                        "from 1 in slot order, and keep only the referenced media of a Media Loader bundle, renumbered so "
                        "that <Picture N> is in picture slot N (and so on for videos and audios).",
            category=f"{ADDON_CATEGORY}/images",
            inputs=[
                MEDIA_REFS_TYPE.Input("media", tooltip="The media bundle of a Media Loader node."),
                io.String.Input("prompt", multiline=True, dynamic_prompts=False, default="",
                                tooltip="The prompt, referencing the tagged slots of the loader as @tag (case-insensitive)."),
            ],
            outputs=[
                MEDIA_REFS_TYPE.Output("final_media"),
                io.String.Output("final_prompt"),
                io.String.Output("report"),
            ],
        )

    @classmethod
    def execute(cls, media, prompt) -> io.NodeOutput:
        logger.node_name("MediaSelectByTag")
        media = media if isinstance(media, dict) else {}
        # @tag -> <Picture N> of the loader's slot, then only the used slots, renumbered from 1
        slot_prompt = resolve_prompt_tags("MediaSelectByTag", media, prompt)
        final_media, final_prompt, report = extract_used_media("MediaSelectByTag", media, slot_prompt)
        return io.NodeOutput(final_media, final_prompt, report)

# ===== INITIALIZATION =========================================================================================================================

def get_nodes_list() -> list[type[io.ComfyNode]]:
    return [
        MediaLoader,
        MediaSplitter,
        MediaToPipe,
        MediaParser,
        MediaSelectByTag,
    ]

# ===== AUDIO EXTRACTION =======================================================================================================================

# the "Save audio" command of the video editor : the audio of the kept span is written as a FLAC
# file in the loader's input subfolder, to be loaded in an audio slot

# a file name safe to write in the input subfolder
def safe_name(name: str) -> str:
    name = re.sub(r"[^A-Za-z0-9._-]+", "_", os.path.basename(name or "")).strip("._") or "audio"
    return name[:120]

# a name not yet used in the directory, "name (n).ext" style like the core upload route
def unique_path(directory: Path, name: str) -> Path:
    stem, ext = os.path.splitext(name)
    path = directory / name
    counter = 1
    while path.exists():
        path = directory / f"{stem} ({counter}){ext}"
        counter += 1
    return path

# decode the audio of a video between start and end seconds (end None : to the end), as a float32
# array [C, T] and its sample rate ; None when the video has no audio stream
def decode_audio_span(video_path: str, start: float, end: float | None):
    with av.open(video_path) as container:
        stream = next((s for s in container.streams if s.type == "audio"), None)
        if stream is None:
            return None, 0
        rate = int(stream.rate)
        channels = 1 if stream.layout.nb_channels == 1 else 2
        layout = "mono" if channels == 1 else "stereo"
        resampler = av.AudioResampler(format="fltp", layout=layout, rate=rate)
        # land a little before the span : seeking stops on a keyframe, the frames are then trimmed
        if start > 0:
            try:
                container.seek(int(max(0.0, start - 1.0) * av.time_base), backward=True)
            except Exception:
                pass
        chunks = []
        cursor = None
        for frame in container.decode(stream):
            if cursor is None or frame.time is not None:
                cursor = frame.time if frame.time is not None else (cursor or 0.0)
            for out in resampler.resample(frame):
                samples = out.to_ndarray()                    # [C, n] for a planar format
                n = samples.shape[1]
                t0 = out.time if out.time is not None else cursor
                t1 = t0 + n / rate
                cursor = t1
                if end is not None and t0 >= end:
                    break
                if t1 <= start:
                    continue
                i0 = max(0, int(round((start - t0) * rate)))
                i1 = n if end is None else min(n, int(round((end - t0) * rate)))
                if i1 > i0:
                    chunks.append(samples[:, i0:i1])
            if end is not None and cursor is not None and cursor >= end:
                break
        if not chunks:
            return np.zeros((channels, 0), dtype=np.float32), rate
        return np.concatenate(chunks, axis=1).astype(np.float32), rate

# write a float32 [C, T] array as a FLAC file
def write_flac(samples: np.ndarray, rate: int, file_path: Path):
    layout = "mono" if samples.shape[0] == 1 else "stereo"
    with av.open(str(file_path), mode="w", format="flac") as container:
        stream = container.add_stream("flac", rate=rate, layout=layout)
        frame = av.AudioFrame.from_ndarray(np.ascontiguousarray(samples.T).reshape(1, -1), format="flt", layout=layout)
        frame.sample_rate = rate
        frame.pts = 0
        container.mux(stream.encode(frame))
        container.mux(stream.encode(None))

def extract_audio(file: str, file_type: str, start: float, end: float | None) -> dict:
    annotated = f"{file} [{file_type}]"
    if not folder_paths.exists_annotated_filepath(annotated):
        raise FileNotFoundError(f"missing video file : {file}")
    video_path = folder_paths.get_annotated_filepath(annotated)
    samples, rate = decode_audio_span(video_path, start, end)
    if samples is None:
        raise ValueError("this video has no audio track")
    if samples.shape[1] == 0:
        raise ValueError("no audio in the kept span")
    directory = Path(folder_paths.get_input_directory()) / MEDIA_SUBFOLDER
    directory.mkdir(parents=True, exist_ok=True)
    stem = os.path.splitext(os.path.basename(file))[0]
    span = f"{start:.2f}-{end:.2f}" if end is not None else f"{start:.2f}-end"
    out_path = unique_path(directory, safe_name(f"{stem}_{span}.flac"))
    write_flac(samples, rate, out_path)
    logger.info(f"MediaLoader : audio of [{file}] {span}s saved as [{out_path.name}] ({samples.shape[1] / rate:.2f}s, {rate}Hz, {samples.shape[0]}ch)")
    return {"name": out_path.name, "file": f"{MEDIA_SUBFOLDER}/{out_path.name}", "type": "input",
            "duration": samples.shape[1] / rate, "sample_rate": rate, "channels": int(samples.shape[0])}

# ===== VIDEO SIZE ESTIMATE ====================================================================================================================

# The Media Loader warns when the frames of a video slot, once decoded by the Media Splitter or
# the Media Parser (float32 RGB, edits applied), would take more than this share of the media
# cache : such a video is too large to be kept (or crowds everything else out), and is decoded
# again on every run
VIDEO_CACHE_WARN_RATIO = 0.65

# the decoded size of the frames of a video with its edits applied, estimated from the stream's
# metadata (frame rate, duration, frame size) without decoding anything
def estimate_video_frames(file: str, file_type: str, edit) -> dict:
    annotated = f"{file} [{file_type}]"
    if not folder_paths.exists_annotated_filepath(annotated):
        raise FileNotFoundError(f"missing video file : {file}")
    edit = normalize_video_edit(edit)
    with av.open(folder_paths.get_annotated_filepath(annotated)) as container:
        stream = next((s for s in container.streams if s.type == "video"), None)
        if stream is None:
            raise ValueError("this file has no video track")
        rate = float(stream.average_rate or stream.guessed_rate or 25)
        width, height = stream.codec_context.width, stream.codec_context.height
        stream_frames = stream.frames
        if stream.duration is not None and stream.time_base:
            duration = float(stream.duration * stream.time_base)
        elif container.duration is not None:
            duration = container.duration / av.time_base
        else:
            duration = (stream_frames or 0) / rate
    # the frames of the kept span (load_video_frames keeps start <= time < end)
    end = duration if edit["end"] is None else min(edit["end"], duration)
    frames = max(0, round((end - edit["start"]) * rate))
    if edit["start"] == 0 and edit["end"] is None and stream_frames:
        frames = stream_frames
    # the frame size after the crop and the maximum size (as apply_frame_edits)
    crop = edit["crop"]
    if crop:
        x, y = min(crop["x"], width), min(crop["y"], height)
        width, height = max(1, min(crop["width"], width - x)), max(1, min(crop["height"], height - y))
    if edit["max_size"] and max(width, height) > edit["max_size"]:
        scale = edit["max_size"] / max(width, height)
        width, height = max(1, int(round(width * scale))), max(1, int(round(height * scale)))
    size = frames * width * height * 3 * 4
    return {"frames": frames, "width": width, "height": height, "bytes": size,
            "cache_enabled": bool(USE_MEDIA_LOADER_CACHE), "cache_bytes": MEDIA_CACHE_MAX_BYTES,
            "warn": bool(USE_MEDIA_LOADER_CACHE) and size > VIDEO_CACHE_WARN_RATIO * MEDIA_CACHE_MAX_BYTES,
            "warn_ratio": VIDEO_CACHE_WARN_RATIO}

from aiohttp import web
from server import PromptServer

# ===== EXPORT =================================================================================================================================

# the "Export" command of the Media Loader : the loaded files are written into a folder of the
# client machine, along with a media.json describing the slots (the same information as the
# "media" output - edits, on / off state and tags included - without the file / type / path fields).
# The server only plans the export : the frontend writes the files itself through the browser's
# folder picker, or downloads them as a .zip built here when the browser has no such picker.
EXPORT_JSON = "media.json"

def export_plan(media_state: str) -> dict:
    # the name each loaded file takes in the export, the media.json naming them, and the slots
    # whose file is missing on the server
    state = parse_media_state(media_state)
    tags = slot_tags(state)
    description = {"rows": max(len(state["videos"]), 1)}
    files, missing = [], []
    used_names = set()
    for kind, slots in state.items():
        description[kind] = []
        for index, slot in enumerate(slots):
            if slot is None:
                continue
            annotated = annotated_name(slot)
            if not folder_paths.exists_annotated_filepath(annotated):
                missing.append(f"{slot.get('name') or slot['file']} ({kind[:-1]} {index + 1})")
                continue
            source = Path(folder_paths.get_annotated_filepath(annotated))
            # the copy takes the slot's name, made unique inside the export
            name = safe_name(slot.get("name") or source.name)
            stem, ext = os.path.splitext(name)
            n = 1
            while name.lower() in used_names or name.lower() == EXPORT_JSON:
                name = f"{stem} ({n}){ext}"
                n += 1
            used_names.add(name.lower())
            files.append({"name": name, "file": slot["file"], "type": slot.get("type", "input"), "source": source})
            entry = {"slot": index, "name": name, "enabled": is_enabled(slot)}
            if (kind, index) in tags:
                entry["tag"] = tags[(kind, index)]
            if kind == "pictures":
                entry["edit"] = normalize_edit(slot.get("edit"))
            elif kind == "videos":
                entry["edit"] = normalize_video_edit(slot.get("edit"))
            else:
                entry["edit"] = normalize_audio_edit(slot.get("edit"))
            description[kind].append(entry)
    return {"description": description, "files": files, "missing": missing}

def export_zip(media_state: str):
    # the export as a .zip in a temporary file (deleted when closed), its files inside a folder
    # named after the current time so that unpacking it gives a folder the Import command takes
    plan = export_plan(media_state)
    stamp = datetime.now().strftime("%y%m%d%H%M%S")
    archive = tempfile.TemporaryFile()
    # media files are already compressed : they are stored as they are
    with zipfile.ZipFile(archive, "w", zipfile.ZIP_STORED, allowZip64=True) as zf:
        for f in plan["files"]:
            zf.write(f["source"], f"{stamp}/{f['name']}")
        zf.writestr(f"{stamp}/{EXPORT_JSON}", json.dumps(plan["description"], indent=4), compress_type=zipfile.ZIP_DEFLATED)
    size = archive.tell()
    archive.seek(0)
    logger.info(f"MediaLoader : {len(plan['files'])} files zipped for export ({size} bytes)" + (f", {len(plan['missing'])} missing" if plan["missing"] else ""))
    return archive, size, f"media_{stamp}.zip", plan

# the "Clean media cache" command of the Media Splitter's right-click menu
@PromptServer.instance.routes.post(f"/{API_PREFIX}/media_loader/clear_cache")
async def clear_media_cache_route(request):
    freed = clear_media_cache()
    return web.json_response({"cleared": True, **freed})

async def read_media_state(request):
    try:
        data = await request.json()
    except Exception:
        return None, web.json_response({"error": "expected a JSON body"}, status=400)
    media_state = data.get("media_state")
    if not isinstance(media_state, str):
        return None, web.json_response({"error": "missing media_state"}, status=400)
    return media_state, None

# the "Export" command of the Media Loader, writing into a folder picked on the client : what to
# write there (the files to fetch from /view, under which name, and the media.json)
@PromptServer.instance.routes.post(f"/{API_PREFIX}/media_loader/export_plan")
async def export_plan_route(request):
    media_state, error = await read_media_state(request)
    if error:
        return error
    try:
        plan = await asyncio.get_running_loop().run_in_executor(None, export_plan, media_state)
    except Exception as e:
        logger.warning(f"MediaLoader : export failed : {e}")
        return web.json_response({"error": f"export failed : {e}"}, status=500)
    return web.json_response({"description": plan["description"], "missing": plan["missing"],
                              "files": [{k: f[k] for k in ("name", "file", "type")} for f in plan["files"]]})

# the "Export" command of the Media Loader in a browser without a folder picker : the export as a
# .zip download ; the missing slots are listed in the X-NTX-Missing header (JSON)
@PromptServer.instance.routes.post(f"/{API_PREFIX}/media_loader/export_zip")
async def export_zip_route(request):
    media_state, error = await read_media_state(request)
    if error:
        return error
    try:
        archive, size, filename, plan = await asyncio.get_running_loop().run_in_executor(None, export_zip, media_state)
    except Exception as e:
        logger.warning(f"MediaLoader : export failed : {e}")
        return web.json_response({"error": f"export failed : {e}"}, status=500)
    try:
        response = web.StreamResponse(headers={
            "Content-Type": "application/zip",
            "Content-Length": str(size),
            "Content-Disposition": f'attachment; filename="{filename}"',
            "X-NTX-Missing": json.dumps(plan["missing"], ensure_ascii=True),
            "X-NTX-Count": str(len(plan["files"])),
        })
        await response.prepare(request)
        while chunk := archive.read(1 << 20):
            await response.write(chunk)
        await response.write_eof()
        return response
    finally:
        archive.close()

# ===== PRESETS ================================================================================================================================

# the "Save" and "Load" commands of the Media Loader : a preset is a JSON file of
# user/default/NTX-support-nodes/media_presets holding the whole media_state of the node (its rows and its slots,
# with their edits, on / off state and tags). It references the files of input/ntx_media and does
# not hold a copy of them : on another machine the "Load missing" command brings them back.
MEDIA_PRESETS_DIR = SETTINGS_SOLVER.solve_path("media_presets", force_user=True)
PRESET_NAME_MAX_LENGTH = 100
PRESET_NAME_FORBIDDEN = re.compile(r'[<>:"/\\|?*\x00-\x1f]')
PRESET_NAME_RESERVED = re.compile(r"^(con|prn|aux|nul|com[1-9]|lpt[1-9])(\..*)?$", re.IGNORECASE)

# the name of a preset, cleaned up, when it can be the name of a file of the presets directory
# on every platform ; None otherwise. It is what keeps a request inside that directory
def valid_preset_name(name) -> str | None:
    if not isinstance(name, str):
        return None
    name = name.strip()
    if not name or len(name) > PRESET_NAME_MAX_LENGTH or PRESET_NAME_FORBIDDEN.search(name):
        return None
    if name.startswith(".") or name.endswith(".") or PRESET_NAME_RESERVED.match(name):
        return None
    return name

def preset_files() -> list[Path]:
    if not MEDIA_PRESETS_DIR.is_dir():
        return []
    files = [p for p in MEDIA_PRESETS_DIR.iterdir() if p.suffix.lower() == ".json" and p.is_file() and valid_preset_name(p.stem) == p.stem]
    return sorted(files, key=lambda p: p.stem.lower())

# the file of a preset : names are case-insensitive whatever the file system, "Set" and "set" are
# the same preset on a Linux server as well
def find_preset_file(name: str) -> Path | None:
    return next((p for p in preset_files() if p.stem.lower() == name.lower()), None)

def normalized_media_state(media_state: str) -> dict:
    slots = parse_media_state(media_state)
    return {"rows": max(len(slots["videos"]), MIN_ROWS), **slots}

def write_preset(path: Path, media_state: str):
    # through a temporary file : a failed write must not leave a truncated preset behind
    MEDIA_PRESETS_DIR.mkdir(parents=True, exist_ok=True)
    temporary = path.with_name(path.name + ".tmp")
    try:
        temporary.write_text(json.dumps(normalized_media_state(media_state), indent=4, ensure_ascii=False), encoding="utf-8")
        os.replace(temporary, path)
    finally:
        temporary.unlink(missing_ok=True)

@PromptServer.instance.routes.get(f"/{API_PREFIX}/media_loader/presets")
async def media_presets_route(request):
    return web.json_response({"presets": [p.stem for p in preset_files()]})

@PromptServer.instance.routes.get(f"/{API_PREFIX}/media_loader/preset")
async def media_preset_route(request):
    name = valid_preset_name(request.query.get("name"))
    if not name:
        return web.json_response({"error": "invalid preset name"}, status=400)
    path = find_preset_file(name)
    if not path:
        return web.json_response({"error": f"preset {name} not found"}, status=404)
    try:
        text = path.read_text(encoding="utf-8")
        if not isinstance(json.loads(text), dict):
            raise ValueError("it does not hold a JSON object")
    except Exception as e:
        logger.warning(f"MediaLoader : preset {path.name} cannot be read : {e}")
        return web.json_response({"error": f"{path.name} cannot be read : {e}"}, status=400)
    return web.json_response({"name": path.stem, "media_state": normalized_media_state(text)})

# saves a preset ; a name already taken is answered with a 409 unless overwrite is set
@PromptServer.instance.routes.post(f"/{API_PREFIX}/media_loader/save_preset")
async def save_media_preset_route(request):
    media_state, error = await read_media_state(request)
    if error:
        return error
    data = await request.json()
    name = valid_preset_name(data.get("name"))
    if not name:
        return web.json_response({"error": "invalid preset name"}, status=400)
    existing = find_preset_file(name)
    if existing and not data.get("overwrite"):
        return web.json_response({"error": f"preset {existing.stem} already exists", "exists": True, "name": existing.stem}, status=409)
    path = existing or MEDIA_PRESETS_DIR / f"{name}.json"
    try:
        write_preset(path, media_state)
    except Exception as e:
        logger.warning(f"MediaLoader : preset {path.name} cannot be saved : {e}")
        return web.json_response({"error": f"could not save : {e}"}, status=500)
    logger.info(f"MediaLoader : preset {path.stem} saved in {path}")
    return web.json_response({"name": path.stem})

@PromptServer.instance.routes.post(f"/{API_PREFIX}/media_loader/extract_audio")
async def extract_audio_route(request):
    try:
        data = await request.json()
    except Exception:
        return web.json_response({"error": "expected a JSON body"}, status=400)
    file = str(data.get("file") or "")
    file_type = str(data.get("type") or "input")
    if not file or "\\" in file or ".." in file.split("/"):
        return web.json_response({"error": "invalid file"}, status=400)
    try:
        start = max(0.0, float(data.get("start") or 0))
        end = data.get("end")
        end = None if end is None else float(end)
    except (TypeError, ValueError):
        return web.json_response({"error": "invalid span"}, status=400)
    if end is not None and end <= start:
        return web.json_response({"error": "invalid span"}, status=400)
    try:
        result = await asyncio.get_running_loop().run_in_executor(None, extract_audio, file, file_type, start, end)
    except (FileNotFoundError, ValueError) as e:
        return web.json_response({"error": str(e)}, status=400)
    except Exception as e:
        logger.warning(f"MediaLoader : audio extraction failed : {e}")
        return web.json_response({"error": f"extraction failed : {e}"}, status=500)
    return web.json_response(result)

# the size check of the Media Loader on a video slot, after a load and after an edit
@PromptServer.instance.routes.post(f"/{API_PREFIX}/media_loader/estimate_video")
async def estimate_video_route(request):
    try:
        data = await request.json()
    except Exception:
        return web.json_response({"error": "expected a JSON body"}, status=400)
    file = str(data.get("file") or "")
    file_type = str(data.get("type") or "input")
    if not file or "\\" in file or ".." in file.split("/"):
        return web.json_response({"error": "invalid file"}, status=400)
    try:
        result = await asyncio.get_running_loop().run_in_executor(None, estimate_video_frames, file, file_type, data.get("edit"))
    except (FileNotFoundError, ValueError) as e:
        return web.json_response({"error": str(e)}, status=400)
    except Exception as e:
        logger.warning(f"MediaLoader : video size estimate failed : {e}")
        return web.json_response({"error": f"estimate failed : {e}"}, status=500)
    return web.json_response(result)
