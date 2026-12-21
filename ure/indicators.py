"""Match explicit country and indicator names to annual World Bank series."""
import math
import re
from collections import defaultdict
from urllib.parse import urlencode

from . import textutil
from .net import ProviderError
from .providers import Candidate

INDICATORS = (
    (r"gdp per capita|gross domestic product per capita", "NY.GDP.PCAP.CD"),
    (r"gdp growth|economic growth|gross domestic product growth", "NY.GDP.MKTP.KD.ZG"),
    (r"gdp|gross domestic product", "NY.GDP.MKTP.CD"),
    (r"inflation|consumer price inflation", "FP.CPI.TOTL.ZG"),
    (r"unemployment", "SL.UEM.TOTL.ZS"),
    (r"population", "SP.POP.TOTL"),
)
ALIASES = {"uk": "GBR", "usa": "USA", "south korea": "KOR", "russia": "RUS", "vietnam": "VNM",
           "egypt": "EGY", "iran": "IRN", "turkey": "TUR", "venezuela": "VEN"}


def indicator_codes(query):
    # Consume a specific match before looking for its more general form.
    remaining, codes = query.lower(), []
    for pattern, code in INDICATORS:
        remaining, count = re.subn(r"\b(?:" + pattern + r")\b", " ", remaining)
        if count:
            codes.append(code)
    return codes[:2]


def countries(query, catalog):
    lookup = dict(ALIASES)
    for row in catalog:
        if (row.get("region") or {}).get("value") != "Aggregates" and re.fullmatch("[A-Z]{3}", row.get("id", "")):
            name = " ".join(textutil.tokens(row["name"]))
            if name:
                lookup[name] = row["id"]
    words = " ".join(textutil.tokens(query.lower().replace("'s", "").replace("’s", "")))
    matches = []
    for name in sorted(lookup, key=len, reverse=True):
        match = re.search(r"\b" + re.escape(name) + r"\b", words)
        if match:
            matches.append((match.start(), lookup[name]))
            words = words[:match.start()] + " " * len(name) + words[match.end():]
    return list(dict.fromkeys(code for _, code in sorted(matches)))[:4]


class WorldBank:
    name = "World Bank"
    role = "Annual GDP, inflation, unemployment and population data for named countries."
    base = "https://api.worldbank.org/v2/country"
    max_queries = 1

    def search(self, fetcher, query, limit):
        codes = indicator_codes(query)
        if not codes:
            return []
        catalog = fetcher.get_json(self.base, {"format": "json", "per_page": 400}, ttl=604800)
        if not isinstance(catalog, list) or len(catalog) < 2:
            raise ProviderError("country list unavailable")
        places = countries(query, catalog[1])
        if not places:
            return []
        years = sorted(textutil.years_in(query))
        params = {"format": "json", "per_page": 500}
        if years:
            params["date"] = years[0] if len(years) == 1 else years[0] + ":" + years[-1]
        else:
            params["mrnev"] = 5
        out = []
        for code in codes:
            url = f"{self.base}/{';'.join(places)}/indicator/{code}"
            data = fetcher.get_json(url, params, attempts=1)
            if not isinstance(data, list) or len(data) < 2:
                raise ProviderError("indicator series unavailable")
            series = defaultdict(list)
            for item in data[1] or []:
                value, year = item.get("value"), item.get("date", "")
                country = item.get("countryiso3code")
                if (country not in places or item["indicator"]["id"] != code or not re.fullmatch(r"\d{4}", year)
                        or not isinstance(value, (int, float)) or not math.isfinite(value)):
                    continue
                title = item["country"]["value"] + ": " + item["indicator"]["value"]
                series[(country, title)].append({"year": int(year), "value": value})
            for (country, title), values in series.items():
                values.sort(key=lambda v: -v["year"])
                out.append(Candidate(self.name, title, f"{self.base}/{country}/indicator/{code}?{urlencode(params)}",
                                     publisher=self.name, year=values[0]["year"], kind="dataset",
                                     observations=values, found_by=[self.name]))
        return out[:limit]
