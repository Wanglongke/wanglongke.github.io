"""Static consistency checks for the Jekyll blog (no Ruby required)."""
from __future__ import annotations

import re
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
SITE_URL = "https://wanglongke.github.io"

errors: list[str] = []
warnings: list[str] = []


def read(path: Path) -> str:
    return path.read_text(encoding="utf-8-sig")


def front_matter(path: Path) -> dict[str, str]:
    text = read(path)
    m = re.match(r"^---\r?\n(.*?)\r?\n---\r?\n?", text, flags=re.S)
    if not m:
        errors.append(f"missing front matter: {path.relative_to(ROOT)}")
        return {}
    data: dict[str, str] = {}
    for line in m.group(1).splitlines():
        if not line.strip() or line.lstrip().startswith("#"):
            continue
        key, sep, value = line.partition(":")
        if not sep:
            continue
        data[key.strip()] = value.strip()
    return data


def body(path: Path) -> str:
    text = read(path)
    m = re.match(r"^---\r?\n.*?\r?\n---\r?\n?", text, flags=re.S)
    return text[m.end():] if m else text


def parse_list(value: str) -> list[str]:
    value = value.strip()
    if value.startswith("[") and value.endswith("]"):
        return [v.strip().strip('"').strip("'") for v in value[1:-1].split(",") if v.strip()]
    return [value.strip().strip('"').strip("'")] if value else []


def parse_tags_data() -> list[dict[str, str]]:
    sections: list[dict[str, str]] = []
    current: dict[str, str] | None = None
    for line in read(ROOT / "_data" / "tags.yml").splitlines():
        if not line.strip() or line.lstrip().startswith("#"):
            continue
        m = re.match(r"^\s*-\s+(\w+):\s*(.*)$", line)
        if m:
            current = {m.group(1): m.group(2).strip().strip('"')}
            sections.append(current)
            continue
        m = re.match(r"^\s+(\w+):\s*(.*)$", line)
        if m and current is not None:
            current[m.group(1)] = m.group(2).strip().strip('"')
        else:
            errors.append(f"unparsed tags.yml line: {line!r}")
    return sections


def liquid_balance(path: Path) -> None:
    text = read(path)
    stack: list[tuple[str, int]] = []
    opens = {"if", "unless", "for", "capture", "case", "tablerow", "raw", "comment", "highlight"}
    closes = {f"end{x}" for x in opens}
    for match in re.finditer(r"{%\s*(.*?)\s*%}", text, flags=re.S):
        tokens = match.group(1).split()
        if not tokens:
            continue
        tag = tokens[0]
        if tag in opens:
            stack.append((tag, match.start()))
        elif tag in closes:
            expected = tag[3:]
            if not stack:
                errors.append(f"{path.relative_to(ROOT)}: stray {{% {tag} %}}")
            elif stack[-1][0] != expected:
                errors.append(
                    f"{path.relative_to(ROOT)}: {{% {tag} %}} closes {{% {stack[-1][0]} %}}"
                )
                stack.pop()
            else:
                stack.pop()
    for tag, pos in stack:
        line = text.count("\n", 0, pos) + 1
        errors.append(f"{path.relative_to(ROOT)}:{line}: unclosed {{% {tag} %}}")


