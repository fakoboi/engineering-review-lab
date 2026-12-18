"""Bounded, anonymous acquisition from explicitly permitted open sources."""
from collections import Counter
from hashlib import sha256
import io
import json
import re
import time
from urllib.error import HTTPError
from urllib.parse import quote, urlsplit
from urllib.request import HTTPRedirectHandler, Request, build_opener

import pypdf
import review
from research import clean_doi, save

LICENSES = {"cc-by", "cc0", "public-domain", "cc-by-sa"}
MAX_PDF = 64 * 1024 * 1024


class NoRedirect(HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        return None


def download(url, limit):
    with build_opener(NoRedirect).open(Request(url, headers={
            "User-Agent": "EngineeringReviewLab/0.1 (individual open research)"
    }), timeout=20) as stream:
        data = stream.read(limit + 1)
        if len(data) > limit:
            raise ValueError("Size limit exceeded")
        return data


def public_reference(row, allowed):
    for item in row.get("source_ids", "").split(" | "):
        if re.fullmatch(r"https://openalex\.org/W[0-9]+", item):
            return item.split("/")[-1]
    if clean_doi(row["doi"]) in allowed:
        return "https://doi.org/" + quote(clean_doi(row["doi"]), safe="/")
    return None


def lookup(identifier, doi, hosts, get):
    endpoint = "https://api.openalex.org/works/" + identifier + "?select=doi,is_retracted,locations"
    work = json.loads(get(endpoint, 2_000_000))
    if clean_doi(work.get("doi") or "") != doi or work.get("is_retracted") is not False:
        raise ValueError("DOI or retraction status needs review")
    for item in work["locations"]:
        if item.get("is_oa") is not True or item.get("license") not in LICENSES:
            continue
        url = item.get("pdf_url") or ""
        parts = urlsplit(url)
        if (parts.scheme != "https" or parts.netloc not in hosts or parts.username
                or parts.fragment or "\\" in url or any(c.isspace() for c in url)):
            continue
        data = get(url, MAX_PDF)
        if not data.startswith(b"%PDF-"):
            raise ValueError("Expected a PDF")
        reader = pypdf.PdfReader(io.BytesIO(data))
        if reader.is_encrypted or not len(reader.pages):
            raise ValueError("Cannot read PDF")
        from local_review import doi_present
        text = " ".join(page.extract_text() or "" for page in reader.pages[:2])
        if not doi_present(text, doi):
            raise ValueError("Missing exact DOI")
        return data, dict(url=url, license=item["license"], version=item.get("version"))
    raise ValueError("No licensed PDF on permitted hosts")


def fetch(path, limit=5, *, retry=False, get=download):
    """Use public OpenAlex IDs or specifically cleared DOIs. Never copy browser credentials."""
    if not 1 <= limit <= 100:
        raise ValueError("Choose a limit between 1 and 100")
    policy = json.loads((path / "open-access.json").read_bytes())
    hosts = set(policy["permitted_hosts"])
    if not hosts or not all(re.fullmatch(r"[a-z][a-z0-9.-]*\.[a-z]{2,}", h)
                            and ".." not in h and h != "localhost.localdomain" for h in hosts):
        raise ValueError("Configure exact HTTPS domains with automated access permission")
    allowed = {clean_doi(d) for d in policy["public_dois"]}
    rows = review.read_table(path / "reading-list.csv")
    inbox = path / "incoming"
    ledger = path / "acquisition"
    for folder in (inbox, ledger):
        if folder.resolve().parent != path.resolve():
            raise ValueError("Unsafe acquisition path")
        folder.mkdir(exist_ok=True)
    existing = {clean_doi(r["doi"]) for r in rows if r["pdf_path"] or r["stage"] == "read_pending_review"}
    queue = path / "local-review/queue.csv"
    if any(inbox.glob("*.pdf")):
        # A manual deposit may have arrived since the last resume.
        import local_review
        local_review.plan(path)
    if queue.exists():
        existing.update(clean_doi(r["doi"]) for r in review.read_table(queue) if r["pdf_path"])
    counts = Counter()
    seen = set()
    for row in rows:
        doi = clean_doi(row["doi"])
        if (row["stage"] != "retrieve" or not re.fullmatch(r"10\.\d{4,9}/\S+", doi)
                or doi in existing or doi in seen):
            continue
        seen.add(doi)
        identifier = public_reference(row, allowed)
        if not identifier:
            counts["no_public_id"] += 1
            continue
        key = sha256(doi.encode()).hexdigest()
        file = inbox / (key + ".pdf")
        record = ledger / (key + ".json")
        if file.exists() or file.is_symlink() or (record.exists() and not retry):
            counts["skipped"] += 1
            continue
        if counts["lookups"] >= limit:
            break
        if counts["lookups"]:
            time.sleep(1)
        counts["lookups"] += 1
        entry = dict(doi=doi, identifier=identifier, time=time.time(), status="pending")
        stop = False
        try:
            data, info = lookup(identifier, doi, hosts, get)
            with file.open("xb") as out:
                out.write(data)
            entry.update(**info, sha256=sha256(data).hexdigest(), status="inbox")
        except HTTPError as exc:
            entry["error"] = f"HTTP {exc.code}"
            stop = exc.code in (401, 403, 429) or exc.code >= 500
        except (ValueError, OSError, KeyError, TypeError, pypdf.errors.PyPdfError) as exc:
            entry["error"] = str(exc)
        save(record, entry)
        counts[entry["status"]] += 1
        if stop:
            counts["paused"] += 1
            break
    return dict(counts)
