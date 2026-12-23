"""Turn one year of country-pair agreement into a network.

Raw agreement is high for almost everyone (most UN resolutions pass with big
majorities), so we compare *profiles* instead: two countries are similar when
they agree and disagree with the same other countries (the correlation of
their rows in the agreement matrix). Then:

* links: every country is linked to its k most similar countries ("k nearest
  neighbours"). Linking all pairs would give ~18,000 links and a hairball.
* blocs: Louvain community detection on all positively correlated pairs.
"""
from __future__ import annotations

import networkx as nx
import numpy as np
import pandas as pd
from sqlalchemy import select

from ..db import agreement, countries, positions

# A bloc is named after the first of these countries it contains.
ANCHORS = ["USA", "CHN", "RUS", "IND", "BRA", "DEU", "FRA", "GBR", "JPN", "ZAF",
           "NGA", "EGY", "IDN", "SAU", "IRN", "TUR", "MEX", "ARG", "PAK", "CUB",
           "AUS", "CAN", "ISR", "ITA", "ESP", "KOR", "VNM", "ETH", "KEN", "DZA"]
G20 = {"ARG", "AUS", "BRA", "CAN", "CHN", "FRA", "DEU", "IND", "IDN", "ITA",
       "JPN", "KOR", "MEX", "RUS", "SAU", "ZAF", "TUR", "GBR", "USA"}


def year_pairs(conn, year: int) -> pd.DataFrame:
    q = select(agreement.c.a, agreement.c.b, agreement.c.agree, agreement.c.source
               ).where(agreement.c.year == year)
    return pd.DataFrame(conn.execute(q).all(), columns=["a", "b", "agree", "source"])


def build_network(conn, year: int, k: int) -> dict | None:
    pairs = year_pairs(conn, year)
    if pairs.empty:
        return None
    source = pairs.source.iloc[0]

    # Look at each pair from both sides.
    both = pd.concat([
        pairs[["a", "b", "agree"]],
        pairs.rename(columns={"a": "b", "b": "a"})[["a", "b", "agree"]],
    ])
    both = both.sort_values("agree", ascending=False)
    closest = both.groupby("a").head(5)  # for tooltips: plain "% same vote"

    # Agreement matrix -> profile similarity (correlation between rows).
    M = both.pivot(index="a", columns="b", values="agree")
    iso = np.array(M.index)
    A = M.reindex(columns=iso).to_numpy(copy=True)
    np.fill_diagonal(A, 1.0)
    A = np.where(np.isnan(A), np.nanmean(A, axis=0, keepdims=True), A)
    S = np.corrcoef(A)
    np.fill_diagonal(S, -np.inf)  # never pick yourself as a neighbour
    agree_of = {(r.a, r.b): r.agree for r in both.itertuples()}

    G = nx.Graph()  # the k-nearest-neighbour network that is drawn
    G.add_nodes_from(iso)
    for i, neighbours in enumerate(np.argsort(-S, axis=1)[:, :k]):
        for j in neighbours:
            G.add_edge(iso[i], iso[j], sim=float(S[i, j]),
                       agree=agree_of.get((iso[i], iso[j]), np.nan))

    F = nx.Graph()  # all positively similar pairs, used to find blocs
    F.add_nodes_from(iso)
    i, j = np.triu_indices(len(iso), 1)
    pos_pairs = S[i, j] > 0
    F.add_weighted_edges_from(zip(iso[i[pos_pairs]], iso[j[pos_pairs]], S[i, j][pos_pairs]))
    communities = nx.community.louvain_communities(F, weight="weight", seed=7)

    # Order blocs by how closely they vote with the USA, so colours stay
    # roughly stable from year to year (bloc 0 = closest to the USA).
    usa = both[both.b == "USA"].set_index("a")["agree"].to_dict()
    usa["USA"] = 1.0

    def closeness_to_usa(members):
        vals = [usa[m] for m in members if m in usa]
        return sum(vals) / len(vals) if vals else 0

    communities = sorted(communities, key=closeness_to_usa, reverse=True)

    names = dict(conn.execute(select(countries.c.iso3, countries.c.name)).all())
    pos = dict(conn.execute(
        select(positions.c.iso3, positions.c.ideal_point).where(positions.c.year == year)
    ).all())

    blocs, bloc_of = [], {}
    for i, members in enumerate(communities):
        anchor = next((c for c in ANCHORS if c in members), None)
        if anchor is None:  # fall back to the best-connected member
            anchor = max(members, key=lambda m: F.degree(m, weight="weight"))
        blocs.append({"id": i, "label": f"{names.get(anchor, anchor)} bloc",
                      "size": len(members)})
        for m in members:
            bloc_of[m] = i

    friends = {a: [{"id": r.b, "name": names.get(r.b, r.b), "agree": round(r.agree, 3)}
                   for r in grp.itertuples()]
               for a, grp in closest.groupby("a")}

    nodes = [{
        "id": n,
        "name": names.get(n, n),
        "bloc": bloc_of[n],
        "position": None if pos.get(n) is None else round(pos[n], 3),
        "degree": G.degree(n),
        "g20": n in G20,
        "closest": friends.get(n, []),
    } for n in G.nodes]
    links = [{"source": a, "target": b, "sim": round(d["sim"], 3),
              "agree": None if np.isnan(d["agree"]) else round(d["agree"], 3)}
             for a, b, d in G.edges(data=True)]
    return {"year": year, "source": source, "k": k,
            "nodes": nodes, "links": links, "blocs": blocs}
