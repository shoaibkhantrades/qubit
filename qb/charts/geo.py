"""Map recipes (P8b, tier D, family geo): choropleth, proportional_symbol, dot_density, flow_map, cartogram, isopleth, geo_scatter. Builders return a d3 payload (see qb/charts/d3.py);
the borders come from the vendored world-atlas (countries-110m, ids = ISO 3166-1 numeric) and are drawn by frontend/d3charts.js. REGIONS is the match table: every region value
(ISO numeric / alpha-2 / alpha-3 / English name / common alias) becomes a 3-digit id, anything that does not match is REPORTED (payload `unmatched`, badge on the card), never dropped silently."""
import re
import unicodedata

import numpy as np

from . import chart, clean, lab
from .d3 import _n, _pay

REGIONS = """004 AF AFG Afghanistan|008 AL ALB Albania|010 AQ ATA Antarctica|012 DZ DZA Algeria|016 AS ASM American Samoa|020 AD AND Andorra|024 AO AGO Angola|028 AG ATG Antigua and Barbuda|031 AZ AZE Azerbaijan
032 AR ARG Argentina|036 AU AUS Australia|040 AT AUT Austria|044 BS BHS Bahamas|048 BH BHR Bahrain|050 BD BGD Bangladesh|051 AM ARM Armenia|052 BB BRB Barbados|056 BE BEL Belgium|060 BM BMU Bermuda
064 BT BTN Bhutan|068 BO BOL Bolivia|070 BA BIH Bosnia and Herzegovina|072 BW BWA Botswana|074 BV BVT Bouvet Island|076 BR BRA Brazil|084 BZ BLZ Belize|086 IO IOT British Indian Ocean Territory
090 SB SLB Solomon Islands|092 VG VGB British Virgin Islands|096 BN BRN Brunei|100 BG BGR Bulgaria|104 MM MMR Myanmar|108 BI BDI Burundi|112 BY BLR Belarus|116 KH KHM Cambodia|120 CM CMR Cameroon
124 CA CAN Canada|132 CV CPV Cabo Verde|136 KY CYM Cayman Islands|140 CF CAF Central African Republic|144 LK LKA Sri Lanka|148 TD TCD Chad|152 CL CHL Chile|156 CN CHN China|158 TW TWN Taiwan
162 CX CXR Christmas Island|166 CC CCK Cocos Islands|170 CO COL Colombia|174 KM COM Comoros|175 YT MYT Mayotte|178 CG COG Republic of the Congo|180 CD COD Democratic Republic of the Congo
184 CK COK Cook Islands|188 CR CRI Costa Rica|191 HR HRV Croatia|192 CU CUB Cuba|196 CY CYP Cyprus|203 CZ CZE Czechia|204 BJ BEN Benin|208 DK DNK Denmark|212 DM DMA Dominica|214 DO DOM Dominican Republic
218 EC ECU Ecuador|222 SV SLV El Salvador|226 GQ GNQ Equatorial Guinea|231 ET ETH Ethiopia|232 ER ERI Eritrea|233 EE EST Estonia|234 FO FRO Faroe Islands|238 FK FLK Falkland Islands
239 GS SGS South Georgia and the South Sandwich Islands|242 FJ FJI Fiji|246 FI FIN Finland|248 AX ALA Aland Islands|250 FR FRA France|254 GF GUF French Guiana|258 PF PYF French Polynesia
260 TF ATF French Southern Territories|262 DJ DJI Djibouti|266 GA GAB Gabon|268 GE GEO Georgia|270 GM GMB Gambia|275 PS PSE Palestine|276 DE DEU Germany|288 GH GHA Ghana|292 GI GIB Gibraltar
296 KI KIR Kiribati|300 GR GRC Greece|304 GL GRL Greenland|308 GD GRD Grenada|312 GP GLP Guadeloupe|316 GU GUM Guam|320 GT GTM Guatemala|324 GN GIN Guinea|328 GY GUY Guyana|332 HT HTI Haiti
334 HM HMD Heard Island and McDonald Islands|336 VA VAT Vatican City|340 HN HND Honduras|344 HK HKG Hong Kong|348 HU HUN Hungary|352 IS ISL Iceland|356 IN IND India|360 ID IDN Indonesia|364 IR IRN Iran
368 IQ IRQ Iraq|372 IE IRL Ireland|376 IL ISR Israel|380 IT ITA Italy|384 CI CIV Cote d'Ivoire|388 JM JAM Jamaica|392 JP JPN Japan|398 KZ KAZ Kazakhstan|400 JO JOR Jordan|404 KE KEN Kenya
408 KP PRK North Korea|410 KR KOR South Korea|414 KW KWT Kuwait|417 KG KGZ Kyrgyzstan|418 LA LAO Laos|422 LB LBN Lebanon|426 LS LSO Lesotho|428 LV LVA Latvia|430 LR LBR Liberia|434 LY LBY Libya
438 LI LIE Liechtenstein|440 LT LTU Lithuania|442 LU LUX Luxembourg|446 MO MAC Macao|450 MG MDG Madagascar|454 MW MWI Malawi|458 MY MYS Malaysia|462 MV MDV Maldives|466 ML MLI Mali|470 MT MLT Malta
474 MQ MTQ Martinique|478 MR MRT Mauritania|480 MU MUS Mauritius|484 MX MEX Mexico|492 MC MCO Monaco|496 MN MNG Mongolia|498 MD MDA Moldova|499 ME MNE Montenegro|500 MS MSR Montserrat|504 MA MAR Morocco
508 MZ MOZ Mozambique|512 OM OMN Oman|516 NA NAM Namibia|520 NR NRU Nauru|524 NP NPL Nepal|528 NL NLD Netherlands|531 CW CUW Curacao|533 AW ABW Aruba|534 SX SXM Sint Maarten
535 BQ BES Bonaire Sint Eustatius and Saba|540 NC NCL New Caledonia|548 VU VUT Vanuatu|554 NZ NZL New Zealand|558 NI NIC Nicaragua|562 NE NER Niger|566 NG NGA Nigeria|570 NU NIU Niue|574 NF NFK Norfolk Island
578 NO NOR Norway|580 MP MNP Northern Mariana Islands|581 UM UMI United States Minor Outlying Islands|583 FM FSM Micronesia|584 MH MHL Marshall Islands|585 PW PLW Palau|586 PK PAK Pakistan|591 PA PAN Panama
598 PG PNG Papua New Guinea|600 PY PRY Paraguay|604 PE PER Peru|608 PH PHL Philippines|612 PN PCN Pitcairn Islands|616 PL POL Poland|620 PT PRT Portugal|624 GW GNB Guinea-Bissau|626 TL TLS Timor-Leste
630 PR PRI Puerto Rico|634 QA QAT Qatar|638 RE REU Reunion|642 RO ROU Romania|643 RU RUS Russia|646 RW RWA Rwanda|652 BL BLM Saint Barthelemy|654 SH SHN Saint Helena|659 KN KNA Saint Kitts and Nevis
660 AI AIA Anguilla|662 LC LCA Saint Lucia|663 MF MAF Saint Martin|666 PM SPM Saint Pierre and Miquelon|670 VC VCT Saint Vincent and the Grenadines|674 SM SMR San Marino|678 ST STP Sao Tome and Principe
682 SA SAU Saudi Arabia|686 SN SEN Senegal|688 RS SRB Serbia|690 SC SYC Seychelles|694 SL SLE Sierra Leone|702 SG SGP Singapore|703 SK SVK Slovakia|704 VN VNM Vietnam|705 SI SVN Slovenia|706 SO SOM Somalia
710 ZA ZAF South Africa|716 ZW ZWE Zimbabwe|724 ES ESP Spain|728 SS SSD South Sudan|729 SD SDN Sudan|732 EH ESH Western Sahara|740 SR SUR Suriname|744 SJ SJM Svalbard and Jan Mayen|748 SZ SWZ Eswatini
752 SE SWE Sweden|756 CH CHE Switzerland|760 SY SYR Syria|762 TJ TJK Tajikistan|764 TH THA Thailand|768 TG TGO Togo|772 TK TKL Tokelau|776 TO TON Tonga|780 TT TTO Trinidad and Tobago
784 AE ARE United Arab Emirates|788 TN TUN Tunisia|792 TR TUR Turkey|795 TM TKM Turkmenistan|796 TC TCA Turks and Caicos Islands|798 TV TUV Tuvalu|800 UG UGA Uganda|804 UA UKR Ukraine
807 MK MKD North Macedonia|818 EG EGY Egypt|826 GB GBR United Kingdom|831 GG GGY Guernsey|832 JE JEY Jersey|833 IM IMN Isle of Man|834 TZ TZA Tanzania|840 US USA United States|850 VI VIR US Virgin Islands
854 BF BFA Burkina Faso|858 UY URY Uruguay|860 UZ UZB Uzbekistan|862 VE VEN Venezuela|876 WF WLF Wallis and Futuna|882 WS WSM Samoa|887 YE YEM Yemen|894 ZM ZMB Zambia|XK XK XKX Kosovo"""
ALIAS = """united states of america=840|america=840|us of a=840|great britain=826|britain=826|uk=826|england=826|russian federation=643|korea republic of=410|republic of korea=410|korea south=410|korea=410
korea democratic peoples republic of=408|democratic peoples republic of korea=408|korea north=408|dem rep congo=180|democratic republic of congo=180|congo kinshasa=180|drc=180|congo democratic republic of the=180
congo=178|congo brazzaville=178|czech republic=203|ivory coast=384|cote divoire=384|bosnia and herz=70|bosnia=70|central african rep=140|dominican rep=214|eq guinea=226|swaziland=748|s sudan=728|w sahara=732
solomon is=90|falkland is=238|falkland islands malvinas=238|fr s antarctic lands=260|macedonia=807|burma=104|east timor=626|cape verde=132|viet nam=704|syrian arab republic=760|iran islamic republic of=364
lao pdr=418|lao peoples democratic republic=418|tanzania united republic of=834|united republic of tanzania=834|moldova republic of=498|venezuela bolivarian republic of=862|bolivia plurinational state of=68
brunei darussalam=96|turkiye=792|palestinian territories=275|west bank=275|state of palestine=275|hong kong sar=344|macau=446|micronesia federated states of=583|the gambia=270|the bahamas=44|reunion=638
sao tome and principe=678|timor leste=626|holy see=336|vatican=336|n cyprus=196|northern cyprus=196"""


