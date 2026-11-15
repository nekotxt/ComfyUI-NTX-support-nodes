from comfy_api.latest import ComfyExtension, io

import comfy.sd
import comfy.utils
import folder_paths

import json
import os
import re
from pathlib import Path
from typing_extensions import override

from ruamel.yaml import YAML
from ruamel.yaml.comments import CommentedMap
from ruamel.yaml.scalarstring import LiteralScalarString

from ..config_variables import ADDON_NAME, ADDON_PREFIX, ADDON_CATEGORY, API_PREFIX, MODELS_DIR, MAX_CACHED_LORAS, DOWNLOAD_MISSING_LORAS, CLOUD_STORAGE_ID, SETTINGS_SOLVER
from .logging import logger
from .loras_metadata import get_lora_trigger_words
from .utils import clone_data, download_file_from_cloud, load_list_loras, find_model_file, notify_user, LORA_STACK_TYPE

# ===== LoRA utilities =================================================================================================================

# used by ApplyLoraStack
CACHED_LORAS = []
logger.info(f"MAX_CACHED_LORAS = {MAX_CACHED_LORAS}")
USE_LORA_CACHE = (MAX_CACHED_LORAS > 0)

def normalize_lora_name(lora_name:str):
    if Path(lora_name).suffix == "":
        lora_name += ".safetensors"

    lora_name = lora_name.replace("\\", os.path.sep).replace("/", os.path.sep)

    return lora_name

def extract_lora_strings(text):
    """
    Extract strings formatted as <lora:name:value1[:value2]>
    Args:
        text (str): Input text to search for lora-formatted strings
    Returns:
        list of tuples: Each tuple contains (lora_name, strength_model, strength_clip),
        where strength_model = strength_clip if not present in the string
    """

    # Regular expression pattern to match <lora:name:value1[:value2]> format
    # (?::([^>]+))? makes the :value2 part optional
    pattern = r'<lora:([^:]+):([^:>]+)(?::([^>]+))?>'

    # Find all matches in the text
    matches = re.findall(pattern, text)

    loras_stack = []
    for match in matches:
        lora_name, strength_model, strength_clip = match

        lora_name = normalize_lora_name(lora_name)

        if strength_clip:
            loras_stack.append((lora_name, float(strength_model), float(strength_clip)), )
        else:
            loras_stack.append((lora_name, float(strength_model), float(strength_model)), )

    return loras_stack

def remove_text_between_angle_brackets(text):
    """
    Remove all text between < and > from the input string
    Args:
        text (str): Input text containing angle-bracketed sections
    Returns:
        str: Text with all angle-bracketed sections removed
    """
    # Use regex to remove text between < and >
    cleaned_text = re.sub(r'<[^>]*>', '', text)

    # Optional: Remove multiple consecutive whitespaces created by removal (but preserve newlines)
    cleaned_text = re.sub(r'[^\S\n]', ' ', cleaned_text).strip()

    return cleaned_text

def format_lora_as_string(lora_name, strength_model, strength_clip, compact_form=False):
    strength_model = round(strength_model, 2)
    strength_clip  = round(strength_clip , 2)
    if compact_form:
        if strength_model == strength_clip:
            return f"<lora:{lora_name}:{strength_model}>"
        else:
            return f"<lora:{lora_name}:{strength_model}:{strength_clip}>"
    else:
        return f"<lora:{lora_name}:{strength_model}:{strength_clip}>"

# ===== LoRA STACK PRESETS =================================================================================================================

# Named sets of LoRAs the LoraStack node can save and load (RMB menu), stored in
# user/default/NTX-support-nodes/lora_Stack_presets.yaml. Every top-level key is a preset name;
# the entries use the same keys as the node's loras_data state, e.g.
#
#   Portrait set:
#       note: |
#           Soft skin + film grain.
#       commonStrength: true
#       loras:
#         - name: style/foo.safetensors
#           enabled: true
#           modelStrength: 0.8
#           clipStrength: 0.8
#
# note is optional. Preset names are matched case-insensitively everywhere, so
# "portrait set" and "Portrait set" are the same preset.
LORA_PRESETS_FILE = SETTINGS_SOLVER.solve_path("lora_Stack_presets.yaml", force_user=True)

