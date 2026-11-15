"""Trigger words read from a LoRA's own .safetensors training metadata.

Standard library only, so it can also be imported outside ComfyUI (e.g. from the
scripts folder). It has no get_nodes_list, so the node discovery skips it.

Same approach as the Pixaroma LoRA loader (_lora_helpers.py): read only the file's
JSON header, then the kohya sd-scripts keys
    - modelspec.trigger_phrase / ss_trigger_words : the trigger phrase the author declared
    - ss_tag_frequency                            : {dataset_dir: {tag: count}} of the training captions
"""

import json
import struct

# a safetensors header is small; anything bigger is a damaged or hostile file
_MAX_HEADER_BYTES = 200 * 1024 * 1024

def read_safetensors_metadata(path):
    """The __metadata__ dict (str -> str) of a .safetensors file, or {} when the
    file is missing, not a safetensors file, or has no metadata. Reads only the
    header (8-byte little-endian length + that many JSON bytes), never the tensors."""
    try:
        with open(path, "rb") as f:
            raw = f.read(8)
            if len(raw) != 8:
                return {}
            size = struct.unpack("<Q", raw)[0]
            if size <= 0 or size > _MAX_HEADER_BYTES:
                return {}
            head = f.read(size)
            if len(head) != size:
                return {}
        header = json.loads(head)
    except Exception:
        return {}
    meta = header.get("__metadata__") if isinstance(header, dict) else None
    return meta if isinstance(meta, dict) else {}

def _parse_json_value(value):
    """Metadata values are strings; structured ones are JSON inside the string."""
    if isinstance(value, (dict, list)):
        return value
    if isinstance(value, str):
        try:
            return json.loads(value)
        except Exception:
            return None
    return None

def get_declared_triggers(meta):
    """The trigger phrase the LoRA's author declared, split on commas, or []."""
    phrase = meta.get("modelspec.trigger_phrase") or meta.get("ss_trigger_words") or ""
    if not isinstance(phrase, str):
        return []
    return [w.strip() for w in phrase.split(",") if w.strip()]

def get_tag_counts(meta):
    """{tag: count} from ss_tag_frequency, summed over every dataset folder.
    Tags differing only in case or surrounding spaces are merged under the
    first spelling seen. Insertion order is first appearance."""
    freq = _parse_json_value(meta.get("ss_tag_frequency"))
    counts = {}
    spelling = {}  # lowercase -> first spelling seen
    if not isinstance(freq, dict):
        return counts
    for dataset in freq.values():
        if not isinstance(dataset, dict):
            continue
        for tag, count in dataset.items():
            tag = str(tag).strip()
            if not tag:
                continue
            try:
                count = int(count)
            except (TypeError, ValueError):
                continue
            key = spelling.setdefault(tag.lower(), tag)
            counts[key] = counts.get(key, 0) + count
    return counts

def get_lora_trigger_words(path, limit=None, with_counts=False, declared_first=True):
    """The trigger words of a LoRA, ordered from highest to lowest caption count.

    path           : path of the .safetensors file
    limit          : keep at most this many words (None = all)
    with_counts    : return [(word, count), ...] instead of [word, ...]; a declared
                     word that never appears in the captions has count None
    declared_first : put the author's declared trigger phrase (which carries no
                     count) before the counted tags; False orders by count only

    Equal counts keep the order the tags appear in the metadata. Words are
    de-duplicated case-insensitively. Returns [] when the file has no usable
    metadata. Never raises.
    """
    meta = read_safetensors_metadata(path)
    counts = get_tag_counts(meta)
    lower_counts = {t.lower(): c for t, c in counts.items()}

    ordered = []
    seen = set()

    def add(word, count):
        key = word.lower()
        if key not in seen:
            seen.add(key)
            ordered.append((word, count))

    if declared_first:
        for word in get_declared_triggers(meta):
            add(word, lower_counts.get(word.lower()))

    # sorted() is stable, so equal counts keep their first-seen order
    for tag, count in sorted(counts.items(), key=lambda kv: -kv[1]):
        add(tag, count)

    if limit is not None:
        ordered = ordered[:max(0, int(limit))]
    return ordered if with_counts else [word for word, _ in ordered]


if __name__ == "__main__":
    import sys
    sys.stdout.reconfigure(encoding="utf-8")
    for p in sys.argv[1:]:
        print(p)
        for word, count in get_lora_trigger_words(p, with_counts=True):
            print(f"  {'-' if count is None else count:>6}  {word}")
