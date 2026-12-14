"""Build a browsable local preview of the blog without Ruby/Jekyll.

It renders the same Liquid layouts/includes, converts Markdown and compiles the
SCSS. This is a preview, not a byte-for-byte Jekyll build, but it is enough to
check layout, navigation, tag pages and typography locally.

Usage:
    python _tools/local_preview.py
    python _tools/local_preview.py --build-only
    python _tools/local_preview.py --port 4000

Dependencies are imported from %LOCALAPPDATA%\\dsh-render (installed for this
workspace) or from normal site-packages:
    python -m pip install --user python-liquid markdown libsass
"""
from __future__ import annotations

import argparse
import html
import json
import math
import os
import re
import shutil
import sys
import threading
import time
import urllib.parse
from datetime import datetime, timezone
from functools import partial
from http.server import SimpleHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
OUT = ROOT / "_preview_site"


def add_preview_libs() -> None:
    candidates = [
        os.environ.get("DSH_PREVIEW_LIBS"),
        Path(os.environ.get("LOCALAPPDATA", "")) / "dsh-render",
        Path(__file__).resolve().parent / "pylibs",
    ]
    for candidate in candidates:
        if candidate and (Path(candidate) / "liquid").exists():
            sys.path.insert(0, str(candidate))
            break


add_preview_libs()

try:
    import markdown
    import sass
    from liquid import Environment
except ImportError as exc:  # pragma: no cover - user-facing message
    print(f"Missing preview dependency: {exc}")
    print("Run: python -m pip install --user python-liquid markdown libsass")
    raise SystemExit(1)

SITE_URL = "http://127.0.0.1:4000"
WARNINGS: list[str] = []


def read(path: Path) -> str:
    return path.read_text(encoding="utf-8-sig")


def split_front_matter(text: str) -> tuple[dict[str, str], str]:
    match = re.match(r"^---\r?\n(.*?)\r?\n---\r?\n?", text, flags=re.S)
    if not match:
        return {}, text
    data: dict[str, str] = {}
    for line in match.group(1).splitlines():
        if not line.strip() or line.lstrip().startswith("#"):
            continue
        key, separator, value = line.partition(":")
        if separator:
            data[key.strip()] = value.strip()
    return data, text[match.end():]


def unquote(value: str) -> str:
    value = value.strip()
    if len(value) >= 2 and value[0] == value[-1] and value[0] in "\"'":
        return value[1:-1]
    # YAML inline comments: "logo.svg # comment" -> "logo.svg"
    if " #" in value:
        value = value.split(" #", 1)[0].rstrip()
    return value


def parse_list(value: str) -> list[str]:
    value = value.strip()
    if value.startswith("[") and value.endswith("]"):
        return [unquote(item) for item in value[1:-1].split(",") if item.strip()]
    return [unquote(value)] if value else []


def parse_date(value: str, fallback: str = "") -> datetime:
    value = value or fallback
    for fmt in ("%Y-%m-%d %H:%M:%S %z", "%Y-%m-%d %H:%M:%S", "%Y-%m-%d"):
        try:
            parsed = datetime.strptime(value.strip(), fmt)
        except ValueError:
            continue
        if parsed.tzinfo is not None:
            parsed = parsed.astimezone(timezone.utc).replace(tzinfo=None)
        return parsed
    return datetime(1970, 1, 1)


def parse_settings() -> dict:
    settings: dict = {"author": {}}
    section = ""
    for line in read(ROOT / "_data" / "settings.yml").splitlines():
        if not line.strip() or line.lstrip().startswith("#"):
            continue
        if not line.startswith((" ", "\t")):
            key, separator, value = line.partition(":")
            if not separator:
                continue
            section = key.strip()
            value = unquote(value)
            if value:
                settings[section] = value
            elif section not in settings:
                settings[section] = {}
        else:
            key, separator, value = line.strip().partition(":")
            if separator and section:
                settings.setdefault(section, {})[key.strip()] = unquote(value)
    return settings


def parse_tags_data() -> list[dict[str, str]]:
    sections: list[dict[str, str]] = []
    current: dict[str, str] | None = None
    for line in read(ROOT / "_data" / "tags.yml").splitlines():
        if not line.strip() or line.lstrip().startswith("#"):
            continue
        match = re.match(r"^\s*-\s+(\w+):\s*(.*)$", line)
        if match:
            current = {match.group(1): unquote(match.group(2))}
            sections.append(current)
            continue
        match = re.match(r"^\s+(\w+):\s*(.*)$", line)
        if match and current is not None:
            current[match.group(1)] = unquote(match.group(2))
    return sections