def _lora_presets_yaml():
    # round-trip mode keeps the comments and the key order of a hand-edited file
    yaml = YAML(typ="rt")
    yaml.indent(mapping=4, sequence=4, offset=2)
    return yaml

def _read_lora_presets_yaml():
    """The raw parsed presets file, as (ok, mapping). ok is False when the file is
    there but could not be read or makes no sense; the mapping is None when there
    is nothing in it (no file, or an empty one)."""
    if not LORA_PRESETS_FILE.is_file():
        return (True, None)

    try:
        with open(LORA_PRESETS_FILE, "r", encoding="utf-8") as f:
            data = _lora_presets_yaml().load(f)
    except Exception as e:
        logger.warning(f"LoraStack : could not read {LORA_PRESETS_FILE.name} : {e}")
        return (False, None)

    if data is not None and not isinstance(data, dict):
        logger.warning(f"LoraStack : {LORA_PRESETS_FILE.name} must map preset names to presets")
        return (False, None)
    return (True, data)

def _write_lora_presets_yaml(data):
    """Write the mapping back to LORA_PRESETS_FILE. Returns (ok, error message)."""
    try:
        LORA_PRESETS_FILE.parent.mkdir(parents=True, exist_ok=True)
        with open(LORA_PRESETS_FILE, "w", encoding="utf-8") as f:
            _lora_presets_yaml().dump(data, f)
    except Exception as e:
        logger.warning(f"LoraStack : could not write {LORA_PRESETS_FILE.name} : {e}")
        return (False, f"could not save : {e}")
    return (True, "")

def _find_lora_preset_key(data, name):
    """The key of the preset called `name` (case-insensitive), or None."""
    if not isinstance(data, dict):
        return None
    name = name.lower()
    return next((k for k in data if str(k).strip().lower() == name), None)

def _valid_preset_name(name):
    name = str(name or "").strip()
    if not name or any(c in name for c in "\r\n"):
        return None
    return name

def _to_float(value, default=1.0):
    try:
        return round(float(value), 4)
    except (TypeError, ValueError):
        return default

def _clean_lora_entry(entry):
    """A {name, enabled, modelStrength, clipStrength} dict, or None for an unusable entry."""
    if not isinstance(entry, dict):
        return None
    name = str(entry.get("name") or "").strip()
    if not name or name == "none":
        return None
    model_str = _to_float(entry.get("modelStrength", 1.0))
    clean = {
        "name": name,
        "enabled": bool(entry.get("enabled", True)),
        "modelStrength": model_str,
        "clipStrength": _to_float(entry.get("clipStrength", model_str), model_str),
    }
    # trigger words, set by LoraStackAdvanced only (LoraStack ignores them)
    triggers = str(entry.get("triggers") or "").strip()
    if triggers:
        clean["triggers"] = triggers
    selected = entry.get("selectedTriggers")
    if isinstance(selected, list):
        selected = [s for s in (str(s).strip() for s in selected if s is not None) if s]
        if selected:
            clean["selectedTriggers"] = selected
    return clean

def load_lora_stack_presets():
    """The presets as an ordered list of
    [{"name", "note", "commonStrength", "loras": [{name, enabled, modelStrength, clipStrength}, ...]}, ...].

    Read from disk on every call so hand edits show up without a restart. A
    missing file or a broken entry is not an error, it just yields fewer presets;
    a file that cannot be parsed at all yields none."""
    (_ok, data) = _read_lora_presets_yaml()
    if not isinstance(data, dict):
        return []

    presets = []
    for name, value in data.items():
        name = str(name).strip()
        if not name:
            continue
        if not isinstance(value, dict):
            logger.warning(f"LoraStack : preset '{name}' is not a mapping, skipped")
            continue
        loras = value.get("loras")
        loras = [e for e in (_clean_lora_entry(e) for e in loras) if e] if isinstance(loras, list) else []
        note = value.get("note")
        presets.append({
            "name": name,
            "note": "" if note is None else str(note).rstrip(),
            "commonStrength": bool(value.get("commonStrength", False)),
            "loras": loras,
        })

    return presets

