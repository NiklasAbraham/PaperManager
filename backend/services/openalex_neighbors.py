"""Read-only citation discovery using version-specific OpenAlex works."""
import os
import re
from urllib.parse import quote

import requests


def neighbors(seed, direction="references", second_seed="", page=1, limit=25):
    if direction not in ("references", "citing") or page < 1 or not 1 <= limit <= 100:
        raise ValueError("Use references or citing, a positive page, and limit 1–100")

    def get(path, **params):
        key = os.getenv("OPENALEX_API_KEY")
        if key:
            params["api_key"] = key
        try:
            response = requests.get("https://api.openalex.org/works" + path,
                                    params=params, timeout=20)
            response.raise_for_status()
            return response.json()
        except requests.RequestException as exc:
            status = exc.response.status_code if exc.response is not None else "unavailable"
            raise RuntimeError(f"OpenAlex request failed ({status})") from None

    seeds = []
    for value in [seed] + ([second_seed] if second_seed else []):
        value = value.strip().removeprefix("https://openalex.org/").removeprefix("https://doi.org/")
        if re.fullmatch(r"10\.\d{4,9}/\S+", value):
            value = "https://doi.org/" + value
        elif not re.fullmatch(r"W\d+", value):
            raise ValueError("Supply a DOI or OpenAlex W id")
        seeds.append(get("/" + quote(value, safe="/:"), select="id,display_name,referenced_works"))

    fields = "id,doi,display_name,publication_year"
    ids = [s["id"].rsplit("/", 1)[1] for s in seeds]
    if direction == "references":
        refs = sorted(set.intersection(*(set(s["referenced_works"]) for s in seeds)))
        selected = refs[(page - 1) * limit:page * limit]
        works = []
        if selected:
            query = "|".join(ref.rsplit("/", 1)[1] for ref in selected)
            works = get("", filter="ids.openalex:" + query, select=fields, per_page=limit)["results"]
        total = len(refs)
    else:
        data = get("", filter=",".join("cites:" + work_id for work_id in ids), select=fields, page=page, per_page=limit)
        works, total = data["results"], data["meta"]["count"]
    return {"seeds": ids, "direction": direction, "page": page, "total": total, "works": works}
