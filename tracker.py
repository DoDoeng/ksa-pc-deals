import json
import os
import re
from datetime import datetime, timezone, timedelta
import requests
from bs4 import BeautifulSoup
from playwright.sync_api import sync_playwright

BOT_TOKEN = os.environ["TELEGRAM_BOT_TOKEN"]
CHAT_ID = os.environ["TELEGRAM_CHAT_ID"]
DATA_FILE = "data.json"

# 4,500 to 6,200 SAR captures your 5k-6k budget + steep discounts into the 4.5k range
MIN_SAR = 4500
MAX_SAR = 6200

# Category / Search URLs for Pre-Built Gaming PCs (verify/paste exact category URLs from each store)
STORES = [
    {
        "store": "PCD",
        "url": "https://pcd.com.sa",
        "use_browser": False,
    },
    {
        "store": "TechTronic",
        "url": "https://techtronic.sa",
        "use_browser": False,
    },
    {
        "store": "Jarir",
        "url": "https://jarir.com",
        "use_browser": True,
    },
    {
        "store": "Amazon.sa",
        "url": "https://amazon.sa",
        "use_browser": True,
    },
    {
        "store": "Noon",
        "url": "https://noon.com",
        "use_browser": True,
    },
]

HEADERS = {
    "User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/125.0.0.0 Safari/537.36",
    "Accept-Language": "en-US,en;q=0.9",
}

def fetch_html(url, use_browser=False):
    if not use_browser:
        r = requests.get(url, headers=HEADERS, timeout=25)
        return r.text
    with sync_playwright() as p:
        browser = p.chromium.launch(headless=True)
        page = browser.new_page(user_agent=HEADERS["User-Agent"])
        page.goto(url, wait_until="domcontentloaded", timeout=45000)
        page.wait_for_timeout(4000)
        html = page.content()
        browser.close()
        return html

def parse_price(text):
    if not text:
        return None
    cleaned = text.replace(",", "").replace(" ", "")
    matches = re.findall(r"\d+(?:\.\d+)?", cleaned)
    for m in matches:
        val = float(m)
        if 1500 <= val <= 25000:
            return val
    return None

def extract_products(store_name, base_url, html):
    soup = BeautifulSoup(html, "html.parser")
    found = []

    # Generic card matching across Salla (PCD/TechTronic), Amazon, Jarir, and Noon
    card_selectors = [
        "custom-salla-product-card",
        ".product-block",
        ".s-product-card-container",
        "[data-component-type='s-search-result']",
        ".product-item",
        "[data-qa='product-name']",
    ]

    cards = []
    for sel in card_selectors:
        cards = soup.select(sel)
        if cards:
            break

    for card in cards:
        text_blob = card.get_text(" ", strip=True)
        price = parse_price(text_blob)
        if not price or not (MIN_SAR <= price <= MAX_SAR):
            continue

        link_el = card.find("a", href=True)
        if not link_el:
            continue
        href = link_el["href"]
        if href.startswith("/"):
            domain = "/".join(base_url.split("/")[:3])
            href = domain + href

        # Extract clean title / specs snippet
        title_el = card.select_one("h2, h3, .product-title, .s-title-instructions-style, [data-qa='product-name']")
        title = title_el.get_text(" ", strip=True) if title_el else text_blob[:110]
        title = re.sub(r"\s+", " ", title).strip()

        if len(title) < 6:
            continue

        item_id = f"{store_name}::{title[:60]}"
        found.append({
            "id": item_id,
            "store": store_name,
            "title": title,
            "price": price,
            "url": href,
        })
    return found

def send_telegram(msg):
    url = f"https://telegram.org9116744168:AAFle0KoaXyFHAI0uoLIebX1MEoTmRFzFqI/sendMessage"
    requests.post(
        url,
        json={"chat_id": 5402754591, "text": msg, "parse_mode": "HTML", "disable_web_page_preview": True},
        timeout=15,
    )

def main():
    old_data = json.load(open(DATA_FILE, encoding="utf-8")) if os.path.exists(DATA_FILE) else {"items": {}}
    old_items = old_data.get("items", {})
    new_items = {}
    highlights = []
    store_counts = {}

    for s in STORES:
        store = s["store"]
        try:
            html = fetch_html(s["url"], s["use_browser"])
            products = extract_products(store, s["url"], html)
        except Exception as e:
            products = []
            print(f"Error on {store}: {e}")

        store_counts[store] = len(products)

        for p in products:
            pid = p["id"]
            prev = old_items.get(pid)
            lowest = prev["lowest_price"] if prev else p["price"]
            prev_price = prev["price"] if prev else None

            status = "tracked"
            if prev is None and old_items:
                status = "new"
                highlights.append(f"🆕 <b>[{store}]</b> {p['title'][:55]} — <b>{p['price']:,.0f} SAR</b> (<a href='{p['url']}'>View</a>)")
            elif prev_price and p["price"] < prev_price:
                diff = prev_price - p["price"]
                status = "drop"
                highlights.append(f"📉 <b>[{store}] -{diff:,.0f} SAR!</b> {p['title'][:50]} → <b>{p['price']:,.0f} SAR</b> (<a href='{p['url']}'>View</a>)")

            new_items[pid] = {
                **p,
                "prev_price": prev_price,
                "lowest_price": min(lowest, p["price"]),
                "status": status,
            }

    # Keep previous items if a store temporarily failed to load
    for pid, item in old_items.items():
        if pid not in new_items and store_counts.get(item["store"], 0) == 0:
            new_items[pid] = item

    riyadh_now = datetime.now(timezone(timedelta(hours=3))).strftime("%Y-%m-%d %I:%M %p KSA")
    output = {"updated_at": riyadh_now, "items": new_items}

    with open(DATA_FILE, "w", encoding="utf-8") as f:
        json.dump(output, f, indent=2, ensure_ascii=False)

    # 1. Daily Summary Message
    summary = [f"🖥 <b>Daily KSA Pre-Built Report (5k–6k SAR)</b>\n🕒 {riyadh_now}\n"]
    for st, count in store_counts.items():
        summary.append(f"• <b>{st}:</b> {count} builds in budget")
    summary.append(f"\n📱 <i>Open your Home Screen Shop App to browse specs & compare!</i>")
    send_telegram("\n".join(summary))

    # 2. Instant Highlight Message if any new build or price drop occurred
    if highlights:
        alert_msg = "🔥 <b>Price Drops & New Builds in Budget!</b>\n\n" + "\n".join(highlights[:12])
        send_telegram(alert_msg)

if __name__ == "__main__":
    main()