def save_lora_stack_preset(name, preset, overwrite=False):
    """Add (or replace) one named preset, keeping the others.

    Returns (ok, status, name); the returned name is the one actually used, which
    for an overwrite is the spelling already in the file. status is "saved",
    "exists" (name taken and overwrite not set) or an error message."""
    name = _valid_preset_name(name)
    if name is None:
        return (False, "invalid name", "")
    if not isinstance(preset, dict):
        return (False, "invalid preset", name)

    loras = preset.get("loras")
    loras = [e for e in (_clean_lora_entry(e) for e in loras) if e] if isinstance(loras, list) else []
    if not loras:
        return (False, "no loras", name)

    (ok, data) = _read_lora_presets_yaml()
    if not ok:
        # unreadable file: refuse rather than overwrite something we failed to parse
        return (False, f"could not read {LORA_PRESETS_FILE.name}", name)
    if data is None:
        data = CommentedMap()

    existing = _find_lora_preset_key(data, name)
    if existing is not None:
        if not overwrite:
            return (False, "exists", str(existing))
        name = str(existing)

    entry = CommentedMap()
    note = str(preset.get("note") or "").rstrip()
    if note:
        # multi-line notes are written as a "|" block, readable in a text editor
        entry["note"] = LiteralScalarString(note) if "\n" in note else note
    entry["commonStrength"] = bool(preset.get("commonStrength", False))
    entry["loras"] = [CommentedMap(e) for e in loras]
    # assigning to an existing key keeps its position in the file
    data[existing if existing is not None else name] = entry

    (ok, error) = _write_lora_presets_yaml(data)
    if not ok:
        return (False, error, name)

    logger.info(f"LoraStack : preset '{name}' saved ({len(loras)} loras)")
    return (True, "saved", name)

def delete_lora_stack_preset(name):
    """Remove one preset. Returns (ok, status); status is "deleted", "not found"
    or an error message."""
    name = _valid_preset_name(name)
    if name is None:
        return (False, "invalid name")

    (ok, data) = _read_lora_presets_yaml()
    if not ok:
        return (False, f"could not read {LORA_PRESETS_FILE.name}")
    key = _find_lora_preset_key(data, name)
    if key is None:
        return (False, "not found")

    del data[key]
    (ok, error) = _write_lora_presets_yaml(data)
    if not ok:
        return (False, error)

    logger.info(f"LoraStack : preset '{key}' deleted")
    return (True, "deleted")

def rename_lora_stack_preset(old_name, new_name):
    """Rename one preset, keeping its position in the file. Returns
    (ok, status, name); status is "renamed", "not found", "exists" (the new name
    belongs to another preset), "invalid name" or an error message. A change of
    case only ("portrait" -> "Portrait") is allowed."""
    old_name = _valid_preset_name(old_name)
    new_name = _valid_preset_name(new_name)
    if old_name is None or new_name is None:
        return (False, "invalid name", new_name or "")

    (ok, data) = _read_lora_presets_yaml()
    if not ok:
        return (False, f"could not read {LORA_PRESETS_FILE.name}", new_name)
    old_key = _find_lora_preset_key(data, old_name)
    if old_key is None:
        return (False, "not found", new_name)
    other = _find_lora_preset_key(data, new_name)
    if other is not None and other != old_key:
        return (False, "exists", str(other))
    if str(old_key) == new_name:
        return (True, "renamed", new_name)

    position = list(data.keys()).index(old_key)
    value = data.pop(old_key)
    data.insert(position, new_name, value)

    (ok, error) = _write_lora_presets_yaml(data)
    if not ok:
        return (False, error, new_name)

    logger.info(f"LoraStack : preset '{old_key}' renamed to '{new_name}'")
    return (True, "renamed", new_name)

# ===== NODES ==============================================================================================================================

class LoraStack(io.ComfyNode):
    @classmethod
    def define_schema(cls):
        return io.Schema(
            node_id=f"{ADDON_PREFIX}LoraStack",
            display_name=f"{ADDON_PREFIX} Lora Stack",
            description="Build a LORA_STACK from an editable list of LoRAs (enable/disable, per-lora model/clip strengths); chain stacks via the optional lora_stack input.",
            category=f"{ADDON_CATEGORY}/loras",
            inputs=[
                io.String.Input("loras_data", default="[]"),
                LORA_STACK_TYPE.Input("lora_stack", optional=True),
            ],
            outputs=[
                LORA_STACK_TYPE.Output("lora_stack"),
            ],
        )

    @classmethod
    def execute(cls, loras_data, lora_stack=None):
        return io.NodeOutput(build_lora_stack(loras_data, lora_stack))

