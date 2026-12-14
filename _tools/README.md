# 本地预览

## 方式一：不用 Ruby，直接预览（当前使用）

项目已经带了一个本地预览脚本，会渲染 Liquid 模板、Markdown 和 SCSS，生成到 `_preview_site/` 后用 Python 起一个静态服务器。

```powershell
cd D:\my_desktop\longkeWang_github\wanglongke.github.io
python _tools\local_preview.py --watch
```

然后打开：

```text
http://127.0.0.1:4000/
```

`--watch` 会监听 `_posts`、`_pages`、`_layouts`、`_includes`、`_sass`、`_data` 等目录，修改并保存后自动重新生成；浏览器刷新即可看到新效果。

只生成、不启动服务器：

```powershell
python _tools\local_preview.py --build-only
```

如果提示缺少依赖：

```powershell
python -m pip install --user python-liquid markdown libsass
```

说明：这是为了在没有 Ruby 的机器上快速看排版用的近似预览，Markdown 由 Python-Markdown 渲染，和 GitHub Pages 的 Kramdown 可能有细微差异；正式效果仍以 Jekyll 构建为准。

## 公式写法

Kramdown 只会保护 `$$...$$` 里的内容不被 Markdown 处理。因此行内公式也统一写成：

```markdown
行内公式：$$x_{i} + y_{i}$$
独立公式：

$$
\frac{a}{b}
$$
```

不要把行内公式写成 `$x_{i}$`，否则 `_`、`*` 可能先被 Markdown 当成强调符号。当前文章中的 424 个行内公式已经统一迁移成 `$$...$$`。

## 方式二：使用真正的 Jekyll（推荐用于最终确认）

1. 安装 Ruby+Devkit（Windows）：<https://rubyinstaller.org/>
2. 在项目目录执行：

```powershell
bundle install
bundle exec jekyll serve --livereload
```

3. 打开 `http://127.0.0.1:4000/`。

Jekyll 的 `--livereload` 会在保存源文件后自动刷新浏览器。如果 4000 端口被上面的预览脚本占用，可以改用：

```powershell
bundle exec jekyll serve --livereload --port 4001
```
