#!/usr/bin/env python3
"""
Somfy Analyse - Lokaler Proxy-Server
Einmalig starten: python somfy_server.py
Dann das HTML-Tool im Browser öffnen - fertig.
"""

import http.server
import urllib.request
import urllib.error
import urllib.parse
import json
import re
import sys

try:
    from bs4 import BeautifulSoup
    USE_BS4 = True
except ImportError:
    USE_BS4 = False

PORT = 7723

def fetch_website(url):
    if not url.startswith('http'):
        url = 'https://' + url
    headers = {
        'User-Agent': 'Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/120.0.0.0 Safari/537.36',
        'Accept': 'text/html,application/xhtml+xml,application/xml;q=0.9,*/*;q=0.8',
        'Accept-Language': 'de-DE,de;q=0.9,en;q=0.8',
    }
    req = urllib.request.Request(url, headers=headers)
    try:
        with urllib.request.urlopen(req, timeout=10) as resp:
            raw = resp.read()
            encoding = resp.headers.get_content_charset() or 'utf-8'
            html = raw.decode(encoding, errors='replace')
            return extract_text(html)
    except Exception:
        # HTTP fallback
        url_http = url.replace('https://', 'http://', 1)
        req2 = urllib.request.Request(url_http, headers=headers)
        with urllib.request.urlopen(req2, timeout=10) as resp:
            raw = resp.read()
            encoding = resp.headers.get_content_charset() or 'utf-8'
            html = raw.decode(encoding, errors='replace')
            return extract_text(html)

def extract_text(html):
    if USE_BS4:
        soup = BeautifulSoup(html, 'html.parser')

        # Collect img alt texts and src filenames before tags are removed
        img_hints = []
        for img in soup.find_all('img'):
            alt = img.get('alt', '').strip()
            if alt and len(alt) > 2:
                img_hints.append(alt)
            src = img.get('src', '')
            fname = src.rstrip('/').split('/')[-1].rsplit('.', 1)[0].replace('-', ' ').replace('_', ' ')
            if fname and len(fname) > 3:
                img_hints.append(fname)

        # Collect meta keywords/description before tags are removed
        meta_hints = []
        for meta in soup.find_all('meta'):
            name = (meta.get('name') or meta.get('property') or '').lower()
            if name in ('keywords', 'description', 'og:description'):
                content = (meta.get('content') or '').strip()
                if content:
                    meta_hints.append(content)

        for tag in soup(['script','style','nav','footer','header','noscript','meta','link']):
            tag.decompose()
        text = soup.get_text(separator='\n')
    else:
        # Regex fallback: extract hints before stripping tags
        img_hints = re.findall(r'<img[^>]+alt=["\']([^"\']{3,})["\']', html, re.IGNORECASE)
        meta_hints = re.findall(
            r'<meta[^>]+(?:name|property)=["\'](?:keywords|description|og:description)["\'][^>]+content=["\']([^"\']+)["\']|'
            r'<meta[^>]+content=["\']([^"\']+)["\'][^>]+(?:name|property)=["\'](?:keywords|description|og:description)["\']',
            html, re.IGNORECASE
        )
        meta_hints = [m[0] or m[1] for m in meta_hints if m[0] or m[1]]
        text = re.sub(r'<script[\s\S]*?</script>', '', html, flags=re.IGNORECASE)
        text = re.sub(r'<style[\s\S]*?</style>', '', text, flags=re.IGNORECASE)
        text = re.sub(r'<[^>]+>', ' ', text)
        text = re.sub(r'&[a-zA-Z]+;', ' ', text)

    # Deduplicate and build prefix block
    prefix_parts = []
    if meta_hints:
        prefix_parts.append('Meta: ' + ' | '.join(meta_hints))
    if img_hints:
        unique_hints = list(dict.fromkeys(h.strip() for h in img_hints if h.strip()))
        prefix_parts.append('Bilder/Logos: ' + ', '.join(unique_hints))
    if prefix_parts:
        text = '\n'.join(prefix_parts) + '\n\n' + text

    text = re.sub(r'[ \t]{3,}', ' ', text)
    text = re.sub(r'\n{4,}', '\n\n', text)
    return text.strip()[:5000]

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
            text = fetch_website(url)
            print(f"  ✓ {len(text)} Zeichen extrahiert")
            self._json({'text': text, 'ok': True})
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
    print(f"\n  ✓ Server läuft auf http://localhost:{PORT}")
    print(f"  ✓ Jetzt das HTML-Tool im Browser öffnen")
    print(f"\n  Mit Strg+C beenden\n")
    server = http.server.HTTPServer(('localhost', PORT), Handler)
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        print("\n\n  Server gestoppt.")
        sys.exit(0)