def _active_lora_entries(loras_data):
    """The enabled, named entries of a LoraStack loras_data JSON string, as
    (entry, name, model_strength, clip_strength) tuples."""
    try:
        data = json.loads(loras_data)
        if isinstance(data, list):
            # backward-compat: old format was a bare array
            loras, common_strength = data, False
        elif isinstance(data, dict):
            loras = data.get("loras", [])
            common_strength = bool(data.get("commonStrength", False))
        else:
            loras, common_strength = [], False
    except (json.JSONDecodeError, TypeError):
        loras, common_strength = [], False

    active = []
    for entry in loras:
        if not isinstance(entry, dict):
            continue
        if not entry.get("enabled", True):
            continue
        name = entry.get("name", "")
        if not name or name == "none":
            continue
        model_str = float(entry.get("modelStrength", 1.0))
        clip_str  = model_str if common_strength else float(entry.get("clipStrength", 1.0))
        active.append((entry, name, model_str, clip_str))
    return active

def build_lora_stack(loras_data, lora_stack=None):
    """The LORA_STACK built from a LoraStack loras_data JSON string, appended to
    a copy of the incoming lora_stack (if any). Shared by LoraStack and LoraStackAdvanced."""
    stack = [] if lora_stack is None else clone_data(lora_stack)
    for (_, name, model_str, clip_str) in _active_lora_entries(loras_data):
        stack.append((name, model_str, clip_str))
    return stack

def _clean_trigger_text(text):
    return str(text or "").strip().strip(",").strip()

def collect_lora_triggers(loras_data):
    """The trigger words of the active LoRAs of a LoraStackAdvanced loras_data
    string, in stack order, joined with ", ". For each LoRA the trained words
    selected from its .ntxdata sidecar (selectedTriggers) come first, then its
    custom text (triggers). LoRAs with both strengths at 0 are left out
    (ApplyLoraStack skips them), and a repeated text is kept once."""
    triggers = []
    for (entry, _, model_str, clip_str) in _active_lora_entries(loras_data):
        if model_str == 0 and clip_str == 0:
            continue
        selected = entry.get("selectedTriggers")
        parts = list(selected) if isinstance(selected, list) else []
        parts.append(entry.get("triggers"))
        for part in parts:
            text = _clean_trigger_text(part)
            if text and text not in triggers:
                triggers.append(text)
    return ", ".join(triggers)

# ===== LoRA SIDECARS (.ntxdata, .metadata.json) ===========================================================================================

# A LoRA can have sidecar files next to it with the same name, whose trained
# words LoraStackAdvanced offers as selectable trigger words, one group per file:
#   - "ntxdata"       : chara.ntxdata       (YAML), key model.trained_words
#   - "metadata.json" : chara.metadata.json (JSON), key civitai.trainedWords
#   - "civitai.info"  : chara.civitai.info  (JSON), key trainedWords

def _clean_word_list(words):
    if isinstance(words, str):
        words = [words]
    if not isinstance(words, list):
        return []
    return [w for w in (str(w).strip() for w in words if w is not None) if w]

def _read_sidecar_text(sidecar):
    try:
        return sidecar.read_text(encoding="utf-8")
    except Exception as e:
        logger.warning(f"LoraStackAdvanced : could not read {sidecar} : {e}")
        return None

def _read_ntxdata_words(sidecar):
    """model.trained_words of a .ntxdata file, or None when it cannot be read."""
    text = _read_sidecar_text(sidecar)
    if text is None:
        return None

    # hand-edited sidecars may indent with tabs, which YAML forbids: retry with them expanded
    data = None
    for attempt in (text, text.expandtabs(4)):
        try:
            data = YAML(typ="safe").load(attempt)
            break
        except Exception as e:
            error = e
    else:
        logger.warning(f"LoraStackAdvanced : could not parse {sidecar} : {error}")
        return None

    model = data.get("model") if isinstance(data, dict) else None
    return _clean_word_list(model.get("trained_words") if isinstance(model, dict) else None)

