"""Étape 1a : le crawler (du code classique, PAS de l'IA).

Pourquoi ne pas laisser l'IA naviguer elle-même ? Parce que parcourir un site
est une tâche mécanique : suivre les liens, télécharger les fichiers. Du code
déterministe le fait plus vite, moins cher, et toujours de la même façon.
L'IA intervient ensuite (agents/scanner.py) pour *comprendre* ce qui a été récupéré.

Ce module produit, dans <out>/raw/ :
    pages/<slug>.html   le HTML brut de chaque page
    pages/<slug>.txt    le texte visible de chaque page
    images/<fichier>    toutes les images (logo, photos, fonds CSS, favicon...)
    files/<fichier>     les documents liés (PDF, menus...)
    crawl.json          l'inventaire complet : pages, liens, images, métadonnées
"""

from __future__ import annotations

import hashlib
import json
import re
import time
from collections import deque
from dataclasses import asdict, dataclass, field
from pathlib import Path
from urllib.parse import unquote, urldefrag, urljoin, urlparse

import requests
from bs4 import BeautifulSoup

from .live.events import emit

USER_AGENT = "Mozilla/5.0 (compatible; ReCode/0.1; site redesign preview)"
IMAGE_EXT = {".jpg", ".jpeg", ".png", ".gif", ".webp", ".svg", ".avif", ".ico", ".bmp"}
FILE_EXT = {".pdf", ".doc", ".docx", ".xls", ".xlsx"}
# Pages techniques des CMS (WordPress, etc.) qui n'ont aucun contenu utile.
SKIP_PATTERNS = re.compile(
    r"/(feed|comments/feed|wp-json|wp-admin|wp-login|xmlrpc\.php|wp-includes|cdn-cgi|"
    r"tag/|author/|\?replytocom=|\?p=|\?s=|/embed/?$)",
    re.I,
)
SOCIAL_DOMAINS = (
    "facebook.com", "instagram.com", "twitter.com", "x.com", "linkedin.com",
    "youtube.com", "tiktok.com", "pinterest.", "messenger.com", "wa.me", "whatsapp.com",
)
CSS_URL_RE = re.compile(r"url\(\s*['\"]?([^'\")]+)['\"]?\s*\)")


@dataclass
class PageRecord:
    url: str
    slug: str
    title: str = ""
    meta_description: str = ""
    headings: list[str] = field(default_factory=list)
    text_file: str = ""
    html_file: str = ""
    images: list[str] = field(default_factory=list)   # noms de fichiers locaux
    links_internal: list[str] = field(default_factory=list)


@dataclass
class ImageRecord:
    url: str
    file: str = ""            # nom du fichier dans raw/images ("" si échec)
    alt: str = ""
    context: str = ""         # "img", "background", "logo", "favicon", "og:image", "link"
    found_on: list[str] = field(default_factory=list)
    width: int | None = None
    height: int | None = None
    bytes: int = 0
    fallbacks: list[str] = field(default_factory=list)  # autres tailles si la 1re échoue


@dataclass
class CrawlResult:
    start_url: str
    domain: str
    pages: list[PageRecord] = field(default_factory=list)
    images: list[ImageRecord] = field(default_factory=list)
    files: list[dict] = field(default_factory=list)
    phones: list[str] = field(default_factory=list)       # liens tel:
    emails: list[str] = field(default_factory=list)       # liens mailto:
    socials: list[str] = field(default_factory=list)
    external_links: list[str] = field(default_factory=list)
    json_ld: list = field(default_factory=list)            # données structurées schema.org
    errors: list[str] = field(default_factory=list)


def _norm_domain(netloc: str) -> str:
    return netloc.lower().removeprefix("www.")


def _normalize_url(url: str) -> str:
    """Enlève l'ancre (#...) et le / final pour éviter les doublons."""
    url, _ = urldefrag(url)
    p = urlparse(url)
    path = p.path or "/"
    if path != "/" and path.endswith("/"):
        path = path[:-1]
    return p._replace(path=path, netloc=p.netloc.lower()).geturl()


