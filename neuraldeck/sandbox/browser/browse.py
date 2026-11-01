"""One browser visit, from a JSON spec on stdin to a JSON result on stdout.

Run inside the neuraldeck-browser container by the deck's browse tool. The
spec: url, steps, screenshot, full_page, wait_ms, width, height, text,
max_text, selector, mobile. Every request the page makes goes through a
guard that refuses anything but http(s) to a public address.
"""

import base64
import ipaddress
import json
import re
import socket
import sys
from urllib.parse import urlsplit

from playwright.sync_api import Error as PWError, TimeoutError as PWTimeout, sync_playwright

STEP_TIMEOUT = 15000
_dns: dict = {}


def _private(ip: str) -> bool:
    a = ipaddress.ip_address(ip)
    return a.is_private or a.is_loopback or a.is_link_local or a.is_reserved or a.is_multicast or a.is_unspecified


def allowed(url: str) -> bool:
    u = urlsplit(url)
    if u.scheme not in ("http", "https") or not u.hostname:
        return False
    host = u.hostname.lower()
    if host in ("localhost",) or host.endswith((".local", ".internal", ".localhost", ".home", ".lan")):
        return False
    if host not in _dns:
        try:
            infos = socket.getaddrinfo(host, u.port or (443 if u.scheme == "https" else 80), proto=socket.IPPROTO_TCP)
            _dns[host] = bool(infos) and not any(_private(i[4][0]) for i in infos)
        except (socket.gaierror, ValueError):
            _dns[host] = False
    return _dns[host]


def guard(route, request):
    if allowed(request.url):
        route.continue_()
    else:
        route.abort("blockedbyclient")


def main():
    spec = json.load(sys.stdin)
    out = {"steps": [], "errors": []}
    with sync_playwright() as pw:
        browser = pw.chromium.launch(headless=True, chromium_sandbox=False,
                                     args=["--disable-dev-shm-usage", "--no-first-run", "--disable-extensions"])
        kw = {"viewport": {"width": spec["width"], "height": spec["height"]}, "ignore_https_errors": False,
              "java_script_enabled": True, "locale": "en-US"}
        if spec.get("mobile"):
            kw.update(pw.devices["Pixel 7"])
        ctx = browser.new_context(**kw)
        ctx.set_default_timeout(STEP_TIMEOUT)
        ctx.route("**/*", guard)
        page = ctx.new_page()
        page.on("dialog", lambda d: d.dismiss())

        def goto(url):
            if not allowed(url):
                raise PWError(f"{url} is not a public http(s) address")
            page.goto(url, wait_until="domcontentloaded", timeout=30000)
            try:
                page.wait_for_load_state("load", timeout=10000)
            except PWTimeout:
                pass

        try:
            if spec.get("url"):
                goto(spec["url"])
        except (PWError, PWTimeout) as e:
            print(json.dumps({"fatal": f"could not open {spec.get('url')}: {str(e).splitlines()[0][:300]}"}))
            return
        for i, s in enumerate(spec.get("steps") or []):
            a = s.get("action")
            sel, text, key = s.get("selector"), s.get("text"), s.get("key")
            ms = s.get("ms")
            try:
                if a == "goto":
                    goto(s.get("url") or "")
                elif a == "click":
                    page.click(sel)
                elif a == "fill":
                    page.fill(sel, text or "")
                elif a == "type":
                    page.type(sel, text or "", delay=20)
                elif a == "press":
                    (page.locator(sel) if sel else page.keyboard).press(key or text or "Enter")
                elif a == "select":
                    page.select_option(sel, s.get("value") or text)
                elif a == "check":
                    page.check(sel)
                elif a == "uncheck":
                    page.uncheck(sel)
                elif a == "hover":
                    page.hover(sel)
                elif a == "wait":
                    if sel:
                        page.wait_for_selector(sel, timeout=min(int(ms or STEP_TIMEOUT), 30000))
                    else:
                        page.wait_for_timeout(min(int(ms or 1000), 15000))
                elif a == "scroll":
                    if (text or "").lower() == "top":
                        page.evaluate("window.scrollTo(0, 0)")
                    elif (text or "").lower() == "bottom" or not ms:
                        page.evaluate("window.scrollTo(0, document.body.scrollHeight)")
                    else:
                        page.evaluate(f"window.scrollBy(0, {int(ms)})")
                    page.wait_for_timeout(300)
                elif a == "eval":
                    r = page.evaluate(text or "null")
                    out["steps"].append({"step": i, "action": a, "result": json.loads(json.dumps(r, default=str))[:5000]
                                         if isinstance(r, str) else r})
                    continue
                elif a == "back":
                    page.go_back(wait_until="domcontentloaded")
                try:
                    page.wait_for_load_state("domcontentloaded", timeout=5000)
                except PWTimeout:
                    pass
                out["steps"].append({"step": i, "action": a, "ok": True})
            except (PWError, PWTimeout) as e:
                msg = str(e).splitlines()[0][:300]
                out["steps"].append({"step": i, "action": a, "ok": False, "error": msg})
                out["errors"].append(f"step {i} ({a}): {msg}")
                break
        if spec.get("wait_ms"):
            page.wait_for_timeout(spec["wait_ms"])
        out["url"] = page.url
        try:
            out["title"] = page.title()
        except PWError:
            out["title"] = ""
        if spec.get("text", True):
            try:
                if spec.get("selector"):
                    t = page.locator(spec["selector"]).first.inner_text(timeout=5000)
                else:
                    t = page.evaluate("document.body ? document.body.innerText : ''")
            except (PWError, PWTimeout) as e:
                t = ""
                out["errors"].append("text: " + str(e).splitlines()[0][:200])
            t = re.sub(r"[ \t\xa0]+", " ", t)
            t = re.sub(r"\n\s*\n+", "\n\n", t).strip()
            out["text_chars"] = len(t)
            out["text"] = t[:spec.get("max_text", 15000)] + ("\n…[cut]" if len(t) > spec.get("max_text", 15000) else "")
            try:
                links = page.evaluate("""() => [...document.querySelectorAll('a[href]')].slice(0, 400)
                    .map(a => [a.innerText.trim().replace(/\\s+/g, ' ').slice(0, 80), a.href])
                    .filter(([t, h]) => h.startsWith('http'))""")
                seen, uniq = set(), []
                for t_, h in links:
                    if h not in seen:
                        seen.add(h)
                        uniq.append({"text": t_, "href": h})
                out["links"] = uniq[:60]
                out["link_count"] = len(uniq)
            except PWError:
                pass
            try:
                out["forms"] = page.evaluate("""() => [...document.querySelectorAll('input, textarea, select, button')].slice(0, 40)
                    .map(e => ({tag: e.tagName.toLowerCase(), type: e.type || null, name: e.name || null, id: e.id || null,
                                placeholder: e.placeholder || null, text: (e.innerText || e.value || '').trim().slice(0, 40) || null}))
                    .filter(e => e.name || e.id || e.placeholder || e.tag === 'button')""")
            except PWError:
                pass
        if spec.get("screenshot", True):
            try:
                png = page.screenshot(full_page=bool(spec.get("full_page")), type="png", timeout=15000)
                out["screenshot"] = base64.b64encode(png).decode()
            except (PWError, PWTimeout) as e:
                out["errors"].append("screenshot: " + str(e).splitlines()[0][:200])
        browser.close()
    print(json.dumps(out))


if __name__ == "__main__":
    try:
        main()
    except Exception as e:   # anything else is reported, not a traceback on stderr the deck cannot parse
        print(json.dumps({"fatal": f"{type(e).__name__}: {str(e)[:400]}"}))