def _read_civitai_words(sidecar):
    """civitai.trainedWords of a .metadata.json file, or None when it cannot be read."""
    text = _read_sidecar_text(sidecar)
    if text is None:
        return None
    try:
        data = json.loads(text)
    except Exception as e:
        logger.warning(f"LoraStackAdvanced : could not parse {sidecar} : {e}")
        return None

    civitai = data.get("civitai") if isinstance(data, dict) else None
    if not isinstance(civitai, dict):
        return []
    return _clean_word_list(civitai.get("trainedWords"))

def _read_civitai_info_words(sidecar):
    """trainedWords of a .civitai.info file, or None when it cannot be read."""
    text = _read_sidecar_text(sidecar)
    if text is None:
        return None
    try:
        data = json.loads(text)
    except Exception as e:
        logger.warning(f"LoraStackAdvanced : could not parse {sidecar} : {e}")
        return None

    return _clean_word_list(data.get("trainedWords") if isinstance(data, dict) else None)

# The "file" group: the training tags in the LoRA's own .safetensors header, read
# by get_lora_trigger_words() of py/loras_metadata.py. Its words are ordered from
# most to least used in the training captions, and a LoRA can carry hundreds of
# tags: only the first LORA_FILE_TRIGGER_LIMIT are shown.
LORA_FILE_TRIGGER_LIMIT = 50

def _read_file_words(lora_path):
    """The trigger words in the LoRA file's own metadata ([] when it has none)."""
    return _clean_word_list(get_lora_trigger_words(str(lora_path), limit=LORA_FILE_TRIGGER_LIMIT))

# (group name, sidecar extension, reader); the extension "" reads the LoRA file itself
LORA_SIDECARS = (
    ("ntxdata"      , ".ntxdata"      , _read_ntxdata_words),
    ("metadata.json", ".metadata.json", _read_civitai_words),
    ("civitai.info" , ".civitai.info" , _read_civitai_info_words),
    ("file"         , ""              , _read_file_words),
)

# Results of read_lora_trigger_groups, keyed by LoRA name (case and path separator
# insensitive). Not refreshed when a sidecar changes on disk: it is emptied by
# clear_lora_trigger_groups_cache(), which the "Reload Lora List from disk" route calls.
LORA_TRIGGER_GROUPS_CACHE = {}

def _lora_cache_key(lora_name):
    return lora_name.replace("\\", "/").lower()

def clear_lora_trigger_groups_cache():
    LORA_TRIGGER_GROUPS_CACHE.clear()

def read_lora_trigger_groups(lora_name):
    """The trained words of the LoRA's sidecar files (and of the LoRA file itself),
    as (found, groups) where groups is
    [{"source": "ntxdata" | "metadata.json" | "civitai.info" | "file", "words": [...]}, ...]
    in the order of LORA_SIDECARS, holding only the sources that have words. found
    is False when the LoRA is missing or none of its sources could be read.

    The result is cached per LoRA name (see LORA_TRIGGER_GROUPS_CACHE); callers
    must not modify it."""
    lora_name = str(lora_name or "").strip()
    if not lora_name or lora_name == "none":
        return (False, [])

    key = _lora_cache_key(lora_name)
    cached = LORA_TRIGGER_GROUPS_CACHE.get(key)
    if cached is None:
        cached = _read_lora_trigger_groups_uncached(lora_name)
        LORA_TRIGGER_GROUPS_CACHE[key] = cached
    return cached

def _read_lora_trigger_groups_uncached(lora_name):
    (_, lora_path) = find_model_file("loras", lora_name)
    if not lora_path:
        return (False, [])
    lora_path = Path(lora_path)

    found = False
    groups = []
    for (source, extension, reader) in LORA_SIDECARS:
        sidecar = lora_path.with_name(lora_path.stem + extension) if extension else lora_path
        if not sidecar.is_file():
            continue
        words = reader(sidecar)
        if words is None:
            continue
        found = True
        if words:
            groups.append({"source": source, "words": words})
    return (found, groups)

