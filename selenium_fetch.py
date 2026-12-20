# -*- coding: utf-8 -*-
# selenium_fetch.py — fetch Shopify checkout via headless Chromium
import time

def fetch_checkout_html(url, user_agent="", wait_seconds=8):
    """Open checkout URL with headless Chromium, wait for JS hydration, return HTML."""
    try:
        from selenium import webdriver
        from selenium.webdriver.chrome.options import Options as ChromeOptions
    except ImportError:
        return ""
    try:
        opts = ChromeOptions()
        for a in ("--headless=new","--no-sandbox","--disable-dev-shm-usage","--disable-gpu",
                  "--disable-software-rasterizer","--window-size=1920,1080"):
            opts.add_argument(a)
        opts.binary_location = "/usr/bin/chromium-browser"
        if user_agent:
            opts.add_argument(f"--user-agent={user_agent}")
        d = webdriver.Chrome(options=opts)
        d.set_page_load_timeout(30)
        d.get(url)
        time.sleep(wait_seconds)
        for _ in range(10):
            try:
                src = d.page_source
                if "paymentMethodIdentifier" in src or "sessionToken" in src:
                    break
            except Exception:
                pass
            time.sleep(1)
        html = d.page_source
        d.quit()
        return html
    except Exception as e:
        print(f"[selenium_fetch] err: {e}", flush=True)
        return ""