def _slug_for(url: str) -> str:
    path = urlparse(url).path.strip("/")
    slug = re.sub(r"[^a-zA-Z0-9]+", "-", path).strip("-").lower()
    return slug or "index"


def _ext(url: str) -> str:
    return Path(urlparse(url).path).suffix.lower()


def _best_from_srcset(srcset: str) -> str | None:
    """Dans un srcset, garde la plus grande version de l'image."""
    best, best_w = None, -1
    # On coupe sur « , » suivi d'un espace ou précédé d'un descripteur (« 2x, » « 800w, ») :
    # certaines URL (Wix...) contiennent elles-mêmes des virgules (w_959,h_599,q_85).
    for part in re.split(r",\s+|(?<=\d[wx]),", srcset.strip()):
        bits = part.strip().split()
        if not bits:
            continue
        w = 0
        if len(bits) > 1 and bits[1].endswith(("w", "x")):
            try:
                w = int(float(bits[1][:-1]) * (1000 if bits[1].endswith("x") else 1))
            except ValueError:
                pass
        if w > best_w:
            best, best_w = bits[0], w
    return best


def _visible_text(soup: BeautifulSoup) -> str:
    soup = BeautifulSoup(str(soup), "html.parser")  # copie, on ne casse pas l'original
    for tag in soup(["script", "style", "noscript", "template", "svg"]):
        tag.decompose()
    lines = (line.strip() for line in soup.get_text("\n").splitlines())
    return "\n".join(line for line in lines if line)