class LoraStackAdvanced(io.ComfyNode):
    @classmethod
    def define_schema(cls):
        return io.Schema(
            node_id=f"{ADDON_PREFIX}LoraStackAdvanced",
            display_name=f"{ADDON_PREFIX} Lora Stack Advanced",
            description="Like Lora Stack, plus optional model and clip inputs: the final lora stack is applied to whichever of them is connected.",
            category=f"{ADDON_CATEGORY}/loras",
            inputs=[
                io.String.Input("loras_data", default="[]"),
                LORA_STACK_TYPE.Input("lora_stack", optional=True),
                io.Model.Input("model", optional=True),
                io.Clip.Input("clip", optional=True),
            ],
            outputs=[
                LORA_STACK_TYPE.Output("lora_stack"),
                io.Model.Output("model"),
                io.Clip.Output("clip"),
                io.String.Output("triggers"),
            ],
        )

    @classmethod
    def execute(cls, loras_data, lora_stack=None, model=None, clip=None):
        stack = build_lora_stack(loras_data, lora_stack)
        triggers = collect_lora_triggers(loras_data)

        if model is not None or clip is not None:
            # ApplyLoraStack returns (applied_stack, model, clip); load_lora_for_models
            # leaves a None model or clip as None, so either may be missing
            applied = ApplyLoraStack.execute(stack, model, clip)
            (_, model, clip) = applied.args

        return io.NodeOutput(stack, model, clip, triggers)

class MergeLoraStacks(io.ComfyNode):
    @classmethod
    def define_schema(cls):
        return io.Schema(
            node_id=f"{ADDON_PREFIX}MergeLoraStacks",
            display_name=f"{ADDON_PREFIX} Merge Lora Stacks",
            description="Merge two lora stacks",
            category=f"{ADDON_CATEGORY}/loras",
            inputs=[
                LORA_STACK_TYPE.Input("lora_stack_1", optional=True),
                LORA_STACK_TYPE.Input("lora_stack_2", optional=True),
            ],
            outputs=[
                LORA_STACK_TYPE.Output("lora_stack"),
            ],
        )

    @classmethod
    def execute(cls, lora_stack_1=None, lora_stack_2=None):

        merged_lora_stack = []

        if lora_stack_1 is not None:
            for (name, s1, s2) in lora_stack_1:
                merged_lora_stack.append((name, s1, s2))

        if lora_stack_2 is not None:
            for (name, s1, s2) in lora_stack_2:
                merged_lora_stack.append((name, s1, s2))

        return io.NodeOutput(merged_lora_stack)

