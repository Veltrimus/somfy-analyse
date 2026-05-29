#!/usr/bin/env python3
"""
Somfy Analyse - Lokaler Proxy-Server
Einmalig starten: python somfy_server.py
Dann das HTML-Tool im Browser öffnen - fertig.

Optionale Abhängigkeiten:
  pip install beautifulsoup4   → bessere Textextraktion
  pip install playwright && playwright install chromium  → Screenshot-Analyse
"""

import http.server
import urllib.request
import urllib.parse
import json
import re
import sys
import base64

try:
    from bs4 import BeautifulSoup
    USE_BS4 = True
except ImportError:
    USE_BS4 = False

try:
    from playwright.sync_api import sync_playwright
    USE_PLAYWRIGHT = True
except ImportError:
    USE_PLAYWRIGHT = False

PORT = 7723

# Unterseiten-Keywords: Pfade die Marken/Partner-Infos enthalten
SUBPAGE_KEYWORDS = [
    'partner', 'marken', 'hersteller', 'produkte', 'sortiment',
    'referenz', 'lieferant', 'fabrikat', 'brand', 'brands',
    'products', 'manufacturer', 'leistung', 'service'
]

MAX_SUBPAGES = 3
TEXT_PER_PAGE = 2500   # Zeichen pro Seite → gesamt max ~10.000

HEADERS = {
    'User-Agent': 'Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/120.0.0.0 Safari/537.36',
    'Accept': 'text/html,application/xhtml+xml,application/xml;q=0.9,*/*;q=0.8',
    'Accept-Language': 'de-DE,de;q=0.9,en;q=0.8',
}


def http_get(url, timeout=10):
    """Fetch raw HTML with https→http fallback."""
    if not url.startswith('http'):
        url = 'https://' + url
    req = urllib.request.Request(url, headers=HEADERS)
    try:
        with urllib.request.urlopen(req, timeout=timeout) as r:
            raw = r.read()
            enc = r.headers.get_content_charset() or 'utf-8'
            return raw.decode(enc, errors='replace')
    except Exception:
        url_http = url.replace('https://', 'http://', 1)
        req2 = urllib.request.Request(url_http, headers=HEADERS)
        with urllib.request.urlopen(req2, timeout=timeout) as r:
            raw = r.read()
            enc = r.headers.get_content_charset() or 'utf-8'
            return raw.decode(enc, errors='replace')


def extract_internal_links(html, base_url):
    """Return up to MAX_SUBPAGES internal links whose path matches SUBPAGE_KEYWORDS."""
    base = urllib.parse.urlparse(base_url)
    base_origin = f"{base.scheme}://{base.netloc}"
    hrefs = re.findall(r'<a[^>]+href=["\']([^"\'#?][^"\']*)["\']', html, re.IGNORECASE)
    seen = set()
    results = []
    for href in hrefs:
        full = urllib.parse.urljoin(base_url, href)
        parsed = urllib.parse.urlparse(full)
        if parsed.netloc != base.netloc:
            continue
        path = parsed.path.lower()
        if full in seen or full == base_url:
            continue
        if any(kw in path for kw in SUBPAGE_KEYWORDS):
            seen.add(full)
            results.append(full)
        if len(results) >= MAX_SUBPAGES:
            break
    return results


def extract_text(html, char_limit=TEXT_PER_PAGE):
    """Extract visible text plus img-alt and meta hints from raw HTML."""
    if USE_BS4:
        soup = BeautifulSoup(html, 'html.parser')

        img_hints = []
        for img in soup.find_all('img'):
            alt = (img.get('alt') or '').strip()
            if alt and len(alt) > 2:
                img_hints.append(alt)
            src = img.get('src', '')
            fname = src.rstrip('/').split('/')[-1].rsplit('.', 1)[0].replace('-', ' ').replace('_', ' ')
            if fname and len(fname) > 3:
                img_hints.append(fname)

        meta_hints = []
        for meta in soup.find_all('meta'):
            name = (meta.get('name') or meta.get('property') or '').lower()
            if name in ('keywords', 'description', 'og:description'):
                content = (meta.get('content') or '').strip()
                if content:
                    meta_hints.append(content)

        for tag in soup(['script', 'style', 'nav', 'footer', 'header', 'noscript', 'meta', 'link']):
            tag.decompose()
        text = soup.get_text(separator='\n')
    else:
        img_hints = re.findall(r'<img[^>]+alt=["\']([^"\']{3,})["\']', html, re.IGNORECASE)
        raw_meta = re.findall(
            r'<meta[^>]+(?:name|property)=["\'](?:keywords|description|og:description)["\'][^>]+content=["\']([^"\']+)["\']|'
            r'<meta[^>]+content=["\']([^"\']+)["\'][^>]+(?:name|property)=["\'](?:keywords|description|og:description)["\']',
            html, re.IGNORECASE
        )
        meta_hints = [m[0] or m[1] for m in raw_meta if m[0] or m[1]]
        text = re.sub(r'<script[\s\S]*?</script>', '', html, flags=re.IGNORECASE)
        text = re.sub(r'<style[\s\S]*?</style>', '', text, flags=re.IGNORECASE)
        text = re.sub(r'<[^>]+>', ' ', text)
        text = re.sub(r'&[a-zA-Z]+;', ' ', text)

    prefix_parts = []
    if meta_hints:
        prefix_parts.append('Meta: ' + ' | '.join(meta_hints))
    if img_hints:
        unique = list(dict.fromkeys(h.strip() for h in img_hints if h.strip()))
        prefix_parts.append('Bilder/Logos: ' + ', '.join(unique))
    if prefix_parts:
        text = '\n'.join(prefix_parts) + '\n\n' + text

    text = re.sub(r'[ \t]{3,}', ' ', text)
    text = re.sub(r'\n{4,}', '\n\n', text)
    return text.strip()[:char_limit]


