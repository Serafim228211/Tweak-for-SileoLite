#!/usr/bin/env python3
"""Автономный генератор APT-репозитория для Sileo-lite / Sileo на GitHub Pages.
Работает на чистом Python 3 (без сторонних библиотек) как в a-Shell на iPhone,
так и в GitHub Actions.

Создаёт структуру:
  index.html                 (редирект на ./repo/)
  repo/
    index.html               (веб-страница репозитория с кнопкой Add to Sileo)
    CydiaIcon.png            (иконка репозитория 128x128)
    Packages                 (несжатый индекс для Sileo-lite)
    Packages.gz              (gzip-индекс)
    Packages.bz2             (bzip2-индекс)
    Release                  (метаданные + MD5/SHA256 контрольные суммы)
    debs/*.deb               (пакеты)
    depictions/<id>.json     (Sileo Native Depiction карточки)
"""

from __future__ import annotations

import bz2
import email.utils
import gzip
import hashlib
import io
import json
import math
import struct
import tarfile
import zlib
from pathlib import Path

ROOT_DIR = Path(__file__).resolve().parent.parent
CONFIG_PATH = ROOT_DIR / "repo_config.json"

DEFAULT_CONFIG = {
    "github_username": "YOUR_GITHUB_USERNAME",
    "github_repo": "Sileo-lite-repo",
    "repo_subdir": "repo",
    "origin": "My Sileo-lite Repo",
    "label": "My Sileo-lite Repo",
    "description": "Custom tweaks repository for Sileo-lite (iOS 27.0-27.2.1)",
    "suite": "stable",
    "version": "1.0",
    "codename": "ios",
    "architectures": "iphoneos-arm64 all",
    "components": "main",
    "tint_color": "#0A84FF",
}

STRIP_FIELDS = {
    "filename",
    "size",
    "md5sum",
    "sha1",
    "sha256",
    "sileodepiction",
    "icon",
}


