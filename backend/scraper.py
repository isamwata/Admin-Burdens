import time
from datetime import datetime
from urllib.parse import urljoin

import requests
from bs4 import BeautifulSoup


# ---------------------------------------------------------------------------
# HTTP helpers (replaces Selenium — ejustice is a plain CGI site)
# ---------------------------------------------------------------------------

BASE_URL    = "https://www.ejustice.just.fgov.be/cgi"
SEARCH_URL  = BASE_URL + "/rech_res.pl"
HEADERS     = {"Content-Type": "application/x-www-form-urlencoded"}
TODAY       = datetime.today().strftime("%Y-%m-%d")


def _fetch_search_page(url_searchpage: str) -> set:
    """Return the set of valid doc-type option texts from the search form."""
    resp = requests.get(url_searchpage, timeout=15)
    resp.encoding = "iso-8859-1"
    soup = BeautifulSoup(resp.text, "html.parser")
    select = soup.find("select", {"name": "dt"})
    if not select:
        return set()
    return {opt.text.strip() for opt in select.find_all("option") if opt.text.strip()}


def _parse_result_items(soup: BeautifulSoup, doc_type: str) -> list:
    """Extract result items from a parsed results/list page."""
    items = []
    for tag in soup.find_all("div", {"class": "list"}):
        contents = tag.find_all("div", {"class": "list-item--content"})
        buttons  = tag.find_all("div", {"class": "list-item--button"})
        for content, button in zip(contents, buttons):
            anchor   = content.find("a", href=True)
            pub_date = content.find("p", {"class": "list-item--date"})
            if not anchor:
                continue
            href = anchor["href"]
            url  = urljoin(BASE_URL + "/", href)
            items.append({
                "ref_number": button.text.strip(),
                "pub_date":   pub_date.text if pub_date else "",
                "short_text": anchor.text.strip(),
                "url":        url,
                "doc_type":   doc_type,
            })
    return items


# ---------------------------------------------------------------------------
# Main scraper
# ---------------------------------------------------------------------------

def scrape_documents(start_date: datetime, end_date: datetime, doc_types: list,
                     url_searchpage: str, url_detail_page: str,
                     progress_callback=None, max_results: int = None):
    """Scrape ejustice.just.fgov.be for Belgian regulatory documents.

    Uses plain HTTP requests — no browser or ChromeDriver required.
    All document types are scraped without content filtering.

    Returns:
        List of dicts with keys:
          ref_number, pub_date, short_text, url, doc_type,
          long_text, articles, embed (bool)
    """
    valid_types = _fetch_search_page(url_searchpage)
    scraping_result = []

    for doc_type in doc_types:
        if valid_types and doc_type not in valid_types:
            print(f"  [skip] '{doc_type}' not found in site dropdown")
            continue

        type_results = []

        resp = requests.post(
            SEARCH_URL,
            data={
                "dt":       doc_type,
                "pdd":      start_date.strftime("%Y-%m-%d"),
                "pdf":      end_date.strftime("%Y-%m-%d"),
                "language": "nl",
                "sum_date": TODAY,
            },
            headers=HEADERS,
            timeout=30,
        )
        resp.encoding = "iso-8859-1"

        while True:
            soup = BeautifulSoup(resp.text, "html.parser")
            page_items = _parse_result_items(soup, doc_type)
            for item in page_items:
                type_results.append(item)
                if max_results and len(type_results) >= max_results:
                    break

            if max_results and len(type_results) >= max_results:
                break

            next_btn = soup.find("a", {"class": "pagination-button pagination-next"})
            if not next_btn:
                break

            next_url = urljoin(BASE_URL + "/", next_btn["href"])
            resp = requests.get(next_url, timeout=30)
            resp.encoding = "iso-8859-1"

        scraping_result.extend(type_results)

    # Phrases that indicate the page returned an error instead of law text
    _UNAVAILABLE_SIGNALS = [
        "niet beschikbaar in deze taal",
        "pas disponible dans cette langue",
        "not available in this language",
        "beeld van het belgisch staatsblad",
    ]

    def _extract_full_text(url: str) -> str:
        """
        Fetch the detail page and return clean law text.
        If Dutch text is unavailable, retry with French.
        Returns empty string if neither language has text.
        """
        for lang in ("nl", "fr"):
            lang_url = url.replace("language=nl", f"language={lang}") if lang == "fr" else url
            for attempt in range(3):
                try:
                    page = requests.get(lang_url, timeout=30)
                    break
                except Exception as e:
                    if attempt == 2:
                        print(f"  ⚠️  fetch failed after 3 attempts: {e} — {lang_url[:80]}")
                        return ""
                    time.sleep(2 ** attempt)
            page.encoding = "iso-8859-1"
            soup = BeautifulSoup(page.text, "html.parser")
            main = (
                soup.find("main", {"class": "page__inner page__inner--content article-text"})
                or soup.find("main", class_="article-text")
            )
            if not main:
                continue
            paragraphs = [p.get_text(separator=" ", strip=True) for p in main.find_all("p")]
            text = "\n".join(p for p in paragraphs if p)
            if text and not any(sig in text.lower() for sig in _UNAVAILABLE_SIGNALS):
                return text
        return ""

    total = len(scraping_result)
    for i, item in enumerate(scraping_result):
        try:
            full_text = _extract_full_text(item["url"])
            item["long_text"] = full_text
            if full_text.strip():
                item["articles"] = [{"article_num": "full", "text": full_text}]
                item["embed"] = True
            else:
                item["articles"] = []
                item["embed"] = False
        except Exception as e:
            print(f"  ⚠️  error processing {item.get('ref_number')}: {e}")
            item["long_text"] = ""
            item["articles"] = []
            item["embed"] = False

        time.sleep(0.3)  # polite delay to avoid rate limiting

        if progress_callback:
            progress_callback(i + 1, total)

    return scraping_result