def post_url(path: Path, front: dict[str, str]) -> str:
    date = front.get("date", "")
    match = re.match(r"(\d{4})-(\d{2})-(\d{2})", date or path.name)
    if not match:
        return "/"
    year, month, day = match.groups()
    slug = path.stem.split("-", 3)[3] if path.stem.count("-") >= 3 else path.stem
    return f"/{year}/{month}/{day}/{slug}/"


def build_posts() -> list[dict]:
    posts: list[dict] = []
    for path in sorted((ROOT / "_posts").glob("*.markdown")):
        front, body = split_front_matter(read(path))
        tags = parse_list(front.get("tags", ""))
        posts.append(
            {
                "title": unquote(front.get("title", "")),
                "date": parse_date(front.get("date", ""), path.name[:10]),
                "tags": tags,
                "order": int(front["order"]) if front.get("order", "").isdigit() else 0,
                "url": post_url(path, front),
                "description": unquote(front.get("description", "")),
                "content": body,
                "image": unquote(front.get("image", "")) or None,
                "_path": path.name,
            }
        )
    posts.sort(key=lambda post: (post["date"], post["order"]), reverse=True)
    for index, post in enumerate(posts):
        post["previous"] = posts[index + 1] if index + 1 < len(posts) else None
        post["next"] = posts[index - 1] if index > 0 else None
    return posts


def make_environment() -> Environment:
    env = Environment()

    def date_filter(ctx, value, fmt):
        if isinstance(value, datetime):
            moment = value
        else:
            moment = parse_date(str(value))
        fmt = fmt or "%Y-%m-%d"
        if fmt == "%B %-d, %Y":
            return f"{moment.strftime('%B')} {moment.day}, {moment.year}"
        if fmt == "%b %d, %Y":
            return f"{moment.strftime('%b')} {moment.day:02d}, {moment.year}"
        return moment.strftime(fmt.replace("%-d", "%d").replace("%-m", "%m").replace("%-H", "%H"))

    def jsonify(ctx, value):
        return json.dumps(value, ensure_ascii=False)

    def where_tag(ctx, items, slug):
        return [item for item in list(items) if slug in (item.get("tags") or [])]

    def absolute_url(ctx, path):
        path = str(path or "/")
        return SITE_URL + (path if path.startswith("/") else "/" + path)

    def relative_url(ctx, path):
        return str(path or "/")

    def uri_escape(ctx, value):
        return urllib.parse.quote(str(value or ""), safe="")

    def strip_html(ctx, value):
        return re.sub(r"<[^>]*>", "", str(value or ""))

    def strip_newlines(ctx, value):
        return str(value or "").replace("\r", "").replace("\n", "")

    def date_to_xmlschema(ctx, value):
        moment = value if isinstance(value, datetime) else parse_date(str(value))
        return moment.isoformat()

    env.filters.update(
        {
            "date": date_filter,
            "jsonify": jsonify,
            "where_tag": where_tag,
            "absolute_url": absolute_url,
            "relative_url": relative_url,
            "uri_escape": uri_escape,
            "strip_html": strip_html,
            "strip_newlines": strip_newlines,
            "date_to_xmlschema": date_to_xmlschema,
        }
    )
    return env


ENV = make_environment()
INCLUDE_RE = re.compile(r"{%\s*include\s+([^\s%]+)\s*%}")
WHERE_EXP_RE = re.compile(
    r"where_exp:\s*[\"']post[\"']\s*,\s*[\"']post\.tags contains ([^\"']+)[\"']"
)


def expand_includes(text: str, stack: tuple[str, ...] = ()) -> str:
    def replace(match: re.Match) -> str:
        name = match.group(1)
        if name in stack:
            raise RuntimeError(f"recursive include: {name}")
        path = ROOT / "_includes" / name
        if not path.exists():
            raise RuntimeError(f"missing include: {name}")
        return expand_includes(read(path), stack + (name,))

    return INCLUDE_RE.sub(replace, text)


def render_liquid(source: str, context: dict) -> str:
    source = expand_includes(source)
    source = WHERE_EXP_RE.sub(r"where_tag: \1", source)
    return ENV.render(source, context)