class ApplyLoraStack(io.ComfyNode):
    @classmethod
    def define_schema(cls):
        return io.Schema(
            node_id=f"{ADDON_PREFIX}ApplyLoraStack",
            display_name=f"{ADDON_PREFIX} Apply Lora Stack",
            description="Apply lora stack to model and (optionally) clip",
            category=f"{ADDON_CATEGORY}/loras",
            inputs=[
                LORA_STACK_TYPE.Input("lora_stack"),
                io.Model.Input("model"),
                io.Clip.Input("clip", optional=True),
            ],
            outputs=[
                LORA_STACK_TYPE.Output("lora_stack"),
                io.Model.Output("model"),
                io.Clip.Output("clip"),
            ],
        )

    @classmethod
    def execute(cls, lora_stack, model, clip=None):

        global CACHED_LORAS
        global MAX_CACHED_LORAS
        global USE_LORA_CACHE
        global DOWNLOAD_MISSING_LORAS
        global CLOUD_STORAGE_ID
        global MODELS_DIR

        if lora_stack is None:
            return io.NodeOutput(lora_stack, model, clip)

        if len(lora_stack) == 0:
            return io.NodeOutput(lora_stack, model, clip)

        logger.info("ApplyLoraStack :")
        applied_lora_stack = []
        for (lora_name, strength_model, strength_clip) in lora_stack:
            if strength_model == 0 and strength_clip == 0:
                logger.info(f"- SKIP [{lora_name}] - strength=0")
                continue

            duplicated = False
            for (applied_lora_name, _, _) in applied_lora_stack:
                if lora_name == applied_lora_name:
                    duplicated = True
                    break
            if duplicated:
                logger.info(f"- SKIP [{lora_name}] - already applied")
                continue

            (lora_name, lora_path) = find_model_file("loras", lora_name)
            if lora_path is None:
                # lora file not present, try to get it from cloud or raise an error
                if (CLOUD_STORAGE_ID == "") or (DOWNLOAD_MISSING_LORAS == False):  
                    # download from cloud is not required or not possible: just notify the error
                    msg = f"[{lora_name}] model file not found"
                    notify_user("warn", "ApplyLoraStack", msg)           
                    logger.warning("- ERROR " + msg)
                    continue
                else:
                    # try to download from cloud
                    logger.warning(f"- [{lora_name}] model file not found, attempting to download from {CLOUD_STORAGE_ID} ...")
                    lora_name = normalize_lora_name(lora_name)
                    save_path = MODELS_DIR / "loras" / Path(lora_name)
                    (dl_result, dl_message) = download_file_from_cloud(
                            cloud_storage_id=CLOUD_STORAGE_ID, 
                            model_subpath="loras" / Path(lora_name), 
                            save_path=save_path
                        )
                    if dl_result:
                        # success: proceed with next steps
                        logger.info(f"- {dl_message}")
                        lora_path = str(save_path)
                    else:
                        # failure: stop
                        notify_user("warn", "ApplyLoraStack", f"[{lora_name}] model file not found and unable to download from cloud")
                        logger.warning(f"- ERROR [{lora_name}] {dl_message}")
                        continue

            try:
                lora = None

                if USE_LORA_CACHE:
                    for(cached_lora_path, cached_lora) in CACHED_LORAS:
                        if cached_lora_path == lora_path:
                            lora = cached_lora
                            break

                if lora is None:
                    lora = comfy.utils.load_torch_file(lora_path, safe_load=True)
                    if USE_LORA_CACHE:
                        CACHED_LORAS.append([lora_path, lora])
                        msg = "loaded from disk (added to cache)"
                    else:
                        msg = "loaded from disk"
                else:
                    msg = "retrieved from cache"

                model, clip = comfy.sd.load_lora_for_models(model, clip, lora, strength_model, strength_clip)

                applied_lora_stack.append([lora_name, strength_model, strength_clip])

                logger.info(f"- OK [{lora_name}] - {msg}")
            except Exception as e:
                logger.info(f"- ERROR [{lora_name}] - {e}")

        logger.info("Final stack :")
        for (lora_name, strength_model, strength_clip) in applied_lora_stack:
            logger.info(f"- {lora_name} {strength_model} {strength_clip}")

        if USE_LORA_CACHE:

            logger.info("Current cache :")
            for (cached_lora_path, _) in CACHED_LORAS:
                logger.info(f"- {cached_lora_path}")

            if len(CACHED_LORAS) > MAX_CACHED_LORAS:
                logger.info(f"Pruning cache (max={MAX_CACHED_LORAS}):")
                while len(CACHED_LORAS) > MAX_CACHED_LORAS:
                    (cached_lora_path, cached_lora) = CACHED_LORAS.pop(0)
                    logger.info(f"- remove {cached_lora_path}")
                logger.info("Final cache :")
                for (cached_lora_path, _) in CACHED_LORAS:
                    logger.info(f"- {cached_lora_path}")

        return io.NodeOutput(applied_lora_stack, model, clip)

class ConvertLoraStackToString(io.ComfyNode):
    @classmethod
    def define_schema(cls):
        return io.Schema(
            node_id=f"{ADDON_PREFIX}ConvertLoraStackToString",
            display_name=f"{ADDON_PREFIX} Convert Lora Stack To String",
            description="Convert a list of LoRAs into a string",
            category=f"{ADDON_CATEGORY}/loras",
            inputs=[
                LORA_STACK_TYPE.Input("lora_stack", optional=True),
            ],
            outputs=[
                io.String.Output("stack_text"),
            ],
        )

    @classmethod
    def execute(cls, lora_stack=None):

        text = ""

        if lora_stack is not None:
            for lora_def in lora_stack:
                if len(lora_def) >= 3:
                    text += format_lora_as_string(lora_def[0], lora_def[1], lora_def[2]) + "\n"
                elif len(lora_def) >= 2:
                    text += format_lora_as_string(lora_def[0], lora_def[1], lora_def[1]) + "\n"
                elif len(lora_def) >= 1:
                    text += format_lora_as_string(lora_def[0], 1.0, 1.0) + "\n"

        return io.NodeOutput(text)

