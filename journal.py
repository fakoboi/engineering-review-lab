"""Small journal profiles, HTML and Word-compatible RTF. No network requests."""
from html import escape
import re

import claims
import review
import support
from manuscript import line, structure


def rtf_text(text):
    # RTF \u takes a signed UTF-16 code unit followed by a fallback character.
    data = text.encode("utf-16-le")
    chars = []
    for i in range(0, len(data), 2):
        code = int.from_bytes(data[i:i+2], "little", signed=True)
        if 32 <= code < 127:
            chars.append(("\\" if chr(code) in "\\{}" else "") + chr(code))
        else:
            chars.append(f"\\u{code}?")
    return "".join(chars)


def references(path, draft, style):
    rows = {r["id"]: r["UT"] for r in review.read_table(path/"evidence.csv")}
    records, _ = review.imported(path)
    rows.update({key: row["UT"] for key, (row, _) in support.resolve(path, draft).items()
                 if key.startswith("B")})
    citations = {key: rows[key] for key in claims.MARKER.findall(draft) if key[0] in "EB"}
    order = list(dict.fromkeys(citations.values()))
    if style == "author-year":
        order.sort(key=lambda u: tuple(records[u][k].casefold() for k in ("AU", "PY", "TI")))
    entries, short = [], {}
    for index, uid in enumerate(order, 1):
        record = records[uid]
        authors, year, title, source = (line(record[k]) for k in ("AU", "PY", "TI", "SO"))
        if not re.fullmatch(r"[0-9]{4}", year):
            raise ValueError("Invalid publication year")
        doi = re.sub(r"^(?:https?://(?:dx\.)?doi\.org/|doi:\s*)", "", record["DI"], flags=re.I)
        if doi and not re.fullmatch(r"10\.\d{4,9}/\S+", doi):
            raise ValueError("Invalid DOI")
        suffix = f" https://doi.org/{doi}" if doi else ""
        if style == "numeric":
            short[uid] = f"[{index}]"
            entry = f'[{index}] {authors}, “{title},” {source}, {year}.'
        else:
            name = authors.split(";")[0].split(",")[0].strip()
            if ";" in authors:
                name += " et al."
            label = f"({name}, {year})"
            if label in short.values():
                raise ValueError("Ambiguous author-year label. Use numeric style.")
            short[uid] = label
            entry = f"{authors} ({year}). {title}. {source}."
        entries.append(entry + suffix)
    return {key: short[uid] for key, uid in citations.items()}, entries


def render(path, draft, profile):
    if set(profile) != {"journal", "style", "sections", "max_words", "references", "language"}:
        raise ValueError("Unknown or missing profile fields")
    journal = line(profile["journal"])
    heading = line(profile["references"])
    style = profile["style"]
    language = profile["language"]
    if style not in ("numeric", "author-year") or not re.fullmatch("[a-z]{2}(-[A-Z]{2})?", language):
        raise ValueError("Invalid style or language")
    title, sections = structure(draft)
    if [s for s, _ in sections] != profile["sections"] or heading in profile["sections"]:
        raise ValueError("Journal section order mismatch")
    words = sum(len(claims.MARKER.sub("", p).split()) for _, body in sections for p in body)
    if type(profile["max_words"]) is not int or words > profile["max_words"]:
        raise ValueError("Journal word limit exceeded")
    links, entries = references(path, draft, style)
    def cite(group):
        labels = {links[ref][1:-1] for ref in claims.MARKER.findall(group[0])}
        if style == "numeric":
            return "[" + ", ".join(sorted(labels, key=int)) + "]"
        return "(" + "; ".join(sorted(labels, key=str.casefold)) + ")"

    blocks = [("h1", title)]
    for name, paragraphs in sections:
        blocks.append(("h2", name))
        for para in paragraphs:
            # Internal protocol and flow references stay in the audited master.
            para = re.sub(r"\s*\[\[[MC][1-9]\d*\]\]", "", para).strip()
            rendered = re.sub(r"\[\[[EB][1-9]\d*\]\](?:\s*\[\[[EB][1-9]\d*\]\])*", cite, para)
            blocks.append(("p", rendered))
    blocks.append(("h2", heading))
    blocks.extend(("ref", text) for text in entries)
    html = [f'<!doctype html><html lang="{language}"><meta charset="utf-8">',
            f'<title>{escape(title)}</title><meta name="journal" content="{escape(journal)}">',
            "<style>body{max-width:43rem;margin:4em auto;padding:0 2rem;color:#19283b;"
            "font:12pt/1.65 Georgia,serif;overflow-wrap:anywhere}h1,h2{line-height:1.2;"
            "break-after:avoid}h1{font-size:1.9em}h2{font-size:1.25em;margin-top:1.7em}"
            "p{widows:3;orphans:3}.ref{padding-left:2em;text-indent:-2em;font-size:.92em}"
            "@page{margin:25mm}@media print{body{padding:0;margin:0}}</style><body>"]
    rtf = [r"{\rtf1\ansi\deff0\uc1{\fonttbl{\f0 Times New Roman;}}",
           r"\paperw11906\paperh16838\margl1417\margr1417\margt1417\margb1417",
           r"{\footer\pard\qc\chpgn\par}"]
    formats = {"h1": r"\keepn\qc\b\fs36", "h2": r"\keepn\sb300\b\fs28",
               "p": r"\sl360\slmult1\fs24", "ref": r"\li540\fi-540\fs22"}
    for kind, text in blocks:
        tag = "p" if kind == "ref" else kind
        html.append(f'<{tag} class="{kind}">{escape(text)}</{tag}>')
        rtf.append(r"{\pard\sa140" + formats[kind] + " " + rtf_text(text) + r"\par}")
    html.append("</body></html>")
    rtf.append("}")
    return {"article.html": "\n".join(html), "article.rtf": "\n".join(rtf)}