def markdown_converter() -> markdown.Markdown:
    extensions = ["extra", "sane_lists", "toc"]
    try:
        import pygments  # noqa: F401
    except ImportError:
        pass
    else:
        extensions.append("codehilite")
    return markdown.Markdown(
        extensions=extensions,
        extension_configs={"codehilite": {"css_class": "highlight", "guess_lang": False}},
    )


MD = markdown_converter()
DISPLAY_MATH_RE = re.compile(r"\$\$(.+?)\$\$", re.S)


def protect_display_math(text: str) -> tuple[str, list[tuple[str, bool]]]:
    """Keep $$...$$ away from Markdown emphasis/line-break handling."""
    blocks: list[tuple[str, bool]] = []

    def replace(match: re.Match) -> str:
        line_start = text.rfind("\n", 0, match.start()) + 1
        line_end = text.find("\n", match.end())
        if line_end == -1:
            line_end = len(text)
        before = text[line_start:match.start()]
        after = text[match.end():line_end]
        is_block = not before.strip() and not after.strip()
        blocks.append((match.group(1), is_block))
        return f"MATHJAXDISPLAYBLOCK{len(blocks) - 1}TOKEN"

    return DISPLAY_MATH_RE.sub(replace, text), blocks


def restore_display_math(text: str, blocks: list[tuple[str, bool]]) -> str:
    for index, (tex, is_block) in enumerate(blocks):
        value = html.escape(tex, quote=False)
        rendered = f"\\[\n{value}\n\\]" if is_block else f"\\({value}\\)"
        text = text.replace(f"MATHJAXDISPLAYBLOCK{index}TOKEN", rendered)
    return text


def render_page(path: Path, page: dict, site: dict, paginator: dict | None = None,
                convert_markdown: bool = False) -> str:
    front, body = split_front_matter(read(path))
    page = dict(page)
    for key, value in front.items():
        if key == "layout":
            continue
        page[key] = parse_list(value) if key == "tags" else unquote(value)
    if "order" in page and str(page["order"]).isdigit():
        page["order"] = int(page["order"])
    context = {"page": page, "site": site, "paginator": paginator or {}}
    content = render_liquid(body, context)
    if convert_markdown:
        content, math_blocks = protect_display_math(content)
        content = MD.convert(content)
        MD.reset()
        content = restore_display_math(content, math_blocks)

    layout = front.get("layout")
    while layout and layout != "null":
        layout_path = ROOT / "_layouts" / f"{layout}.html"
        if not layout_path.exists():
            raise RuntimeError(f"missing layout: {layout}")
        layout_front, layout_body = split_front_matter(read(layout_path))
        context = {"content": content, "page": page, "site": site, "paginator": paginator or {}}
        content = render_liquid(layout_body, context)
        layout = layout_front.get("layout")
    return content


def write_output(relative: str, content: str) -> None:
    path = OUT / relative
    path.parent.mkdir(parents=True, exist_ok=True)
    try:
        path.write_text(content, encoding="utf-8")
    except PermissionError:
        WARNINGS.append(f"locked, skipped: {relative}")


def sync_tree(source: Path, destination: Path) -> None:
    for item in source.rglob("*"):
        if not item.is_file():
            continue
        target = destination / item.relative_to(source)
        target.parent.mkdir(parents=True, exist_ok=True)
        try:
            if target.exists() and target.stat().st_size == item.stat().st_size:
                continue
            shutil.copy2(item, target)
        except PermissionError:
            WARNINGS.append(f"locked, skipped: {target.relative_to(OUT)}")