class ConvertLoraStringToStack(io.ComfyNode):
    @classmethod
    def define_schema(cls):
        return io.Schema(
            node_id=f"{ADDON_PREFIX}ConvertLoraStringToStack",
            display_name=f"{ADDON_PREFIX} Convert Lora String To Stack",
            description="Parse a text prompt and convert the LoRA references to a stack",
            category=f"{ADDON_CATEGORY}/loras",
            inputs=[
                io.String.Input("prompt", multiline=False, dynamic_prompts=False, default=""),
                LORA_STACK_TYPE.Input("initial_lora_stack", optional=True),
            ],
            outputs=[
                io.String.Output("clean_prompt"),
                LORA_STACK_TYPE.Output("final_lora_stack"),
            ],
        )

    @classmethod
    def execute(cls, prompt, initial_lora_stack=None):

        if initial_lora_stack is None:
            initial_lora_stack = []

        final_lora_stack = initial_lora_stack + extract_lora_strings(prompt)

        clean_prompt = remove_text_between_angle_brackets(prompt)

        return io.NodeOutput(clean_prompt, final_lora_stack)

# ===== INITIALIZATION =====================================================================================================================

def get_nodes_list() -> list[type[io.ComfyNode]]:
    return [
        LoraStack,
        LoraStackAdvanced,
        MergeLoraStacks,
        ApplyLoraStack,
        ConvertLoraStackToString,
        ConvertLoraStringToStack,
    ]

# ===== JAVASCRIPT API =====================================================================================================================

# Add custom API routes, using router
from aiohttp import web
from server import PromptServer

# Support routes for lora loader

@PromptServer.instance.routes.get(f"/{API_PREFIX}/get_loras_list")
async def get_loras_list(request):
    return web.json_response(load_list_loras())

@PromptServer.instance.routes.post(f"/{API_PREFIX}/reload_loras_list")
async def reload_loras_list(request):
    # drop folder_paths' cached scan so the list is rebuilt from disk
    folder_paths.filename_list_cache.pop("loras", None)
    # sidecars may have been added or edited too: re-read trigger words on next request
    clear_lora_trigger_groups_cache()
    return web.json_response(load_list_loras())

# Support route for the LoraStackAdvanced trigger words dialog

@PromptServer.instance.routes.get(f"/{API_PREFIX}/get_lora_trained_words")
async def get_lora_trained_words(request):
    (found, groups) = read_lora_trigger_groups(request.query.get("name", ""))
    return web.json_response({"found": found, "groups": groups})

# Support routes for LoraStack presets

async def _request_json(request):
    try:
        data = await request.json()
    except Exception:
        data = None
    return data if isinstance(data, dict) else {}

@PromptServer.instance.routes.get(f"/{API_PREFIX}/load_lora_stack_presets")
async def load_lora_stack_presets_route(request):
    return web.json_response(load_lora_stack_presets())

@PromptServer.instance.routes.post(f"/{API_PREFIX}/save_lora_stack_preset")
async def save_lora_stack_preset_route(request):
    data = await _request_json(request)
    (ok, status, name) = save_lora_stack_preset(
        data.get("name"), data.get("preset"), bool(data.get("overwrite", False)))
    return web.json_response({"ok": ok, "status": status, "name": name})

@PromptServer.instance.routes.post(f"/{API_PREFIX}/delete_lora_stack_preset")
async def delete_lora_stack_preset_route(request):
    data = await _request_json(request)
    (ok, status) = delete_lora_stack_preset(data.get("name"))
    return web.json_response({"ok": ok, "status": status})

@PromptServer.instance.routes.post(f"/{API_PREFIX}/rename_lora_stack_preset")
async def rename_lora_stack_preset_route(request):
    data = await _request_json(request)
    (ok, status, name) = rename_lora_stack_preset(data.get("old_name"), data.get("new_name"))
    return web.json_response({"ok": ok, "status": status, "name": name})