def _norm(s):
    s = unicodedata.normalize("NFKD", str(s)).encode("ascii", "ignore").decode().lower().replace("&", " and ").replace("'", "")
    return re.sub(r"\s+", " ", re.sub(r"[^a-z0-9]+", " ", s)).strip().removeprefix("the ")


ROWS = [ln.split(" ", 3) for ln in REGIONS.replace("\n", "|").split("|")]
NAME = {r[0]: r[3] for r in ROWS}  # id -> English name
_BY = {}
for _i, _a2, _a3, _nm in ROWS:
    _BY.update({_i: _i, _a2.lower(): _i, _a3.lower(): _i, _norm(_nm): _i})
_BY.update({_norm(k): v.zfill(3) for k, v in (p.split("=") for p in ALIAS.replace("\n", "|").split("|"))})


def region_id(v):
    """One region value (ISO numeric / alpha-2 / alpha-3 / English name / alias) -> 3-digit id (or 'XK' for Kosovo), None when unknown."""
    if v is None:
        return None
    s = str(v).strip()
    if s.isdigit():
        return _BY.get(s.zfill(3)) if len(s) <= 3 else None
    return _BY.get(_norm(s))


def match_regions(values):
    """list of region values -> (ids with None for unmatched, {'n': distinct unmatched values, 'names': first 50}) - the caller must show the report."""
    ids = [region_id(v) for v in values]
    bad = list(dict.fromkeys(str(v) for v, i in zip(values, ids) if i is None))
    return ids, ({"n": len(bad), "names": bad[:50]} if bad else None)