def fetch_website(url):
    """
    Fetch main page + relevant subpages, return combined text and metadata.
    Returns dict: {text, pages_read, screenshot_b64 (optional)}
    """
    if not url.startswith('http'):
        url = 'https://' + url

    pages_read = []
    sections = []

    # --- Screenshot via Playwright (optional) ---
    screenshot_b64 = None
    if USE_PLAYWRIGHT:
        try:
            with sync_playwright() as p:
                browser = p.chromium.launch(headless=True)
                page = browser.new_page(viewport={'width': 1280, 'height': 800})
                page.goto(url, timeout=15000, wait_until='domcontentloaded')
                page.wait_for_timeout(1500)
                png = page.screenshot(full_page=False)
                screenshot_b64 = base64.b64encode(png).decode()
                main_html = page.content()
                browser.close()
            text = extract_text(main_html)
            pages_read.append(url)
            sections.append(f"=== Startseite: {url} ===\n{text}")
        except Exception as e:
            print(f"  ⚠ Playwright-Fehler: {e} — Fallback auf HTTP")
            screenshot_b64 = None

    # --- HTTP-Fetch (Hauptseite) ---
    if not pages_read:
        main_html = http_get(url)
        text = extract_text(main_html)
        pages_read.append(url)
        sections.append(f"=== Startseite: {url} ===\n{text}")

    # --- Unterseiten crawlen ---
    subpage_urls = extract_internal_links(main_html, url)
    print(f"  → Unterseiten gefunden: {subpage_urls or '–'}")

    for sub_url in subpage_urls:
        try:
            sub_html = http_get(sub_url, timeout=8)
            sub_text = extract_text(sub_html)
            path = urllib.parse.urlparse(sub_url).path.rstrip('/')
            sections.append(f"=== Unterseite: {path} ===\n{sub_text}")
            pages_read.append(sub_url)
            print(f"  ✓ Unterseite gelesen: {path} ({len(sub_text)} Z.)")
        except Exception as e:
            print(f"  ✗ Unterseite übersprungen ({sub_url}): {e}")

    combined = '\n\n'.join(sections)
    return {
        'text': combined,
        'pages_read': pages_read,
        'screenshot_b64': screenshot_b64,
        'ok': True
    }


class Handler(http.server.BaseHTTPRequestHandler):
    def log_message(self, format, *args):
        print(f"  → {args[0]} {args[1]}")

    def do_OPTIONS(self):
        self.send_response(200)
        self._cors()
        self.end_headers()

    def do_GET(self):
        parsed = urllib.parse.urlparse(self.path)
        params = urllib.parse.parse_qs(parsed.query)

        if parsed.path != '/fetch':
            self.send_response(404)
            self._cors()
            self.end_headers()
            return

        url = params.get('url', [''])[0]
        if not url:
            self._json({'error': 'Kein URL angegeben'}, 400)
            return

        print(f"\n  Fetche: {url}")
        try:
            result = fetch_website(url)
            print(f"  ✓ {len(result['text'])} Zeichen aus {len(result['pages_read'])} Seite(n)")
            self._json(result)
        except Exception as e:
            print(f"  ✗ Fehler: {e}")
            self._json({'error': str(e), 'ok': False})

    def _cors(self):
        self.send_header('Access-Control-Allow-Origin', '*')
        self.send_header('Access-Control-Allow-Methods', 'GET, OPTIONS')
        self.send_header('Access-Control-Allow-Headers', '*')

    def _json(self, data, code=200):
        body = json.dumps(data, ensure_ascii=False).encode('utf-8')
        self.send_response(code)
        self._cors()
        self.send_header('Content-Type', 'application/json; charset=utf-8')
        self.send_header('Content-Length', len(body))
        self.end_headers()
        self.wfile.write(body)


if __name__ == '__main__':
    print("=" * 50)
    print("  Somfy Analyse - Proxy-Server")
    print("=" * 50)
    print(f"\n  ✓ BeautifulSoup: {'aktiv' if USE_BS4 else 'nicht installiert (pip install beautifulsoup4)'}")
    print(f"  ✓ Playwright:    {'aktiv — Screenshots aktiviert' if USE_PLAYWRIGHT else 'nicht installiert (pip install playwright && playwright install chromium)'}")
    print(f"  ✓ Server läuft auf http://localhost:{PORT}")
    print(f"  ✓ Jetzt das HTML-Tool im Browser öffnen")
    print(f"\n  Mit Strg+C beenden\n")
    server = http.server.HTTPServer(('localhost', PORT), Handler)
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        print("\n\n  Server gestoppt.")
        sys.exit(0)
