"""Scrape every Bellhaven location from the public website.

How it finds locations
  1. Crawl the home page, the /communities directory and every pagination page.
  2. Collect every link that looks like /communities/<slug>.
  3. Open each detail page for the full address, phone and care offerings.

The home page is crawled on purpose: a community can be linked there without
appearing in the paginated directory. Each location records where it was seen.
"""
import re
from dataclasses import dataclass, field, asdict
from urllib.parse import urljoin, urlparse

import requests
from bs4 import BeautifulSoup

from . import config

DETAIL_PATH = re.compile(r"^/communities/([a-z0-9][a-z0-9\-]*)/?$")
ADDRESS = re.compile(r"(\d+[^,\n]{2,60}),\s*([A-Za-z .'\-]+),\s*([A-Z]{2})\s+(\d{5})(?:-\d{4})?")
PHONE = re.compile(r"\(?\b(\d{3})\)?[\s.\-]?(\d{3})[\s.\-]?(\d{4})\b")
LISTED_COUNT = re.compile(r"(\d+)\s+communities listed", re.I)

# Fallback vocabulary, used only if a detail page has no "Care Offerings" row.
CARE_TYPES = ["Assisted Living", "Memory Support", "Memory Care", "Independent Living",
              "Short-Term Rehabilitation & Nursing", "Skilled Nursing"]


@dataclass
class Location:
    slug: str
    url: str
    name: str = ""
    street: str = ""
    city: str = ""
    state: str = ""
    zip: str = ""
    phone: str = ""
    administrator: str = ""
    care_offerings: list = field(default_factory=list)
    seen_on: list = field(default_factory=list)  # which pages linked to it

    def to_dict(self):
        return asdict(self)


def _get(session, url):
    resp = session.get(url, timeout=30)
    resp.raise_for_status()
    return BeautifulSoup(resp.text, "html.parser")


def crawl_index(session, base_url):
    """Return ({slug: [pages that link to it]}, count the site claims to list)."""
    to_visit = [base_url + "/", base_url + "/communities"]
    visited, found, claimed = set(), {}, None
    while to_visit:
        url = to_visit.pop(0)
        if url in visited:
            continue
        visited.add(url)
        soup = _get(session, url)
        match = LISTED_COUNT.search(soup.get_text(" ", strip=True))
        if match:
            claimed = int(match.group(1))
        for a in soup.find_all("a", href=True):
            link = urljoin(url, a["href"])
            parsed = urlparse(link)
            if parsed.netloc != urlparse(base_url).netloc:
                continue
            detail = DETAIL_PATH.match(parsed.path)
            if detail:
                found.setdefault(detail.group(1), [])
                page = urlparse(url).path + ("?" + urlparse(url).query if urlparse(url).query else "")
                if page not in found[detail.group(1)]:
                    found[detail.group(1)].append(page)
            elif parsed.path.rstrip("/") == "/communities" and "page=" in parsed.query:
                to_visit.append(link)  # pagination
    return found, claimed


def _detail_fields(soup):
    """Detail pages are a definition list: <dt>Address</dt><dd>...</dd>. Return {label: <dd>}."""
    return {dt.get_text(" ", strip=True).lower(): dt.find_next_sibling("dd") for dt in soup.find_all("dt")}


def parse_detail(soup, slug, url):
    loc = Location(slug=slug, url=url)
    h1 = soup.find("h1")
    loc.name = h1.get_text(" ", strip=True) if h1 else slug.replace("-", " ").title()
    fields = _detail_fields(soup)

    if fields.get("address"):
        address_text = fields["address"].get_text(", ", strip=True)  # <br> becomes ", "
    else:  # fallback: search the page body, minus header/footer (the footer has the corporate address)
        for tag in soup.find_all(["nav", "footer", "header", "script", "style"]):
            tag.decompose()
        address_text = soup.get_text(", ", strip=True)
    addr = ADDRESS.search(address_text)
    if addr:
        loc.street, loc.city, loc.state, loc.zip = (g.strip() for g in addr.groups())

    care = fields.get("care offerings")
    if care:
        badges = [b.get_text(" ", strip=True) for b in care.find_all("span")]
        loc.care_offerings = badges or [c.strip() for c in re.split(r"[;,]", care.get_text(" ", strip=True)) if c.strip()]
    else:
        text = soup.get_text(" ", strip=True).lower()
        loc.care_offerings = [c for c in CARE_TYPES if c.lower() in text]

    if fields.get("administrator"):
        loc.administrator = fields["administrator"].get_text(" ", strip=True)
    phone = PHONE.search(fields["phone"].get_text(" ", strip=True) if fields.get("phone") else soup.get_text(" ", strip=True))
    if phone:
        loc.phone = "({}) {}-{}".format(*phone.groups())
    return loc


def scrape(base_url=None):
    """Return (locations, warnings)."""
    base_url = (base_url or config.BASE_URL).rstrip("/")
    session = requests.Session()
    session.headers["User-Agent"] = "bellhaven-sync/1.0 (CRM hygiene bot)"
    found, claimed = crawl_index(session, base_url)
    locations, warnings = [], []
    for slug in sorted(found):
        url = f"{base_url}/communities/{slug}"
        try:
            loc = parse_detail(_get(session, url), slug, url)
        except requests.RequestException as exc:
            warnings.append(f"{slug}: detail page failed ({exc})")
            continue
        loc.seen_on = found[slug]
        if not (loc.street and loc.zip):
            warnings.append(f"{slug}: could not parse a full address")
        if not loc.care_offerings:
            warnings.append(f"{slug}: no care offerings found")
        locations.append(loc)
    in_directory = sum(1 for l in locations if any(p.startswith("/communities") for p in l.seen_on))
    if claimed is not None and claimed != in_directory:
        warnings.append(f"directory claims {claimed} communities but {in_directory} were found in it")
    off_directory = [l.name for l in locations if not any(p.startswith("/communities") for p in l.seen_on)]
    if off_directory:
        warnings.append("linked on the site but missing from the directory: " + ", ".join(off_directory))
    return locations, warnings


if __name__ == "__main__":
    import json
    locs, warns = scrape()
    print(json.dumps([l.to_dict() for l in locs], indent=2))
    print(f"\n{len(locs)} locations", *warns, sep="\n! ")