def _region_rows(df, r, o, vcol, default="sum", nonneg=False):
    """region + value columns -> ([{id, name, v}], unmatched report): rows with the same country are aggregated (agg, default sum)."""
    pl = __import__("polars")
    d = clean(df, [r["region"], vcol])
    ids, bad = match_regions(lab(d[r["region"]]))
    a = o.get("agg") or default
    g = pl.DataFrame({"id": [i for i in ids if i], "v": [x for i, x in zip(ids, d[vcol].cast(float).to_list()) if i]}, schema={"id": pl.Utf8, "v": pl.Float64})
    g = g.group_by("id", maintain_order=True).agg(getattr(pl.col("v"), a)() if a != "count" else pl.len().cast(pl.Float64))
    rows = [{"id": i, "name": NAME[i], "v": round(v, 6)} for i, v in g.rows()]
    if nonneg and any(x["v"] < 0 for x in rows):
        raise ValueError("cartogram needs values >= 0 (circle area = value)")
    return rows, bad


def _coords(d, lat, lon):
    """-> (mask of valid rows, report of rows with lat outside -90..90 or lon outside -180..180 / null)."""
    la, lo = d[lat].cast(float).to_numpy(), d[lon].cast(float).to_numpy()
    ok = np.isfinite(la) & np.isfinite(lo) & (np.abs(la) <= 90) & (np.abs(lo) <= 180)
    bad = [f"row {i + 1}: lat={la[i]:g}, lon={lo[i]:g}" for i in np.flatnonzero(~ok)[:50]]
    return ok, ({"n": int((~ok).sum()), "names": bad} if bad else None)