def build() -> None:
    global MD
    MD = markdown_converter()
    OUT.mkdir(parents=True, exist_ok=True)
    (OUT / "assets" / "css").mkdir(parents=True, exist_ok=True)

    settings = parse_settings()
    sections = parse_tags_data()
    posts = build_posts()
    site = {
        "url": SITE_URL,
        "baseurl": "",
        "title": settings.get("title", ""),
        "description": settings.get("description", ""),
        "time": datetime.now(),
        "posts": posts,
        "data": {"tags": sections, "settings": settings},
        "minima": {},
    }

    total_pages = max(1, math.ceil(len(posts) / 5))
    for number in range(1, total_pages + 1):
        paginator = {
            "page": number,
            "per_page": 5,
            "posts": posts[(number - 1) * 5:number * 5],
            "total_posts": len(posts),
            "total_pages": total_pages,
            "previous_page": number - 1 if number > 1 else None,
            "next_page": number + 1 if number < total_pages else None,
        }
        page = {"url": "/" if number == 1 else f"/page/{number}/"}
        html = render_page(ROOT / "index.html", page, site, paginator)
        write_output("index.html" if number == 1 else f"page/{number}/index.html", html)

    for post in posts:
        html = render_page(ROOT / "_posts" / post["_path"], post, site, convert_markdown=True)
        write_output(post["url"].strip("/") + "/index.html", html)

    for page_path in sorted((ROOT / "_pages").glob("*.markdown")):
        front, _ = split_front_matter(read(page_path))
        permalink = unquote(front.get("permalink", ""))
        if not permalink:
            WARNINGS.append(f"skip page without permalink: {page_path.name}")
            continue
        page = {
            "url": permalink,
            "permalink": permalink,
            "title": unquote(front.get("title", "")),
            "slug": unquote(front.get("slug", "")),
            "description": unquote(front.get("description", "")),
        }
        html = render_page(page_path, page, site, convert_markdown=True)
        write_output(permalink.strip("/") + "/index.html", html)

    html = render_page(ROOT / "404.html", {"url": "/404.html"}, site)
    write_output("404.html", html)

    search_front, search_body = split_front_matter(read(ROOT / "search.json"))
    write_output("search.json", render_liquid(search_body, {"site": site}))

    css = sass.compile(
        filename=str(ROOT / "_sass" / "main.scss"),
        include_paths=[str(ROOT / "_sass")],
        output_style="compressed",
    )
    write_output("assets/css/main.css", css)

    for folder in ("images", "js"):
        sync_tree(ROOT / folder, OUT / folder)

    print(f"Built {len(posts)} posts, {len(sections)} tag pages, {total_pages} home pages into {OUT}")
    for warning in WARNINGS:
        print("warning:", warning)


def source_mtime() -> float:
    watched = [
        ROOT / "_data",
        ROOT / "_includes",
        ROOT / "_layouts",
        ROOT / "_pages",
        ROOT / "_posts",
        ROOT / "_sass",
        ROOT / "assets",
        ROOT / "images",
        ROOT / "js",
    ]
    latest = 0.0
    for folder in watched:
        if folder.is_file():
            latest = max(latest, folder.stat().st_mtime)
            continue
        for path in folder.rglob("*"):
            if path.is_file():
                latest = max(latest, path.stat().st_mtime)
    for name in ("index.html", "search.json", "404.html"):
        path = ROOT / name
        if path.exists():
            latest = max(latest, path.stat().st_mtime)
    return latest


def watch_sources() -> None:
    last = source_mtime()
    while True:
        time.sleep(1.5)
        current = source_mtime()
        if current <= last:
            continue
        last = current
        try:
            build()
            print("Rebuilt after source change. Refresh the browser.", flush=True)
        except Exception as exc:  # keep the old preview available
            print(f"Rebuild failed: {exc}", flush=True)


def serve(port: int) -> None:
    handler = partial(SimpleHTTPRequestHandler, directory=str(OUT))
    server = None
    for candidate in range(port, port + 20):
        try:
            server = ThreadingHTTPServer(("127.0.0.1", candidate), handler)
            port = candidate
            break
        except OSError:
            continue
    if server is None:
        raise SystemExit(f"No free port in {port}-{port + 19}")
    print(f"Preview: http://127.0.0.1:{port}/")
    print("Press Ctrl+C to stop. Re-run this script after editing files.")
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        print("\nStopped.")
    finally:
        server.server_close()


def main() -> int:
    parser = argparse.ArgumentParser(description="Local preview for the Jekyll blog")
    parser.add_argument("--build-only", action="store_true", help="build into _preview_site and exit")
    parser.add_argument("--port", type=int, default=4000, help="preferred local port (default 4000)")
    parser.add_argument("--watch", action="store_true", help="rebuild when source files change")
    args = parser.parse_args()

    global SITE_URL
    SITE_URL = f"http://127.0.0.1:{args.port}"
    build()
    if args.build_only:
        return 0
    if args.watch:
        threading.Thread(target=watch_sources, daemon=True).start()
        print("Watching sources (refresh the browser after a rebuild).", flush=True)
    serve(args.port)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
