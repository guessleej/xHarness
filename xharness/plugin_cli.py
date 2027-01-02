"""`xharness plugin`: install, switch and publish plugins from the command line.

The place where a plugin with code is switched on: whoever can run this already has the machine.
"""

from __future__ import annotations

import argparse
import hashlib
import json
import os
import sys

from .plugins import MAX_ARCHIVE_BYTES, PluginError, PluginStore, fetch, pack


def _parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(prog="xharness plugin", description="manage plugins (kept in $XHARNESS_HOME/plugins)")
    verbs = parser.add_subparsers(dest="verb", required=True)
    verbs.add_parser("list", help="what is installed")
    add = verbs.add_parser("install", help="install a zip file, a folder or a https:// address; it starts switched off")
    add.add_argument("target")
    add.add_argument("--sha256", default="", help="refuse a download that does not match")
    for verb, text in (("enable", "use it from the next request on"), ("disable", "keep it but stop using it"), ("remove", "delete it")):
        verbs.add_parser(verb, help=text).add_argument("id")
    publish = verbs.add_parser("pack", help="make a zip of a plugin folder and list it in DIR/index.json")
    publish.add_argument("folder")
    publish.add_argument("--into", required=True, metavar="DIR", help="folder to publish, e.g. behind your own web server")
    return parser


def publish(folder: str, into: str) -> str:
    manifest, data = pack(folder)
    os.makedirs(into, exist_ok=True)
    name, listing = f"{manifest['id']}-{manifest['version']}.zip", os.path.join(into, "index.json")
    try:
        with open(listing, encoding="utf-8") as handle:
            index = json.load(handle)
    except FileNotFoundError:
        index = {"name": os.path.basename(os.path.abspath(into)), "plugins": []}
    row = {key: manifest[key] for key in ("id", "version", "label", "description", "author")}
    row |= {"code": bool(manifest["entry"]), "url": name, "sha256": hashlib.sha256(data).hexdigest()}
    index["plugins"] = [old for old in index["plugins"] if old.get("id") != manifest["id"]] + [row]
    with open(os.path.join(into, name), "wb") as handle:
        handle.write(data)
    with open(listing, "w", encoding="utf-8") as handle:
        json.dump(index, handle, ensure_ascii=False, indent=2)
    return name


def _install(store: PluginStore, target: str, sha256: str) -> str:
    if os.path.isdir(target):
        data, source = pack(target)[1], os.path.abspath(target)
    elif target.startswith(("http://", "https://")):
        data, source = fetch(target, MAX_ARCHIVE_BYTES), target
    else:
        with open(target, "rb") as handle:
            data, source = handle.read(MAX_ARCHIVE_BYTES + 1), os.path.basename(target)
    row = store.install(data, "cli", source, trust_code=True, sha256=sha256.lower())
    holds = [f"{len(row[part])}個{name}" for part, name in (("skills", "技能"), ("agents", "同事")) if row[part]]
    holds += ["會在這台執行的程式"] if row["entry"] else []
    return f"已安裝{row['label']} {row['version']}：{'、'.join(holds)}。" + ("" if row["enabled"] else f"啟用：xharness plugin enable {row['id']}")


def main(argv: list[str]) -> int:
    args, store = _parser().parse_args(argv), PluginStore()
    try:
        if args.verb == "list":
            rows = store.list()
            for row in rows:
                print(f"{row['id']:24} {row['version']:10} {'啟用' if row['enabled'] else '停用'}  {row['label']}"
                      + ("（含程式）" if row["entry"] else "") + (f"  {row['problem']}" if row["problem"] else ""))
            if not rows:
                print("還沒有外掛。安裝：xharness plugin install 檔案.zip")
        elif args.verb == "install":
            print(_install(store, args.target, args.sha256))
        elif args.verb == "pack":
            print(f"已寫入{os.path.join(args.into, publish(args.folder, args.into))}，並更新index.json。")
        elif args.verb == "remove":
            store.remove(args.id)
        else:
            store.set_enabled(args.id, args.verb == "enable", trust_code=True)
    except (PluginError, OSError) as error:
        print(f"xharness: {error}", file=sys.stderr)
        return 1
    return 0
