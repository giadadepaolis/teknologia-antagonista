import json
import random
import re
from pathlib import Path
from urllib.parse import parse_qs, quote, urlparse, urlunparse

import requests
from bs4 import BeautifulSoup

BASE_DIR = Path(__file__).resolve().parent.parent
DATA_DIR = BASE_DIR / "data"
CACHE_FILE = DATA_DIR / ".metadata_cache.json"

HEADERS = {
    "User-Agent": (
        "Mozilla/5.0 (Windows NT 10.0; Win64; x64) "
        "AppleWebKit/537.36 (KHTML, like Gecko) "
        "Chrome/124.0.0.0 Safari/537.36"
    )
}


def _read_json(path: Path, default):
    if not path.exists():
        return default
    try:
        with path.open("r", encoding="utf-8") as f:
            return json.load(f)
    except (json.JSONDecodeError, OSError):
        return default


def _write_json(path: Path, data) -> None:
    try:
        path.parent.mkdir(parents=True, exist_ok=True)
        with path.open("w", encoding="utf-8") as f:
            json.dump(data, f, ensure_ascii=False, indent=2)
    except OSError:
        pass


def _clean_url(url: str) -> str:
    """Normalizza i link di SoundCloud, Spotify e YouTube rimuovendo parametri superflui."""
    parsed = urlparse(url.strip())
    host = parsed.netloc.lower().replace("www.", "")

    if "soundcloud.com" in host:
        return urlunparse((parsed.scheme or "https", parsed.netloc, parsed.path, "", "", ""))

    if "open.spotify.com" in host:
        clean_path = re.sub(r"^/intl-[a-z]{2}(-[A-Z]{2})?/", "/", parsed.path)
        return urlunparse(("https", "open.spotify.com", clean_path, "", "", ""))

    if "youtu.be" in host:
        video_id = parsed.path.lstrip("/").split("/")[0]
        if video_id:
            return f"https://www.youtube.com/watch?v={video_id}"

    if "youtube.com" in host:
        qs = parse_qs(parsed.query)
        if "v" in qs and qs["v"]:
            return f"https://www.youtube.com/watch?v={qs['v'][0]}"
        shorts_match = re.match(r"^/(?:shorts|embed|live)/([^/?]+)", parsed.path)
        if shorts_match:
            return f"https://www.youtube.com/watch?v={shorts_match.group(1)}"

    return url.strip()


def _extract_year_from_page(url: str) -> str:
    """Tenta di ricavare l'anno di pubblicazione dai meta tag della pagina."""
    try:
        resp = requests.get(url, headers=HEADERS, timeout=6)
        if not resp.ok:
            return ""
        soup = BeautifulSoup(resp.text, "html.parser")
        for attr in ("music:release_date", "article:published_time", "og:updated_time", "datePublished"):
            tag = (
                soup.find("meta", property=attr)
                or soup.find("meta", attrs={"name": attr})
                or soup.find("meta", itemprop=attr)
            )
            if tag and tag.get("content"):
                match = re.search(r"\b(19\d{2}|20\d{2})\b", tag["content"])
                if match:
                    return match.group(1)
    except Exception:
        pass
    return ""


def _fetch_opengraph_metadata(url: str) -> dict:
    """Estrae titolo, descrizione, immagine e nome sito da qualsiasi pagina web."""
    domain = urlparse(url).netloc.replace("www.", "")
    result = {
        "title": url,
        "summary": "",
        "image": "",
        "source": domain,
    }
    try:
        resp = requests.get(url, headers=HEADERS, timeout=8)
        if not resp.ok:
            return result
        soup = BeautifulSoup(resp.text, "html.parser")

        def og_content(prop: str) -> str:
            tag = soup.find("meta", property=prop) or soup.find("meta", attrs={"name": prop})
            return tag["content"].strip() if tag and tag.get("content") else ""

        title = og_content("og:title") or (
            soup.title.string.strip() if soup.title and soup.title.string else ""
        )
        summary = og_content("og:description") or og_content("description")
        image = og_content("og:image")
        site_name = og_content("og:site_name") or domain

        if title:
            result["title"] = title
        result["summary"] = summary
        result["image"] = image
        result["source"] = site_name
    except Exception:
        pass

    return result