def main() -> int:
    posts_dir = ROOT / "_posts"
    post_files = sorted(posts_dir.glob("*.markdown"))
    sections = parse_tags_data()
    tag_slugs = {s["slug"] for s in sections}
    page_by_slug: dict[str, dict[str, str]] = {}

    for page in sorted((ROOT / "_pages").glob("*.markdown")):
        fm = front_matter(page)
        if "slug" in fm:
            page_by_slug[fm["slug"]] = fm

    # Pages / layouts / includes static checks
    permalinks: dict[str, str] = {}
    for page in sorted((ROOT / "_pages").glob("*.markdown")):
        fm = front_matter(page)
        if "permalink" in fm:
            if fm["permalink"] in permalinks:
                errors.append(f"duplicate permalink {fm['permalink']}: {page.name}")
            permalinks[fm["permalink"]] = page.name

    for section in sections:
        slug = section.get("slug", "")
        if not section.get("title"):
            errors.append(f"tag {slug}: missing title")
        if not section.get("permalink"):
            errors.append(f"tag {slug}: missing permalink")
        page = page_by_slug.get(slug)
        if not page:
            errors.append(f"tag {slug}: missing _pages/tagPage-*.markdown")
        elif page.get("permalink") != section.get("permalink"):
            errors.append(
                f"tag {slug}: page permalink {page.get('permalink')} != data {section.get('permalink')}"
            )

    # Posts
    urls: dict[str, str] = {}
    counts: dict[str, int] = {}
    orders: dict[str, set[int]] = {}
    post_urls: set[str] = set()
    for path in post_files:
        fm = front_matter(path)
        name = path.name
        if fm.get("layout") != "post":
            errors.append(f"{name}: layout is {fm.get('layout')!r}, expected 'post'")
        tags = parse_list(fm.get("tags", ""))
        if len(tags) != 1:
            errors.append(f"{name}: expected exactly one tag, got {tags}")
        for tag in tags:
            if tag not in tag_slugs:
                errors.append(f"{name}: unknown tag {tag!r}")
            counts[tag] = counts.get(tag, 0) + 1
            if "order" not in fm:
                errors.append(f"{name}: missing order")
            else:
                try:
                    order = int(fm["order"])
                except ValueError:
                    errors.append(f"{name}: non-integer order {fm['order']!r}")
                else:
                    orders.setdefault(tag, set()).add(order)

        date = fm.get("date", "")
        m = re.match(r"(\d{4})-(\d{2})-(\d{2})", date or name)
        if not m:
            errors.append(f"{name}: cannot determine date")
            continue
        year, month, day = m.groups()
        slug = path.stem.split("-", 3)[3] if path.stem.count("-") >= 3 else path.stem
        url = f"/{year}/{month}/{day}/{slug}/"
        if url in post_urls:
            errors.append(f"duplicate post URL {url}: {name}")
        post_urls.add(url)
        urls[name] = url

    for tag, values in orders.items():
        expected = set(range(1, len(values) + 1))
        if values != expected:
            errors.append(f"tag {tag}: order values {sorted(values)} != 1..{len(values)}")

    if sum(counts.values()) != len(post_files):
        errors.append(f"tag membership {sum(counts.values())} != posts {len(post_files)}")

    # Templates: liquid balance, includes, layouts
    template_files = list((ROOT / "_layouts").glob("*.html"))
    template_files += list((ROOT / "_includes").glob("*.html"))
    template_files += [ROOT / "index.html", ROOT / "404.html", ROOT / "search.json"]
    template_files += list((ROOT / "_pages").glob("*.markdown"))
    include_names = {p.name for p in (ROOT / "_includes").glob("*")}
    layout_names = {p.stem for p in (ROOT / "_layouts").glob("*.html")}
    for path in template_files:
        liquid_balance(path)
        text = read(path)
        for inc in re.findall(r"{%\s*include\s+([^\s%]+)", text):
            if inc not in include_names:
                errors.append(f"{path.name}: include {inc!r} missing")
        for layout in re.findall(r"^layout:\s*(\S+)", text, flags=re.M):
            if layout not in layout_names and layout not in {"null", "default"}:
                errors.append(f"{path.name}: layout {layout!r} missing")
        if path.suffix == ".html" and "{{ scssify" in text:
            errors.append(f"{path.name}: still uses scssify")

    # CSS imports
    for scss in sorted((ROOT / "_sass").rglob("*.scss")):
        for imp in re.findall(r"@import\s+['\"]([^'\"]+)['\"]", read(scss)):
            rel = Path(imp)
            target = ROOT / "_sass" / rel
            candidates = [
                target.with_suffix(".scss"),
                target.parent / f"_{target.name}.scss",
                target / "_index.scss",
            ]
            if not any(c.exists() for c in candidates):
                errors.append(f"{scss.relative_to(ROOT)}: missing import {imp}")

    # Asset references
    expected_paths = {
        "/", "/about/", "/404.html", "/feed.xml", "/sitemap.xml", "/search.json",
        "/assets/css/main.css",
    }
    expected_paths |= post_urls
    expected_paths |= set(permalinks)
    for n in range(2, (len(post_files) + 4) // 5 + 1):
        expected_paths.add(f"/page/{n}/")
    for asset in ("js/common.js", "js/vendors/jquery-3.3.1.min.js",
                  "js/vendors/simple-jekyll-search.min.js", "images/logo.svg"):
        if not (ROOT / asset).exists():
            errors.append(f"missing asset {asset}")

    # Image references in posts and pages
    media_files = list((ROOT / "_posts").glob("*.markdown")) + list((ROOT / "_pages").glob("*.markdown"))
    media_files += [ROOT / "index.html", ROOT / "404.html"]
    media_files += list((ROOT / "_includes").glob("*.html"))
    media_files += list((ROOT / "_layouts").glob("*.html"))
    for path in media_files:
        text = body(path) if path.suffix == ".markdown" else read(path)
        for ref in re.findall(r"images/([^)\"'\s>]+)", text):
            ref = ref.rstrip(".,;")
            if "{{" in ref or "{%" in ref:
                continue
            if not (ROOT / "images" / ref).exists():
                errors.append(f"{path.relative_to(ROOT)}: missing image images/{ref}")

    # Internal links in posts and pages
    link_sources = list((ROOT / "_posts").glob("*.markdown")) + list((ROOT / "_pages").glob("*.markdown"))
    link_sources += [ROOT / "index.html", ROOT / "404.html"]
    link_sources += list((ROOT / "_includes").glob("*.html"))
    for path in link_sources:
        text = body(path) if path.suffix == ".markdown" else read(path)
        candidates = re.findall(r"\]\(([^)\s]+)\)", text) + re.findall(r"href=\"([^\"]+)\"", text)
        for raw in candidates:
            if "{{" in raw or raw.startswith(("#", "mailto:", "tel:", "javascript:")):
                continue
            if raw.startswith(SITE_URL):
                raw = raw[len(SITE_URL):] or "/"
            if raw.startswith("http://") or raw.startswith("https://"):
                continue
            if not raw.startswith("/"):
                continue
            clean = raw.split("#", 1)[0].split("?", 1)[0]
            if not clean or clean in expected_paths:
                continue
            if clean.startswith(("/images/", "/js/", "/assets/")):
                if (ROOT / clean.lstrip("/")).exists():
                    continue
                errors.append(f"{path.relative_to(ROOT)}: broken link {raw}")
                continue
            errors.append(f"{path.relative_to(ROOT)}: unknown internal link {raw}")

    print(f"posts={len(post_files)} sections={len(sections)} post_urls={len(post_urls)}")
    for section in sections:
        slug = section["slug"]
        print(f"  {slug}: {counts.get(slug, 0)} posts -> {section['permalink']}")
    if warnings:
        print("\nWARNINGS")
        for warning in warnings:
            print(" -", warning)
    if errors:
        print(f"\nERRORS ({len(errors)})")
        for error in errors:
            print(" -", error)
        return 1
    print("\nOK: tags, pages, links, images and Liquid blocks are consistent")
    return 0


if __name__ == "__main__":
    sys.exit(main())