def load_config() -> dict:
    """Читает repo_config.json или создаёт файл с настройками по умолчанию."""
    if CONFIG_PATH.exists():
        data = json.loads(CONFIG_PATH.read_text(encoding="utf-8"))
        merged = dict(DEFAULT_CONFIG)
        merged.update(data)
        return merged
    CONFIG_PATH.write_text(json.dumps(DEFAULT_CONFIG, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
    return dict(DEFAULT_CONFIG)


def parse_ar(deb_bytes: bytes) -> dict[str, bytes]:
    """Читает секции GNU ar архива (.deb) без внешних утилит."""
    if not deb_bytes.startswith(b"!<arch>\n"):
        raise ValueError("Некорректный .deb файл: отсутствует заголовок !<arch>")
    members: dict[str, bytes] = {}
    pos = 8
    total = len(deb_bytes)
    while pos + 60 <= total:
        header = deb_bytes[pos : pos + 60]
        raw_name = header[0:16].decode("ascii", errors="ignore").strip().rstrip("/")
        size_str = header[48:58].decode("ascii", errors="ignore").strip()
        if not size_str.isdigit():
            break
        size = int(size_str)
        data_start = pos + 60
        data_end = data_start + size
        members[raw_name] = deb_bytes[data_start:data_end]
        pos = data_end + (size % 2)
    return members


def extract_control_text(deb_path: Path) -> str:
    """Извлекает текст DEBIAN/control из .deb (поддерживает .tar, .gz, .bz2, .xz)."""
    members = parse_ar(deb_path.read_bytes())
    control_blob = None
    for name, blob in members.items():
        if name.startswith("control.tar"):
            control_blob = blob
            break
    if control_blob is None:
        raise ValueError(f"В {deb_path.name} не найден control.tar*")

    with tarfile.open(fileobj=io.BytesIO(control_blob), mode="r:*") as tf:
        for member in tf.getmembers():
            clean_name = member.name.lstrip("./")
            if clean_name == "control" and member.isfile():
                extracted = tf.extractfile(member)
                if extracted is not None:
                    return extracted.read().decode("utf-8", errors="replace")
    raise ValueError(f"В {deb_path.name} не найден файл control внутри control.tar")


def parse_control_fields(control_text: str) -> tuple[list[tuple[str, str]], dict[str, str]]:
    """Разбирает Debian control на упорядоченный список полей и словарь."""
    ordered: list[tuple[str, str]] = []
    lookup: dict[str, str] = {}
    for line in control_text.replace("\r\n", "\n").split("\n"):
        if not line.strip():
            continue
        if line[0] in (" ", "\t") and ordered:
            key, val = ordered[-1]
            ordered[-1] = (key, val + "\n" + line)
            lookup[key.lower()] = ordered[-1][1]
        elif ":" in line:
            key, val = line.split(":", 1)
            key = key.strip()
            val = val.strip()
            if key.lower() in STRIP_FIELDS:
                continue
            ordered.append((key, val))
            lookup[key.lower()] = val
    return ordered, lookup


def make_png_chunk(chunk_type: bytes, data: bytes) -> bytes:
    """Формирует PNG-чанк с длиной и CRC32."""
    crc = zlib.crc32(chunk_type + data) & 0xFFFFFFFF
    return struct.pack(">I", len(data)) + chunk_type + data + struct.pack(">I", crc)


def generate_default_icon(out_path: Path) -> None:
    """Генерирует стеклянную иконку 128x128 CydiaIcon.png на чистом Python."""
    size = 128
    rows = bytearray()
    center = (size - 1) / 2.0
    for y in range(size):
        rows.append(0)  # PNG filter type 0
        ny = (y - center) / (size / 2.0)
        for x in range(size):
            nx = (x - center) / (size / 2.0)
            # Сквиркл (iOS rounded icon shape)
            superellipse = (abs(nx) ** 4.2) + (abs(ny) ** 4.2)
            if superellipse > 1.0:
                rows.extend((0, 0, 0, 0))
                continue

            # Градиент фона (голубой -> синий -> индиго)
            t = (x + y) / float(2 * size)
            r = int(20 + 28 * (1.0 - t))
            g = int(165 - 65 * t)
            b = int(245 - 15 * t)

            # Верхний стеклянный блик
            if ny < 0.0:
                gloss = max(0.0, (-ny) * 0.35)
                r = min(255, int(r + 255 * gloss))
                g = min(255, int(g + 255 * gloss))
                b = min(255, int(b + 255 * gloss))

            # Центральное светлое кольцо + точка (эмблема пакета)
            dist = math.hypot(nx, ny)
            if 0.30 <= dist <= 0.44 or dist <= 0.14:
                r = min(255, int(r * 0.25 + 255 * 0.75))
                g = min(255, int(g * 0.25 + 255 * 0.75))
                b = min(255, int(b * 0.25 + 255 * 0.75))

            # Мягкое сглаживание краёв
            alpha = 255 if superellipse < 0.94 else int(255 * (1.0 - superellipse) / 0.06)
            rows.extend((r, g, b, max(0, min(255, alpha))))

    ihdr = struct.pack(">IIBBBBB", size, size, 8, 6, 0, 0, 0)
    png = (
        b"\x89PNG\r\n\x1a\n"
        + make_png_chunk(b"IHDR", ihdr)
        + make_png_chunk(b"IDAT", zlib.compress(bytes(rows), 9))
        + make_png_chunk(b"IEND", b"")
    )
    out_path.write_bytes(png)


def make_depiction(meta: dict[str, str], tint_color: str) -> dict:
    """Создаёт Sileo Native Depiction JSON для карточки пакета."""
    name = meta.get("name") or meta.get("package", "Package")
    version = meta.get("version", "1.0.0")
    author = meta.get("author") or meta.get("maintainer", "Unknown")
    section = meta.get("section", "Tweaks")
    arch = meta.get("architecture", "iphoneos-arm64")
    desc = meta.get("description", "Sileo-lite tweak package.")
    depends = meta.get("depends", "firmware (>= 27.0)")

    return {
        "minVersion": "0.1",
        "tintColor": tint_color,
        "tabs": [
            {
                "tabname": "Details",
                "class": "DepictionStackView",
                "views": [
                    {
                        "class": "DepictionHeaderView",
                        "title": name,
                        "useBoldColor": True,
                        "useBottomMargin": False,
                    },
                    {
                        "class": "DepictionMarkdownView",
                        "markdown": desc,
                        "useSpacing": True,
                    },
                    {"class": "DepictionSeparatorView"},
                    {
                        "class": "DepictionHeaderView",
                        "title": "Information",
                        "useBoldColor": True,
                    },
                    {
                        "class": "DepictionTableTextView",
                        "title": "Version",
                        "text": version,
                    },
                    {
                        "class": "DepictionTableTextView",
                        "title": "Author",
                        "text": author,
                    },
                    {
                        "class": "DepictionTableTextView",
                        "title": "Section",
                        "text": section,
                    },
                    {
                        "class": "DepictionTableTextView",
                        "title": "Architecture",
                        "text": arch,
                    },
                    {
                        "class": "DepictionTableTextView",
                        "title": "Depends",
                        "text": depends,
                    },
                ],
            }
        ],
        "class": "DepictionTabView",
    }


def build_repo_html(cfg: dict, base_url: str) -> str:
    """Генерирует адаптивную веб-страницу репозитория в стиле iOS Glass."""
    origin = cfg["origin"]
    description = cfg["description"]
    tint = cfg["tint_color"]
    return f"""<!DOCTYPE html>
<html lang="ru">
<head>
  <meta charset="UTF-8" />
  <meta name="viewport" content="width=device-width, initial-scale=1.0" />
  <title>{origin}</title>
  <style>
    :root {{
      --bg: #f2f4f8;
      --card: rgba(255, 255, 255, 0.78);
      --border: rgba(0, 0, 0, 0.08);
      --text: #111827;
      --muted: #6b7280;
      --accent: {tint};
    }}
    @media (prefers-color-scheme: dark) {{
      :root {{
        --bg: #0b0d12;
        --card: rgba(28, 30, 38, 0.78);
        --border: rgba(255, 255, 255, 0.12);
        --text: #f3f4f6;
        --muted: #9ca3af;
      }}
    }}
    * {{ box-sizing: border-box; }}
    body {{
      margin: 0;
      font-family: -apple-system, BlinkMacSystemFont, "SF Pro Text", sans-serif;
      background: radial-gradient(circle at top, rgba(10,132,255,0.18), transparent 45%), var(--bg);
      color: var(--text);
      min-height: 100vh;
      padding: 28px 16px 48px;
    }}
    .wrap {{ max-width: 680px; margin: 0 auto; }}
    .hero {{
      background: var(--card);
      backdrop-filter: blur(22px);
      -webkit-backdrop-filter: blur(22px);
      border: 1px solid var(--border);
      border-radius: 26px;
      padding: 24px;
      display: flex;
      gap: 18px;
      align-items: center;
      box-shadow: 0 12px 32px rgba(0,0,0,0.08);
    }}
    .hero img {{
      width: 72px;
      height: 72px;
      border-radius: 18px;
      flex-shrink: 0;
    }}
    h1 {{ margin: 0 0 6px; font-size: 24px; }}
    .desc {{ margin: 0; color: var(--muted); font-size: 14px; line-height: 1.45; }}
    .url-box {{
      margin-top: 16px;
      padding: 12px 14px;
      border-radius: 14px;
      background: rgba(127,127,127,0.1);
      font-family: ui-monospace, SFMono-Regular, Menlo, monospace;
      font-size: 13px;
      word-break: break-all;
    }}
    .actions {{
      display: flex;
      flex-wrap: wrap;
      gap: 10px;
      margin-top: 16px;
    }}
    .btn {{
      display: inline-flex;
      align-items: center;
      justify-content: center;
      padding: 11px 18px;
      border-radius: 999px;
      font-weight: 600;
      font-size: 14px;
      text-decoration: none;
      border: none;
      cursor: pointer;
    }}
    .btn-primary {{ background: var(--accent); color: #fff; }}
    .btn-secondary {{ background: rgba(127,127,127,0.16); color: var(--text); }}
    h2 {{ margin: 28px 4px 12px; font-size: 18px; }}
    .pkg-list {{ display: flex; flex-direction: column; gap: 12px; }}
    .pkg {{
      background: var(--card);
      backdrop-filter: blur(18px);
      -webkit-backdrop-filter: blur(18px);
      border: 1px solid var(--border);
      border-radius: 20px;
      padding: 16px 18px;
    }}
    .pkg-top {{
      display: flex;
      justify-content: space-between;
      align-items: center;
      gap: 12px;
    }}
    .pkg-name {{ font-weight: 700; font-size: 16px; }}
    .badge {{
      font-size: 12px;
      font-weight: 600;
      padding: 4px 10px;
      border-radius: 999px;
      background: rgba(10,132,255,0.15);
      color: var(--accent);
      white-space: nowrap;
    }}
    .pkg-id {{ font-size: 12px; color: var(--muted); margin: 3px 0 8px; }}
    .pkg-desc {{ font-size: 14px; line-height: 1.4; margin: 0 0 12px; }}
    .pkg-foot {{
      display: flex;
      justify-content: space-between;
      align-items: center;
      font-size: 12px;
      color: var(--muted);
    }}
    .dl {{ color: var(--accent); font-weight: 600; text-decoration: none; }}
    @media (max-width: 520px) {{
      .hero {{ flex-direction: column; text-align: center; }}
      .actions {{ justify-content: center; }}
    }}
  </style>
</head>
<body>
  <div class="wrap">
    <section class="hero">
      <img src="./CydiaIcon.png" alt="Repo Icon" />
      <div style="flex:1">
        <h1>{origin}</h1>
        <p class="desc">{description}</p>
        <div class="url-box" id="repoUrl">{base_url}</div>
        <div class="actions">
          <a class="btn btn-primary" id="addSileoBtn" href="sileo://source/{base_url}">Добавить в Sileo</a>
          <button class="btn btn-secondary" id="copyBtn" type="button">Скопировать URL</button>
        </div>
      </div>
    </section>

    <h2>Пакеты (<span id="pkgCount">0</span>)</h2>
    <div class="pkg-list" id="pkgList">
      <div class="pkg">Загрузка списка пакетов...</div>
    </div>
  </div>

  <script>
    const repoUrl = window.location.origin + window.location.pathname.replace(/\\/index\\.html$/, "").replace(/\\/$/, "");
    document.getElementById("repoUrl").textContent = repoUrl;
    document.getElementById("addSileoBtn").href = "sileo://source/" + repoUrl;

    document.getElementById("copyBtn").addEventListener("click", async () => {{
      try {{
        await navigator.clipboard.writeText(repoUrl);
        document.getElementById("copyBtn").textContent = "Скопировано!";
        setTimeout(() => document.getElementById("copyBtn").textContent = "Скопировать URL", 1800);
      }} catch (_) {{
        prompt("Скопируй URL репозитория:", repoUrl);
      }}
    }});

    function parsePackages(raw) {{
      return raw.trim().split(/\\n\\s*\\n/).filter(Boolean).map(block => {{
        const obj = {{}};
        let lastKey = "";
        for (const line of block.split("\\n")) {{
          if (/^[ \\t]/.test(line) && lastKey) {{
            obj[lastKey] += "\\n" + line.trim();
          }} else {{
            const idx = line.indexOf(":");
            if (idx > 0) {{
              lastKey = line.slice(0, idx).trim();
              obj[lastKey] = line.slice(idx + 1).trim();
            }}
          }}
        }}
        return obj;
      }});
    }}

    function escapeHtml(s) {{
      return String(s || "").replace(/[&<>"']/g, m => ({{
        "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;"
      }})[m]);
    }}

    fetch("./Packages", {{ cache: "no-store" }})
      .then(r => r.ok ? r.text() : "")
      .then(txt => {{
        const pkgs = parsePackages(txt);
        document.getElementById("pkgCount").textContent = String(pkgs.length);
        const list = document.getElementById("pkgList");
        if (!pkgs.length) {{
          list.innerHTML = '<div class="pkg">Пока нет пакетов. Загрузи .deb в папку <code>repo/debs/</code>.</div>';
          return;
        }}
        list.innerHTML = pkgs.map(p => {{
          const name = escapeHtml(p.Name || p.Package);
          const id = escapeHtml(p.Package);
          const ver = escapeHtml(p.Version || "1.0");
          const desc = escapeHtml(p.Description || "");
          const sizeKb = p.Size ? (Number(p.Size) / 1024).toFixed(1) + " KB" : "";
          const file = escapeHtml(p.Filename || "");
          return `
            <article class="pkg">
              <div class="pkg-top">
                <div class="pkg-name">${{name}}</div>
                <span class="badge">v${{ver}}</span>
              </div>
              <div class="pkg-id">${{id}}</div>
              <p class="pkg-desc">${{desc}}</p>
              <div class="pkg-foot">
                <span>${{escapeHtml(p.Section || "Tweaks")}} • ${{sizeKb}}</span>
                ${{file ? `<a class="dl" href="./${{file}}">Скачать .deb</a>` : ""}}
              </div>
            </article>
          `;
        }}).join("");
      }})
      .catch(() => {{
        document.getElementById("pkgList").innerHTML = '<div class="pkg">Не удалось загрузить файл Packages.</div>';
      }});
  </script>
</body>
</html>
"""


def build_root_redirect_html(repo_subdir: str) -> str:
    """Создаёт корневой index.html с редиректом на ./repo/."""
    target = f"./{repo_subdir.strip('/')}/" if repo_subdir.strip("/") else "./"
    return f"""<!DOCTYPE html>
<html lang="ru">
<head>
  <meta charset="UTF-8" />
  <meta http-equiv="refresh" content="0; url={target}" />
  <title>Redirecting to Sileo-lite Repo...</title>
</head>
<body>
  <p>Переход в репозиторий: <a href="{target}">{target}</a></p>
</body>
</html>
"""


def build_repo() -> None:
    """Сканирует repo/debs/*.deb и генерирует все файлы APT-репозитория."""
    cfg = load_config()
    subdir = cfg.get("repo_subdir", "repo").strip("/")
    repo_dir = ROOT_DIR / subdir if subdir else ROOT_DIR
    debs_dir = repo_dir / "debs"
    depictions_dir = repo_dir / "depictions"

    debs_dir.mkdir(parents=True, exist_ok=True)
    depictions_dir.mkdir(parents=True, exist_ok=True)

    # Генерируем иконку, если пользователь не загрузил свою
    icon_path = repo_dir / "CydiaIcon.png"
    if not icon_path.exists():
        generate_default_icon(icon_path)

    user = cfg["github_username"].strip()
    gh_repo = cfg["github_repo"].strip()
    base_url = f"https://{user}.github.io/{gh_repo}"
    if subdir:
        base_url = f"{base_url}/{subdir}"

    deb_files = sorted(debs_dir.glob("*.deb"), key=lambda p: p.name.lower())
    stanzas: list[tuple[str, str, str]] = []

    for deb_path in deb_files:
        raw_bytes = deb_path.read_bytes()
        control_text = extract_control_text(deb_path)
        ordered_fields, meta = parse_control_fields(control_text)

        pkg_id = meta.get("package")
        if not pkg_id:
            print(f"[SKIP] {deb_path.name}: отсутствует поле Package")
            continue

        # Создаём или обновляем Native Depiction JSON (если нет ручного .custom)
        depiction_file = depictions_dir / f"{pkg_id}.json"
        if not (depictions_dir / f"{pkg_id}.custom.json").exists():
            depiction_json = make_depiction(meta, cfg["tint_color"])
            depiction_file.write_text(
                json.dumps(depiction_json, indent=2, ensure_ascii=False) + "\n",
                encoding="utf-8",
            )

        md5_hex = hashlib.md5(raw_bytes).hexdigest()
        sha1_hex = hashlib.sha1(raw_bytes).hexdigest()
        sha256_hex = hashlib.sha256(raw_bytes).hexdigest()

        lines = [f"{k}: {v}" for k, v in ordered_fields]
        lines.append(f"Filename: debs/{deb_path.name}")
        lines.append(f"Size: {len(raw_bytes)}")
        lines.append(f"MD5sum: {md5_hex}")
        lines.append(f"SHA1: {sha1_hex}")
        lines.append(f"SHA256: {sha256_hex}")
        lines.append(f"Icon: {base_url}/CydiaIcon.png")
        lines.append(f"SileoDepiction: {base_url}/depictions/{pkg_id}.json")

        stanzas.append((pkg_id.lower(), meta.get("version", ""), "\n".join(lines)))

    stanzas.sort(key=lambda item: (item[0], item[1]))
    packages_text = ("\n\n".join(item[2] for item in stanzas) + "\n") if stanzas else ""
    packages_bytes = packages_text.encode("utf-8")

    # Записываем Packages, Packages.gz и Packages.bz2
    (repo_dir / "Packages").write_bytes(packages_bytes)

    gz_buf = io.BytesIO()
    with gzip.GzipFile(filename="Packages", mode="wb", fileobj=gz_buf, mtime=0) as gz:
        gz.write(packages_bytes)
    packages_gz = gz_buf.getvalue()
    (repo_dir / "Packages.gz").write_bytes(packages_gz)

    packages_bz2 = bz2.compress(packages_bytes)
    (repo_dir / "Packages.bz2").write_bytes(packages_bz2)

    # Генерируем Release с контрольными суммами
    index_files = [
        ("Packages", packages_bytes),
        ("Packages.gz", packages_gz),
        ("Packages.bz2", packages_bz2),
    ]
    md5_lines = [f" {hashlib.md5(b).hexdigest()} {len(b)} {n}" for n, b in index_files]
    sha256_lines = [f" {hashlib.sha256(b).hexdigest()} {len(b)} {n}" for n, b in index_files]

    release_lines = [
        f"Origin: {cfg['origin']}",
        f"Label: {cfg['label']}",
        f"Suite: {cfg['suite']}",
        f"Version: {cfg['version']}",
        f"Codename: {cfg['codename']}",
        f"Date: {email.utils.formatdate(usegmt=True)}",
        f"Architectures: {cfg['architectures']}",
        f"Components: {cfg['components']}",
        f"Description: {cfg['description']}",
        "MD5Sum:",
        *md5_lines,
        "SHA256:",
        *sha256_lines,
        "",
    ]
    (repo_dir / "Release").write_text("\n".join(release_lines), encoding="utf-8")

    # Обновляем веб-страницы
    (repo_dir / "index.html").write_text(build_repo_html(cfg, base_url), encoding="utf-8")
    if subdir:
        (ROOT_DIR / "index.html").write_text(build_root_redirect_html(subdir), encoding="utf-8")

    print(f"Репозиторий обновлён: {len(stanzas)} пакет(ов)")
    print(f"URL для Sileo-lite: {base_url}")


if __name__ == "__main__":
    build_repo()