def _fetch_music_metadata(url: str) -> dict:
    """Ricava titolo, artista, anno, cover ed embed da SoundCloud, Spotify o YouTube."""
    clean_url = _clean_url(url)
    host = urlparse(clean_url).netloc.lower().replace("www.", "")

    oembed_endpoints = {
        "soundcloud.com": (
            f"https://soundcloud.com/oembed?format=json&url={quote(clean_url, safe='')}",
            "SoundCloud",
        ),
        "open.spotify.com": (
            f"https://open.spotify.com/oembed?url={quote(clean_url, safe='')}",
            "Spotify",
        ),
        "youtube.com": (
            f"https://www.youtube.com/oembed?format=json&url={quote(clean_url, safe='')}",
            "YouTube",
        ),
    }

    for domain_key, (endpoint, label) in oembed_endpoints.items():
        if domain_key in host:
            try:
                resp = requests.get(endpoint, headers=HEADERS, timeout=8)
                if resp.ok:
                    data = resp.json()
                    year = ""
                    raw_date = str(data.get("upload_date") or data.get("release_date") or "")
                    year_match = re.search(r"\b(19\d{2}|20\d{2})\b", raw_date)
                    if year_match:
                        year = year_match.group(1)
                    else:
                        year = _extract_year_from_page(clean_url)

                    return {
                        "title": data.get("title") or f"Traccia {label}",
                        "artist": data.get("author_name") or "",
                        "year": year,
                        "cover": data.get("thumbnail_url") or "",
                        "embed_html": data.get("html") or "",
                        "source": label,
                    }
            except Exception:
                pass

    og = _fetch_opengraph_metadata(clean_url)
    return {
        "title": og.get("title") or clean_url,
        "artist": og.get("source") or "",
        "year": _extract_year_from_page(clean_url),
        "cover": og.get("image") or "",
        "embed_html": "",
        "source": og.get("source") or "Musica",
    }


def _get_cached_or_fetch(kind: str, url: str) -> dict:
    cache = _read_json(CACHE_FILE, {})
    normalized_url = _clean_url(url) if kind == "music" else url.strip()
    cache_key = f"{kind}:{normalized_url}"

    if cache_key in cache:
        return cache[cache_key]

    meta = (
        _fetch_music_metadata(normalized_url)
        if kind == "music"
        else _fetch_opengraph_metadata(normalized_url)
    )
    cache[cache_key] = meta
    _write_json(CACHE_FILE, cache)
    return meta


def get_music_items() -> list[dict]:
    raw = _read_json(DATA_DIR / "music.json", [])
    items = []
    for entry in raw:
        url = entry.get("url", "").strip()
        if not url:
            continue
        meta = _get_cached_or_fetch("music", url)
        items.append({
            "id": entry.get("id", ""),
            "section": "Musica",
            "section_slug": "/musica",
            "url": url,
            "title": entry.get("title") or meta["title"],
            "artist": entry.get("artist") or meta["artist"],
            "year": str(entry.get("year") or meta.get("year", "")),
            "cover": entry.get("cover") or meta["cover"],
            "embed_html": meta.get("embed_html", ""),
            "source": meta.get("source", "Musica"),
        })
    return items


def get_article_items() -> list[dict]:
    raw = _read_json(DATA_DIR / "articles.json", [])
    items = []
    for entry in raw:
        url = entry.get("url", "").strip()
        if not url:
            continue
        meta = _get_cached_or_fetch("article", url)
        items.append({
            "id": entry.get("id", ""),
            "section": "Articoli",
            "section_slug": "/articoli",
            "url": url,
            "title": entry.get("title") or meta["title"],
            "summary": entry.get("summary") or meta["summary"],
            "image": entry.get("image") or meta["image"],
            "source": entry.get("source") or meta["source"],
        })
    return items


def get_photo_items() -> list[dict]:
    raw = _read_json(DATA_DIR / "photos.json", [])
    items = []
    for entry in raw:
        image = entry.get("image", "").strip()
        if not image:
            continue
        items.append({
            "id": entry.get("id", ""),
            "section": "Foto",
            "section_slug": "/foto",
            "title": entry.get("title", "Senza titolo"),
            "image": image,
            "info": entry.get("info", ""),
        })
    return items


def get_random_home_cards(limit: int = 6) -> list[dict]:
    pool = get_music_items() + get_article_items() + get_photo_items()
    random.shuffle(pool)
    return pool[:limit]