def _pts(df, r, cols, o, default=20_000):
    """Rows with valid coordinates, at most max_points of them (stride sample) -> (frame, unmatched report, total valid)."""
    d = df.select(list(dict.fromkeys(cols)))
    ok, bad = _coords(d, r["lat"], r["lon"])
    d = d.filter(__import__("polars").Series(ok))
    n, k = d.height, _n(o, "max_points", default, 100, 5_000_000)
    return (d.gather_every(-(-n // k)) if n > k else d), bad, n


def _nz(**kw):
    return {k: v for k, v in kw.items() if v}


def _map_opts(o, keys=("projection", "scheme")):
    p = o.get("projection", "naturalEarth1")
    if p not in ("naturalEarth1", "equalEarth", "mercator", "orthographic"):
        raise ValueError("projection must be naturalEarth1|equalEarth|mercator|orthographic")
    if o.get("scheme", "seq") not in ("seq", "div", "amber", "violet"):
        raise ValueError("scheme must be seq|div|amber|violet")
    return {k: o[k] for k in keys if o.get(k) is not None}


def _pay2(recipe, data, o, keys, **extra):
    return {"recipe": recipe, "data": data, **({"opts": _map_opts(o, keys)} if any(o.get(k) is not None for k in keys) else {}), **_nz(**extra)}


@chart("choropleth", "geo", "region:cat value:num", lib="d3", tier="D", opts=("projection", "scheme"), sample=lambda: (_world(), {"region": "region", "value": "v"}))
def choropleth(df, r, o):
    """Filled world map: each country coloured by its value (region = ISO numeric, alpha-2, alpha-3, English name or common alias; rows of one country are aggregated, agg default sum). projection=naturalEarth1|equalEarth|mercator|orthographic, scheme=seq|div|amber|violet. Regions that do not match a country are counted in the badge `N unmatched` (hover lists them)."""
    rows, bad = _region_rows(df, r, o, r["value"])
    return _pay2("choropleth", {"rows": rows}, o, ("projection", "scheme"), unmatched=bad)


@chart("cartogram", "geo", "region:cat value:num", lib="d3", tier="D", opts=("projection",), sample=lambda: (_world(), {"region": "region", "value": "v"}))
def cartogram(df, r, o):
    """Dorling cartogram: one circle per country, area = value (>= 0), pushed apart by a collision simulation from the country centroids; same region matching as choropleth (badge `N unmatched`). Positions are approximate by design: read values from the tooltip."""
    rows, bad = _region_rows(df, r, o, r["value"], nonneg=True)
    return _pay2("cartogram", {"rows": rows}, o, ("projection",), unmatched=bad)


@chart("proportional_symbol", "geo", "size:num lat:num? lon:num? region:cat? color:cat|num?", lib="d3", tier="D", opts=("projection", "scheme"), sample=lambda: (_cities(), {"lat": "lat", "lon": "lon", "size": "pop", "color": "pop"}))
def proportional_symbol(df, r, o):
    """Proportional symbol map: one circle per place with area = size; places are lat + lon columns OR a region column (circle at the country centroid, rows aggregated, agg default sum); optional colour (number = scale, text = categories); at most max_points (default 5000) largest symbols (badge `sampled`)."""
    la, lo, rg = r.get("lat"), r.get("lon"), r.get("region")
    if bool(la) != bool(lo) or bool(la) == bool(rg):
        raise ValueError("proportional_symbol needs lat=<col> and lon=<col> OR region=<col>, not both")
    sz, co, k = r["size"], r.get("color"), _n(o, "max_points", 5000, 100, 100_000)
    if rg:
        rows, bad = _region_rows(df, r, o, sz)
        tot = len(rows)
        rows = sorted(rows, key=lambda x: -x["v"])[:k]
        return _pay2("proportional_symbol", {"rows": [{"id": x["id"], "name": x["name"], "s": x["v"]} for x in rows]}, o, ("projection", "scheme"), unmatched=bad, sampled=[tot, len(rows)] if len(rows) < tot else None)
    d, bad, tot = _pts(df, r, [la, lo, sz] + ([co] if co else []), o, 10**9)
    if d[sz].cast(float).min() < 0:
        raise ValueError("proportional_symbol needs size >= 0 (circle area = size)")
    d = d.sort(sz, descending=True, nulls_last=True).head(k)
    cols = {"lat": d[la].cast(float).to_list(), "lon": d[lo].cast(float).to_list(), "s": d[sz].cast(float).to_list()}
    if co:
        num = d.schema[co].is_numeric()
        cols["c"], cols["cats"] = (d[co].cast(float).to_list(), None) if num else _cats(d[co])
    return _pay2("proportional_symbol", cols, o, ("projection", "scheme"), unmatched=bad, sampled=[tot, d.height] if d.height < tot else None)


def _cats(s, top=12):
    """text column -> (index per row, category names): the `top` most frequent get an index, the rest share 'Other'."""
    v = lab(s)
    names = [k for k, _ in sorted(((k, v.count(k)) for k in set(v)), key=lambda kv: (-kv[1], kv[0]))[:top]]
    if len(set(v)) > top:
        names.append("Other")
    ix = {k: i for i, k in enumerate(names)}
    return [ix.get(x, len(names) - 1) for x in v], names


@chart("geo_scatter", "geo", "lat:num lon:num color:cat|num? size:num? label:cat?", lib="d3", tier="D", opts=("projection", "scheme"), sample=lambda: (_cities(), {"lat": "lat", "lon": "lon", "label": "city", "color": "region"}))
def geo_scatter(df, r, o):
    """Points on a world map (lat, lon in degrees); optional colour (number = scale, text = up to 12 categories + Other), size and hover label; rows with a missing / out-of-range coordinate are listed in the badge `N unmatched`; at most max_points (default 20000, stride sample, badge `sampled`)."""
    co, sz, lb = r.get("color"), r.get("size"), r.get("label")
    d, bad, tot = _pts(df, r, [r["lat"], r["lon"]] + [c for c in (co, sz, lb) if c], o)
    cols = {"lat": d[r["lat"]].cast(float).to_list(), "lon": d[r["lon"]].cast(float).to_list()}
    if sz:
        cols["s"] = d[sz].cast(float).to_list()
    if lb:
        cols["l"] = lab(d[lb])
    if co:
        cols["c"], cols["cats"] = (d[co].cast(float).to_list(), None) if d.schema[co].is_numeric() else _cats(d[co])
    return _pay2("geo_scatter", cols, o, ("projection", "scheme"), unmatched=bad, sampled=[tot, d.height] if d.height < tot else None)


@chart("dot_density", "geo", "region:cat? count:num? lat:num? lon:num?", lib="d3", tier="D", opts=("projection", "per"), sample=lambda: (_world(), {"region": "region", "count": "v"}))
def dot_density(df, r, o):
    """Dot density map: one dot stands for `per` units (default: chosen so the map has about 4000 dots). Either region + count (dots are scattered at random INSIDE each country: positions inside a country mean nothing) or lat + lon (+ count as weight; dots sit at the place with a tiny jitter). Dots are capped at 20000 (raise per)."""
    rg, ct, la, lo = r.get("region"), r.get("count"), r.get("lat"), r.get("lon")
    if bool(la) != bool(lo) or (bool(rg) and bool(la)) or not (rg or la) or (rg and not ct):
        raise ValueError("dot_density needs region=<col> + count=<col> OR lat=<col> + lon=<col> (count optional)")
    if rg:
        rows, bad = _region_rows(df, r, o, ct)
        pts, w, tot = None, [x["v"] for x in rows], sum(x["v"] for x in rows)
    else:
        d, bad, _ = _pts(df, r, [la, lo] + ([ct] if ct else []), o, 10**9)
        w = d[ct].cast(float).to_list() if ct else [1.0] * d.height
        rows, pts, tot = None, d, float(sum(w))
    if any(x < 0 for x in w):
        raise ValueError("dot_density needs counts >= 0")
    per = float(o.get("per") or max(1.0, float(f"{tot / 4000:.1g}")) if tot else 1.0)
    if per <= 0 or tot / per > 20_000:
        raise ValueError(f"dot_density: {tot / per:,.0f} dots is too many (limit 20,000); raise per (now {per:g})")
    if rows:
        data = {"rows": [{"id": x["id"], "name": x["name"], "n": int(round(x["v"] / per)), "v": x["v"]} for x in rows]}
    else:
        data = {"lat": pts[la].cast(float).to_list(), "lon": pts[lo].cast(float).to_list(), "n": [int(round(x / per)) for x in w]}
    return _pay2("dot_density", data, {**o, "per": per}, ("projection", "per"), unmatched=bad, note=f"1 dot = {per:g}")


@chart("flow_map", "geo", "lat0:num lon0:num lat1:num lon1:num value:num origin:cat? dest:cat?", lib="d3", tier="D", opts=("projection",), sample=lambda: (_flows(), {"lat0": "lat0", "lon0": "lon0", "lat1": "lat1", "lon1": "lon1", "value": "v", "origin": "a", "dest": "b"}))
def flow_map(df, r, o):
    """Flow map: a great-circle arc from (lat0, lon0) to (lat1, lon1) per row, stroke width = value (identical origin/destination pairs are summed); optional origin / dest names for the tooltip; at most max_points (default 1000) strongest flows (badge `sampled`); invalid coordinates are listed in the badge `N unmatched`."""
    pl = __import__("polars")
    k = ("lat0", "lon0", "lat1", "lon1")
    ex = [r[c] for c in ("origin", "dest") if r.get(c)]
    d = df.select(list(dict.fromkeys([r[c] for c in k] + [r["value"]] + ex)))
    ok0, _ = _coords(d, r["lat0"], r["lon0"])
    ok1, _ = _coords(d, r["lat1"], r["lon1"])
    ok = ok0 & ok1 & np.isfinite(d[r["value"]].cast(float).to_numpy())
    bad = ({"n": int((~ok).sum()), "names": [f"row {i + 1}" for i in np.flatnonzero(~ok)[:50]]} if not ok.all() else None)
    d = d.filter(pl.Series(ok))
    g = d.group_by([r[c] for c in k] + ex, maintain_order=True).agg(pl.col(r["value"]).cast(pl.Float64).sum().alias("__v"))
    tot = g.height
    g = g.sort("__v", descending=True).head(_n(o, "max_points", 1000, 10, 20_000))
    if g.height and g["__v"].min() < 0:
        raise ValueError("flow_map needs values >= 0 (stroke width = value)")
    fl = [{"a": [row[r["lon0"]], row[r["lat0"]]], "b": [row[r["lon1"]], row[r["lat1"]]], "v": round(row["__v"], 6), **({"from": str(row[r["origin"]])} if r.get("origin") else {}), **({"to": str(row[r["dest"]])} if r.get("dest") else {})} for row in g.iter_rows(named=True)]
    return _pay2("flow_map", {"flows": fl}, o, ("projection",), unmatched=bad, sampled=[tot, g.height] if g.height < tot else None)


@chart("isopleth", "geo", "lat:num lon:num value:num", lib="d3", tier="D", opts=("projection", "scheme", "levels", "power"), sample=lambda: (_field(), {"lat": "lat", "lon": "lon", "value": "v"}))
def isopleth(df, r, o):
    """Isopleth (contour) map of a scattered measurement: values are interpolated onto a 96 x 48 grid of the PROJECTED map by inverse-distance weighting (power=2) and contoured with d3-contour (levels=8). It shows the interpolated surface, not data: it is smooth where points are far apart and says nothing outside the sampled area. Needs at least 3 points; at most max_points (default 3000)."""
    lv = _n(o, "levels", 8, 3, 20)
    d, bad, tot = _pts(df, r, [r["lat"], r["lon"], r["value"]], o, 3000)
    if d.height < 3:
        raise ValueError("isopleth needs at least 3 points with valid coordinates")
    return _pay2("isopleth", {"lat": d[r["lat"]].cast(float).to_list(), "lon": d[r["lon"]].cast(float).to_list(), "v": d[r["value"]].cast(float).to_list()}, {**o, "levels": lv}, ("projection", "scheme", "levels", "power"), unmatched=bad, sampled=[tot, d.height] if d.height < tot else None, note="IDW interpolation (inverse-distance weighting)")


# ---- synthetic samples (gallery, docs, tests): seeded, NOT real data ----
def _world():
    import polars as pl
    names = "USA CHN IND BRA RUS JPN DEU GBR FRA ITA CAN AUS MEX IDN TUR SAU ZAF NGA EGY ARG KOR ESP POL THA PAK BGD VNM IRN COL CHL PER KEN ETH Norway Sweden Kazakhstan Narnia".split()
    return pl.DataFrame({"region": names, "v": np.round(np.random.default_rng(7).uniform(1, 100, len(names)), 1)})


CITIES = ((40.7, -74.0, "New York", "Americas", 8.8), (19.4, -99.1, "Mexico City", "Americas", 9.2), (-23.6, -46.6, "Sao Paulo", "Americas", 12.3), (51.5, -0.1, "London", "Europe", 9.0),
          (48.9, 2.4, "Paris", "Europe", 2.1), (55.8, 37.6, "Moscow", "Europe", 12.5), (30.0, 31.2, "Cairo", "Africa", 9.5), (6.5, 3.4, "Lagos", "Africa", 15.4), (-26.2, 28.0, "Johannesburg", "Africa", 5.6),
          (28.6, 77.2, "Delhi", "Asia", 16.8), (23.8, 90.4, "Dhaka", "Asia", 10.3), (31.2, 121.5, "Shanghai", "Asia", 24.9), (35.7, 139.7, "Tokyo", "Asia", 14.0), (1.35, 103.8, "Singapore", "Asia", 5.9), (-33.9, 151.2, "Sydney", "Oceania", 5.3))


def _cities():
    import polars as pl
    return pl.DataFrame(CITIES, schema=["lat", "lon", "city", "region", "pop"], orient="row")


def _flows():
    import polars as pl
    c = CITIES
    rows = [(c[a][0], c[a][1], c[b][0], c[b][1], float(v), c[a][2], c[b][2]) for a, b, v in ((0, 3, 9), (3, 0, 6), (3, 9, 4), (9, 11, 8), (11, 12, 7), (12, 0, 5), (2, 3, 3), (6, 3, 2), (13, 14, 3), (7, 3, 2))]
    return pl.DataFrame(rows, schema=["lat0", "lon0", "lat1", "lon1", "v", "a", "b"], orient="row")


def _field():
    import polars as pl
    rng = np.random.default_rng(11)
    la, lo = rng.uniform(-50, 70, 90), rng.uniform(-170, 170, 90)
    return pl.DataFrame({"lat": la, "lon": lo, "v": np.round(25 - 0.35 * np.abs(la) + 4 * np.sin(np.radians(lo) * 2), 2)})
