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
SHOP_URL = "https://dodoeng.github.io/ksa-pc-deals/"

MIN_SAR = 4500
MAX_SAR = 6200

STORES = [
    {
        "store": "PCD",
        "url": "https://pcd.com.sa/en/product-category/professional-pcs?min_price=4500&max_price=6200",
        "use_browser": True,
    },
    {
        "store": "Amazon.sa",
        "url": "https://www.amazon.sa/s?k=PC+Prebuilt",
        "use_browser": True,
    },
]

HEADERS = {
    "User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/126.0.0.0 Safari/537.36",
    "Accept-Language": "en-US,en;q=0.9,ar;q=0.8",
}

def fetch_html(url, use_browser=False):
    if not use_browser:
        r = requests.get(url, headers=HEADERS, timeout=25)
        return r.text
    html = ""
    for attempt in range(2):
        with sync_playwright() as p:
            browser = p.chromium.launch(
                headless=True,
                args=["--disable-blink-features=AutomationControlled", "--no-sandbox"],
            )
            context = browser.new_context(
                user_agent=HEADERS["User-Agent"],
                viewport={"width": 1366, "height": 900},
                locale="en-US",
            )
            page = context.new_page()
            page.goto(url, wait_until="domcontentloaded", timeout=45000)
            page.wait_for_timeout(5000)
            page.mouse.wheel(0, 2200)
            page.wait_for_timeout(2000)
            html = page.content()
            browser.close()
            if "Robot Check" not in html and len(html) > 20000:
                return html
    return html

def parse_price(text):
    if not text:
        return None
    cleaned_models = re.sub(
        r"(?:RTX|GTX|RX|i5|i7|i9|Ryzen\s*\d|DDR\d|SSD|RAM|GB|TB|W)\s*\d{3,4}",
        "",
        text,
        flags=re.IGNORECASE,
    )
    cleaned = cleaned_models.replace(",", "").replace(" ", "")
    matches = re.findall(r"\d+(?:\.\d+)?", cleaned)
    valid = [float(m) for m in matches if 1500 <= float(m) <= 25000]
    return min(valid) if valid else None

def extract_products(store_name, base_url, html):
    soup = BeautifulSoup(html, "html.parser")
    found = []
    seen_titles = set()

    if store_name == "Amazon.sa":
        for card in soup.select("[data-component-type='s-search-result']"):
            title_el = card.select_one("h2")
            price_el = card.select_one(".a-price .a-offscreen")
            link_el = card.select_one("h2 a[href], a.a-link-normal[href*='/dp/']")
            if not (title_el and price_el and link_el):
                continue
            price = parse_price(price_el.get_text())
            if not price or not (MIN_SAR <= price <= MAX_SAR):
                continue
            href = link_el["href"]
            if href.startswith("/"):
                href = "https://www.amazon.sa" + href.split("?")[0]
            title = re.sub(r"\s+", " ", title_el.get_text(" ", strip=True))
            if title in seen_titles:
                continue
            seen_titles.add(title)
            found.append({
                "id": f"{store_name}::{title[:60]}",
                "store": store_name,
                "title": title,
                "price": price,
                "url": href,
            })
        return found

    # PCD: Every PC card has an <h2> title inside a card container with "tax included"
    for h2 in soup.find_all(["h2", "h3"]):
        title = re.sub(r"\s+", " ", h2.get_text(" ", strip=True))
        if len(title) < 12 or title in seen_titles:
            continue

        card = h2.parent
        price = None
        href = base_url
        for _ in range(5):
            if not card or len(card.find_all(["h2", "h3"])) > 1:
                break
            p = parse_price(card.get_text(" ", strip=True))
            if p:
                price = p
                link = card.find("a", href=True)
                if link:
                    href = link["href"]
                    if href.startswith("/"):
                        href = "https://pcd.com.sa" + href
                break
            card = card.parent

        if not price or not (MIN_SAR <= price <= MAX_SAR):
            continue

        seen_titles.add(title)
        found.append({
            "id": f"PCD::{title[:60]}",
            "store": "PCD",
            "title": title,
            "price": price,
            "url": href,
        })

    return found

def send_telegram(msg):
    url = "https://" + "api.telegram.org/bot" + BOT_TOKEN + "/sendMessage"
    requests.post(
        url,
        json={"chat_id": CHAT_ID, "text": msg, "parse_mode": "HTML", "disable_web_page_preview": True},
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
            print(f"{store}: found {len(products)} builds in budget")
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

    for pid, item in old_items.items():
        if pid not in new_items and store_counts.get(item["store"], 0) == 0:
            new_items[pid] = item

    riyadh_now = datetime.now(timezone(timedelta(hours=3))).strftime("%Y-%m-%d %I:%M %p KSA")
    output = {"updated_at": riyadh_now, "items": new_items}

    with open(DATA_FILE, "w", encoding="utf-8") as f:
        json.dump(output, f, indent=2, ensure_ascii=False)

    summary = [f"🖥 <b>Daily KSA Pre-Built Report (5k–6k SAR)</b>\n🕒 {riyadh_now}\n"]
    for st, count in store_counts.items():
        summary.append(f"• <b>{st}:</b> {count} builds in budget")
    summary.append(f"\n📱 <a href='{SHOP_URL}'>Open Your Shop App to Browse Specs & Compare →</a>")
    send_telegram("\n".join(summary))

    if highlights:
        alert_msg = "🔥 <b>Price Drops & New Builds in Budget!</b>\n\n" + "\n".join(highlights[:12])
        send_telegram(alert_msg)

if __name__ == "__main__":
    main()
