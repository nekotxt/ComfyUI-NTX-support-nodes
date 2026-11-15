# TITLE : create a model download .txt file from a Huggingface URL
# VER 1.0

"""
Usage:
    python hf_download_txt.py <huggingface url> [<url> ...] [-o OUT_DIR] [-t TEMPLATE]

Takes a Huggingface file URL, e.g.
    https://huggingface.co/Comfy-Org/MiniMax-H3/resolve/main/model_patches/model.safetensors
(a /blob/ URL works too), and writes <model name>.txt from the download.txt template:

    download:
      - name: HUGGINGFACE
        url: <.../resolve/...>
        web: <.../blob/...>
    hash:
      sha256: <sha256 of the file, read from Huggingface without downloading it>

Placeholders replaced in the template: "downloadlink", "webpage", "value".
For gated/private repos set the HF_TOKEN environment variable.
Standard library only.
"""

import argparse
import json
import os
import re
import sys
import urllib.error
import urllib.request
from pathlib import Path
from urllib.parse import quote, unquote, urlparse

DEFAULT_TEMPLATE = Path(r"download.txt")

BUILTIN_TEMPLATE = """download:
  - name: HUGGINGFACE
    url: downloadlink
    web: webpage
hash:
  sha256: value
"""

HF_HOST = "https://huggingface.co"


def parse_hf_url(url: str) -> dict:
    """Split a Huggingface file URL into repo type, repo id, revision and file path."""
    parsed = urlparse(url.strip())
    if parsed.netloc not in ("huggingface.co", "www.huggingface.co", "hf.co"):
        raise ValueError(f"not a Huggingface URL: {url}")
    parts = [unquote(p) for p in parsed.path.strip("/").split("/")]

    repo_type = "models"
    if parts and parts[0] in ("datasets", "spaces"):
        repo_type = parts.pop(0)

    # <owner>/<repo>/(resolve|blob)/<revision>/<path...>
    if len(parts) < 5 or parts[2] not in ("resolve", "blob"):
        raise ValueError(f"expected .../<owner>/<repo>/resolve|blob/<revision>/<file>: {url}")
    return {
        "repo_type": repo_type,
        "repo_id": f"{parts[0]}/{parts[1]}",
        "revision": parts[3],
        "path": "/".join(parts[4:]),
    }


def build_urls(info: dict) -> tuple[str, str]:
    prefix = HF_HOST + ("" if info["repo_type"] == "models" else "/" + info["repo_type"])
    base = f"{prefix}/{info['repo_id']}"
    rev = quote(info["revision"], safe="")
    path = quote(info["path"], safe="/")
    return f"{base}/resolve/{rev}/{path}", f"{base}/blob/{rev}/{path}"


def _headers() -> dict:
    headers = {"User-Agent": "hf_download_txt/1.0"}
    token = os.environ.get("HF_TOKEN") or os.environ.get("HUGGING_FACE_HUB_TOKEN")
    if token:
        headers["Authorization"] = f"Bearer {token}"
    return headers


def sha256_from_api(info: dict) -> str | None:
    """POST /api/<type>/<repo>/paths-info/<rev>: LFS files carry lfs.oid = sha256."""
    api = f"{HF_HOST}/api/{info['repo_type']}/{info['repo_id']}/paths-info/{quote(info['revision'], safe='')}"
    body = json.dumps({"paths": [info["path"]], "expand": False}).encode()
    req = urllib.request.Request(api, data=body, method="POST",
                                 headers={**_headers(), "Content-Type": "application/json"})
    with urllib.request.urlopen(req, timeout=30) as resp:
        entries = json.load(resp)
    for entry in entries:
        if entry.get("path") == info["path"]:
            lfs = entry.get("lfs") or {}
            return lfs.get("oid") or lfs.get("sha256")
    return None


class _NoRedirect(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, *args, **kwargs):
        return None


def sha256_from_head(resolve_url: str) -> str | None:
    """HEAD on the resolve URL (no redirect follow): X-Linked-Etag holds the LFS sha256."""
    opener = urllib.request.build_opener(_NoRedirect)
    req = urllib.request.Request(resolve_url, method="HEAD", headers=_headers())
    try:
        resp = opener.open(req, timeout=30)
        headers = resp.headers
    except urllib.error.HTTPError as e:  # 302 lands here because redirects are not followed
        headers = e.headers
    etag = (headers.get("X-Linked-Etag") or "").strip('"').removeprefix("W/").strip('"')
    return etag if re.fullmatch(r"[0-9a-fA-F]{64}", etag) else None


def get_sha256(info: dict, resolve_url: str) -> str:
    sha = None
    try:
        sha = sha256_from_api(info)
    except (urllib.error.URLError, ValueError) as e:
        print(f"  paths-info API failed ({e}), trying HEAD", file=sys.stderr)
    if not sha:
        sha = sha256_from_head(resolve_url)
    if not sha:
        raise RuntimeError("no sha256 found (file not in LFS, missing, or gated without HF_TOKEN)")
    return sha.lower()


def load_template(path: Path | None) -> str:
    if path and path.is_file():
        with open(path, encoding="utf-8", newline="") as f:  # keep the template's line endings
            return f.read()
    if path:
        print(f"  template not found: {path}, using the built-in one", file=sys.stderr)
    return BUILTIN_TEMPLATE


def fill_template(template: str, url: str, web: str, sha256: str) -> str:
    out = re.sub(r"(url:\s*)downloadlink\b", lambda m: m.group(1) + url, template)
    out = re.sub(r"(web:\s*)webpage\b", lambda m: m.group(1) + web, out)
    out = re.sub(r"(sha256:\s*)value\b", lambda m: m.group(1) + sha256, out)
    return out


def process(url: str, out_dir: Path, template: str, overwrite: bool) -> Path:
    info = parse_hf_url(url)
    resolve_url, web_url = build_urls(info)
    out_file = out_dir / (Path(info["path"]).stem + ".txt")
    if out_file.exists() and not overwrite:
        raise FileExistsError(f"{out_file} exists (use --force to overwrite)")
    sha = get_sha256(info, resolve_url)
    out_dir.mkdir(parents=True, exist_ok=True)
    out_file.write_text(fill_template(template, resolve_url, web_url, sha), encoding="utf-8", newline="")
    return out_file


def main() -> int:
    ap = argparse.ArgumentParser(description="Create a model download .txt from a Huggingface file URL.")
    ap.add_argument("urls", nargs="+", help="Huggingface file URL(s) (resolve or blob)")
    ap.add_argument("-o", "--out-dir", type=Path, default=Path.cwd(), help="output folder (default: current folder)")
    ap.add_argument("-t", "--template", type=Path, default=Path.cwd() / DEFAULT_TEMPLATE, help=f"template file (default: {DEFAULT_TEMPLATE})")
    ap.add_argument("-f", "--force", action="store_true", help="overwrite existing .txt files")
    args = ap.parse_args()

    template = load_template(args.template)
    failed = 0
    for url in args.urls:
        try:
            out = process(url, args.out_dir, template, args.force)
            print(f"written: {out}")
        except Exception as e:
            failed += 1
            print(f"ERROR {url}: {e}", file=sys.stderr)
    return 1 if failed else 0


if __name__ == "__main__":
    sys.exit(main())
