#!/usr/bin/env python3
import argparse
import json
import os
import shutil
import tarfile
import time
import zipfile
import yaml

REPO_RAW_BASE = os.environ.get(
    "ZHIOPS_APPSTORE_RAW_BASE",
    "https://raw.githubusercontent.com/qq563778000-lgtm/zhi-ops-appstore/dist",
).rstrip("/")


def normalize_locale(obj):
    if not isinstance(obj, dict):
        return {}
    mapping = {}
    for k, v in obj.items():
        if v is None:
            continue
        lk = str(k).lower()
        mapping[lk] = str(v)
    return mapping


def normalize_form_fields(fields):
    if not isinstance(fields, list):
        return []
    out = []
    for item in fields:
        if not isinstance(item, dict):
            continue
        f = dict(item)
        if "label" in f and isinstance(f["label"], dict):
            f["label"] = normalize_locale(f["label"])
        if "description" in f and isinstance(f["description"], dict):
            f["description"] = normalize_locale(f["description"])
        if "child" in f and isinstance(f["child"], dict):
            c = dict(f["child"])
            if "label" in c and isinstance(c["label"], dict):
                c["label"] = normalize_locale(c["label"])
            if "description" in c and isinstance(c["description"], dict):
                c["description"] = normalize_locale(c["description"])
            f["child"] = c
        out.append(f)
    return out


def load_yaml(path):
    with open(path, "r", encoding="utf-8") as f:
        text = f.read()
    try:
        return yaml.safe_load(text) or {}
    except yaml.YAMLError:
        return yaml.safe_load(text.replace("\t", "  ")) or {}


def build_mode(root_dir, out_dir, mode, ts):
    mode_dir = os.path.join(out_dir, mode)
    apps_out_dir = os.path.join(mode_dir, "apps")
    os.makedirs(apps_out_dir, exist_ok=True)

    root_yaml = load_yaml(os.path.join(root_dir, "data.yaml"))
    extra_props = root_yaml.get("additionalProperties", {}) or {}
    tags = []
    for t in extra_props.get("tags", []) or []:
        tags.append({
            "key": t.get("key", ""),
            "name": t.get("name", ""),
            "sort": int(t.get("sort", 0) or 0),
            "locales": normalize_locale(t.get("locales", {})),
        })

    apps_src = os.path.join(root_dir, "apps")
    app_entries = []
    for app_key in sorted(os.listdir(apps_src)):
        app_path = os.path.join(apps_src, app_key)
        if not os.path.isdir(app_path):
            continue
        app_data_file = os.path.join(app_path, "data.yml")
        if not os.path.isfile(app_data_file):
            continue
        app_yaml = load_yaml(app_data_file)
        props = dict(app_yaml.get("additionalProperties", {}) or {})
        props["key"] = props.get("key") or app_key
        props["name"] = props.get("name") or app_yaml.get("name") or app_key
        props["description"] = normalize_locale(props.get("description", {}))
        if "required" in props and "Required" not in props:
            props["Required"] = props.pop("required")

        readme_text = ""
        for rname in ("README.md", "README_en.md"):
            rp = os.path.join(app_path, rname)
            if os.path.isfile(rp):
                with open(rp, "r", encoding="utf-8", errors="ignore") as rf:
                    readme_text = rf.read()
                break

        dst_app_dir = os.path.join(apps_out_dir, app_key)
        os.makedirs(dst_app_dir, exist_ok=True)

        icon_url = ""
        logo_src = os.path.join(app_path, "logo.png")
        if os.path.isfile(logo_src):
            shutil.copy2(logo_src, os.path.join(dst_app_dir, "logo.png"))
            icon_url = f"{REPO_RAW_BASE}/{mode}/apps/{app_key}/logo.png"

        versions = []
        for ver in sorted(os.listdir(app_path)):
            ver_path = os.path.join(app_path, ver)
            if not os.path.isdir(ver_path):
                continue
            ver_data_file = os.path.join(ver_path, "data.yml")
            compose_file = os.path.join(ver_path, "docker-compose.yml")
            if not (os.path.isfile(ver_data_file) and os.path.isfile(compose_file)):
                continue

            ver_yaml = load_yaml(ver_data_file)
            ver_props = dict(ver_yaml.get("additionalProperties", {}) or {})
            if "formFields" in ver_props:
                ver_props["formFields"] = normalize_form_fields(ver_props["formFields"])

            dst_ver_dir = os.path.join(dst_app_dir, ver)
            os.makedirs(dst_ver_dir, exist_ok=True)
            shutil.copy2(compose_file, os.path.join(dst_ver_dir, "docker-compose.yml"))

            tar_name = f"{app_key}-{ver}.tar.gz"
            tar_path = os.path.join(dst_ver_dir, tar_name)
            with tarfile.open(tar_path, "w:gz", compresslevel=9) as tf:
                tf.add(ver_path, arcname=f"{app_key}/{ver}")

            tar_size = os.path.getsize(tar_path)
            if tar_size > 95 * 1024 * 1024:
                print(f"WARNING: {tar_path} is {tar_size / 1024 / 1024:.2f} MB")

            versions.append({
                "name": ver,
                "lastModified": ts,
                "downloadUrl": f"{REPO_RAW_BASE}/{mode}/apps/{app_key}/{ver}/{tar_name}",
                "downloadCallBackUrl": "",
                "additionalProperties": ver_props,
            })

        if not versions:
            continue

        app_entries.append({
            "icon": icon_url,
            "name": app_yaml.get("name") or props["name"],
            "readMe": readme_text,
            "lastModified": ts,
            "additionalProperties": props,
            "versions": versions,
        })

    app_list = {
        "valid": True,
        "violations": [],
        "lastModified": ts,
        "apps": app_entries,
        "additionalProperties": {
            "tags": tags,
            "version": str(extra_props.get("version", "v1.6.0")),
        },
    }

    json_bytes = json.dumps(app_list, ensure_ascii=False, separators=(",", ":"), default=str).encode("utf-8")
    zip_path = os.path.join(mode_dir, "zhiops.json.zip")
    with zipfile.ZipFile(zip_path, "w", compression=zipfile.ZIP_DEFLATED, compresslevel=9) as zf:
        zf.writestr("zhiops.json", json_bytes)

    ver_txt_path = os.path.join(mode_dir, "zhiops.json.version.txt")
    with open(ver_txt_path, "w", encoding="utf-8", newline="\n") as vf:
        vf.write(str(ts))

    print(f"[{mode}] built {len(app_entries)} apps, zip={os.path.getsize(zip_path)} bytes, version={ts}")


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--root", default=".")
    parser.add_argument("--out", default="dist_out")
    parser.add_argument("--modes", default="dev,stable")
    parser.add_argument("--timestamp", type=int, default=int(time.time()))
    args = parser.parse_args()

    if os.path.exists(args.out):
        shutil.rmtree(args.out)
    os.makedirs(args.out, exist_ok=True)

    for mode in [m.strip() for m in args.modes.split(",") if m.strip()]:
        build_mode(args.root, args.out, mode, args.timestamp)


if __name__ == "__main__":
    main()