class Crawler:
    def __init__(self, start_url: str, raw_dir: Path, max_pages: int = 40,
                 max_images: int = 150, delay: float = 0.3, log=print):
        if not urlparse(start_url).scheme:
            start_url = "https://" + start_url
        self.start_url = _normalize_url(start_url)
        self.domain = _norm_domain(urlparse(self.start_url).netloc)
        self.raw_dir = raw_dir
        self.max_pages = max_pages
        self.max_images = max_images
        self.delay = delay  # politesse : on ne bombarde pas le serveur du commerçant
        self.log = log
        self.session = requests.Session()
        self.session.headers["User-Agent"] = USER_AGENT
        self.result = CrawlResult(start_url=self.start_url, domain=self.domain)
        self._images: dict[str, ImageRecord] = {}
        self._used_names: set[str] = set()

    # ---------------------------------------------------------------- helpers
    def _is_internal(self, url: str) -> bool:
        return _norm_domain(urlparse(url).netloc) == self.domain

    def _get(self, url: str) -> requests.Response | None:
        try:
            resp = self.session.get(url, timeout=20)
            resp.raise_for_status()
            return resp
        except requests.RequestException as e:
            self.result.errors.append(f"{url}: {e}")
            self.log(f"  ! erreur {url}: {e}")
            return None

    def _unique_name(self, url: str, folder: str, content_type: str = "") -> str:
        name = unquote(Path(urlparse(url).path).name) or "fichier"
        name = re.sub(r"[^\w.\-]+", "_", name)
        if not Path(name).suffix and "/" in content_type:
            name += "." + content_type.split("/")[1].split(";")[0].replace("jpeg", "jpg").replace("svg+xml", "svg")
        if name in self._used_names:  # deux images différentes avec le même nom
            h = hashlib.md5(url.encode()).hexdigest()[:6]
            name = f"{Path(name).stem}-{h}{Path(name).suffix}"
        self._used_names.add(name)
        return name

    def _add_image(self, url: str, page_url: str, context: str, alt: str = "",
                   width=None, height=None, fallbacks: list[str] | None = None) -> None:
        if not url or url.startswith("data:"):
            return
        url = urljoin(page_url, url.strip())
        url, _ = urldefrag(url)
        rec = self._images.get(url)
        if rec is None:
            if len(self._images) >= self.max_images:
                return
            rec = ImageRecord(url=url, context=context, alt=alt.strip(), width=width, height=height,
                              fallbacks=[urljoin(page_url, f) for f in (fallbacks or []) if f and f != url])
            self._images[url] = rec
        else:
            if alt and not rec.alt:
                rec.alt = alt.strip()
            if context == "logo":
                rec.context = "logo"
        if page_url not in rec.found_on:
            rec.found_on.append(page_url)

    @staticmethod
    def _to_int(v):
        try:
            return int(str(v).replace("px", ""))
        except (TypeError, ValueError):
            return None

    # ------------------------------------------------------------ extraction
    def _extract_page(self, url: str, html: str) -> list[str]:
        soup = BeautifulSoup(html, "html.parser")
        slug = _slug_for(url)
        base = slug
        i = 2
        while any(p.slug == slug for p in self.result.pages):
            slug = f"{base}-{i}"
            i += 1
        pages_dir = self.raw_dir / "pages"
        (pages_dir / f"{slug}.html").write_text(html, encoding="utf-8")
        text = _visible_text(soup)
        (pages_dir / f"{slug}.txt").write_text(text, encoding="utf-8")

        meta = soup.find("meta", attrs={"name": "description"})
        page = PageRecord(
            url=url,
            slug=slug,
            title=(soup.title.get_text(strip=True) if soup.title else ""),
            meta_description=(meta.get("content", "") if meta else ""),
            headings=[h.get_text(" ", strip=True) for h in soup.find_all(["h1", "h2", "h3"])
                      if h.get_text(strip=True)],
            text_file=f"pages/{slug}.txt",
            html_file=f"pages/{slug}.html",
        )

        # --- Images <img> (src, data-src des lazy-loaders, srcset)
        for img in soup.find_all("img"):
            plain = img.get("data-src") or img.get("data-lazy-src") or img.get("src")
            src = _best_from_srcset(img.get("srcset", "") or img.get("data-srcset", "")) or plain
            classes = " ".join(img.get("class", [])).lower()
            ctx = "logo" if ("logo" in classes or img.get("itemprop") == "logo"
                             or "logo" in (src or "").lower()) else "img"
            self._add_image(src, url, ctx, img.get("alt", ""),
                            self._to_int(img.get("width")), self._to_int(img.get("height")),
                            fallbacks=[plain] if plain else None)
            if src:
                page.images.append(urljoin(url, src))
        # --- <picture><source srcset>
        for source in soup.find_all("source"):
            src = _best_from_srcset(source.get("srcset", ""))
            if src and _ext(src) in IMAGE_EXT:
                self._add_image(src, url, "img")
        # --- Images de fond en CSS (style="background-image: url(...)" et <style>)
        css_chunks = [el.get("style", "") for el in soup.find_all(style=True)]
        css_chunks += [s.get_text() for s in soup.find_all("style")]
        for chunk in css_chunks:
            for m in CSS_URL_RE.findall(chunk):
                if _ext(m) in IMAGE_EXT:
                    self._add_image(m, url, "background")
                    page.images.append(urljoin(url, m))
        # --- Favicon, image de partage (og:image)
        for link in soup.find_all("link", href=True):
            rel = " ".join(link.get("rel", [])).lower()
            if "icon" in rel:
                self._add_image(link["href"], url, "favicon")
        og = soup.find("meta", attrs={"property": "og:image"})
        if og and og.get("content"):
            self._add_image(og["content"], url, "og:image")
        # --- Données structurées JSON-LD (souvent : adresse, horaires, tél.)
        for s in soup.find_all("script", type="application/ld+json"):
            try:
                self.result.json_ld.append(json.loads(s.get_text()))
            except (json.JSONDecodeError, TypeError):
                pass

        # --- Liens : pages internes, tel:, mailto:, réseaux sociaux, fichiers
        next_urls = []
        for a in soup.find_all("a", href=True):
            href = a["href"].strip()
            low = href.lower()
            if low.startswith("tel:"):
                _append_unique(self.result.phones, unquote(href[4:]).strip())
                continue
            if low.startswith("mailto:"):
                _append_unique(self.result.emails, unquote(href[7:]).split("?")[0].strip())
                continue
            if low.startswith(("javascript:", "#", "data:")):
                continue
            absu = urljoin(url, href)
            if not absu.startswith("http"):
                continue
            ext = _ext(absu)
            if ext in IMAGE_EXT:              # lien vers une image (lightbox de galerie)
                self._add_image(absu, url, "link", a.get("title", "") or a.get_text(" ", strip=True))
                continue
            if self._is_internal(absu):
                if ext in FILE_EXT:
                    if not any(f["url"] == absu for f in self.result.files):
                        self.result.files.append({"url": absu, "label": a.get_text(" ", strip=True)})
                    continue
                n = _normalize_url(absu)
                if not SKIP_PATTERNS.search(n):
                    next_urls.append(n)
                    _append_unique(page.links_internal, n)
            else:
                if any(d in absu.lower() for d in SOCIAL_DOMAINS):
                    if absu.rstrip("/") not in [s.rstrip("/") for s in self.result.socials]:
                        self.result.socials.append(absu)
                else:
                    _append_unique(self.result.external_links, absu)

        self.result.pages.append(page)
        return next_urls

    def _download_images(self) -> None:
        img_dir = self.raw_dir / "images"
        for i, rec in enumerate(self._images.values(), 1):
            resp = self._get(rec.url)
            for alt_url in rec.fallbacks:       # la grande version manque ? on prend la normale
                if resp is not None:
                    break
                resp = self._get(alt_url)
            if resp is None:
                continue
            ctype = resp.headers.get("Content-Type", "")
            if "image" not in ctype and _ext(rec.url) not in IMAGE_EXT:
                continue
            rec.file = self._unique_name(rec.url, "images", ctype)
            (img_dir / rec.file).write_bytes(resp.content)
            rec.bytes = len(resp.content)
            self.log(f"  [image {i}/{len(self._images)}] {rec.file}")
            emit("crawl_image", file=rec.file, url=rec.url, context=rec.context, alt=rec.alt,
                 bytes=rec.bytes, n=i, total=len(self._images))
            time.sleep(self.delay / 3)
        self.result.images = list(self._images.values())

    def _download_files(self) -> None:
        for f in self.result.files:
            resp = self._get(f["url"])
            if resp is None:
                continue
            f["file"] = self._unique_name(f["url"], "files", resp.headers.get("Content-Type", ""))
            (self.raw_dir / "files" / f["file"]).write_bytes(resp.content)

    # ------------------------------------------------------------------ main
    def run(self) -> CrawlResult:
        for sub in ("pages", "images", "files"):
            (self.raw_dir / sub).mkdir(parents=True, exist_ok=True)

        queue = deque([self.start_url])
        seen = {self.start_url}
        while queue and len(self.result.pages) < self.max_pages:
            url = queue.popleft()
            resp = self._get(url)
            if resp is None or "text/html" not in resp.headers.get("Content-Type", ""):
                continue
            final = _normalize_url(resp.url)  # après redirection éventuelle
            if final != url and any(p.url == final for p in self.result.pages):
                continue
            self.log(f"  [page {len(self.result.pages) + 1}] {final}")
            emit("crawl_page", url=final, n=len(self.result.pages) + 1)
            resp.encoding = resp.apparent_encoding if resp.encoding in (None, "ISO-8859-1") else resp.encoding
            for n in self._extract_page(final, resp.text):
                if n not in seen:
                    seen.add(n)
                    queue.append(n)
            time.sleep(self.delay)

        self._download_images()
        self._download_files()

        # Les images de chaque page : on remplace l'URL par le nom de fichier local.
        url_to_file = {r.url: r.file for r in self.result.images if r.file}
        for p in self.result.pages:
            p.images = list(dict.fromkeys(url_to_file[u] for u in p.images if u in url_to_file))

        (self.raw_dir / "crawl.json").write_text(
            json.dumps(asdict(self.result), ensure_ascii=False, indent=2), encoding="utf-8")
        return self.result


def _append_unique(lst: list, value: str) -> None:
    if value and value not in lst:
        lst.append(value)


def crawl(start_url: str, raw_dir: Path, max_pages: int = 40, max_images: int = 150,
          log=print) -> CrawlResult:
    return Crawler(start_url, raw_dir, max_pages=max_pages, max_images=max_images, log=log).run()
