"""Clients for the public biomedical providers used by GeneRx AI.

Providers are used strictly within their published terms:

===============  ===================================================  =============
Provider         Use                                                  Licence
===============  ===================================================  =============
OpenFDA          FAERS adverse-event counts, drug label sections     Public domain
Open Targets     disease–target scores, drug indications            CC0 1.0
RxNorm (RxNav)   drug name normalisation / RxCUI                     Public (NLM)
PubChem          compound properties                                  Public domain
CPIC             gene, diplotype, guideline and recommendations      CC BY-SA 4.0
PubMed           literature retrieval for evidence grounding         Public (NCBI)
===============  ===================================================  =============

Every client raises :class:`ml.http_client.ProviderError` on failure so callers
record an explicit "source unavailable" state instead of inventing data.
"""
from __future__ import annotations

import logging
import re
from typing import Any

from ..http_client import JsonHttpClient, ProviderError

logger = logging.getLogger("generx.ml.providers")

OPENFDA_BASE = "https://api.fda.gov"
OPEN_TARGETS_URL = "https://api.platform.opentargets.org/api/v4/graphql"
RXNORM_BASE = "https://rxnav.nlm.nih.gov/REST"
PUBCHEM_BASE = "https://pubchem.ncbi.nlm.nih.gov/rest/pug"
CPIC_BASE = "https://api.cpicpgx.org/v1"
PUBMED_BASE = "https://eutils.ncbi.nlm.nih.gov/entrez/eutils"


class OpenFDAProvider:
    """Adverse event (FAERS) and structured product label data."""

    name = "OpenFDA"
    licence = "Public domain (US FDA)"

    def __init__(self, api_key: str = ""):
        self.client = JsonHttpClient("OpenFDA", timeout=45, retries=3, user_agent="GeneRxAI/1.0")
        self.api_key = api_key

    def _params(self, **extra) -> dict:
        params = dict(extra)
        if self.api_key:
            params["api_key"] = self.api_key
        return params

    def reaction_counts(self, drug_name: str, limit: int = 40) -> list[dict]:
        """Top reported reaction terms for a drug, with report counts."""
        search = f'patient.drug.medicinalproduct:"{drug_name}"'
        data = self.client.get_json(
            f"{OPENFDA_BASE}/drug/event.json",
            self._params(search=search, count="patient.reaction.reactionmeddrapt.exact", limit=limit),
        )
        if not data:
            return []
        results = data.get("results", [])
        total = sum(int(row.get("count", 0)) for row in results)
        return [
            {
                "term": (row.get("term") or "").strip(),
                "count": int(row.get("count", 0)),
                "share_of_retrieved_terms": (int(row.get("count", 0)) / total) if total else None,
            }
            for row in results
            if row.get("term")
        ]

    def total_reports(self, drug_name: str) -> int:
        """Total FAERS reports that list the drug (``meta.results.total``)."""
        search = f'patient.drug.medicinalproduct:"{drug_name}"'
        data = self.client.get_json(f"{OPENFDA_BASE}/drug/event.json", self._params(search=search, limit=1))
        if not data:
            return 0
        return int((data.get("meta") or {}).get("results", {}).get("total", 0))

    def all_reports_total(self) -> int:
        """Total reports in the FAERS source — the background denominator for PRR."""
        data = self.client.get_json(f"{OPENFDA_BASE}/drug/event.json", self._params(limit=1))
        if not data:
            return 0
        return int((data.get("meta") or {}).get("results", {}).get("total", 0))

    def overall_reaction_counts(self, limit: int = 999) -> dict[str, int]:
        """Global counts per reaction term across all reports (background numerator).

        OpenFDA caps an anonymous ``count`` request at 999 rows (1000 returns
        ``API_KEY_MISSING``), so the default stays just below that ceiling.
        """
        data = self.client.get_json(
            f"{OPENFDA_BASE}/drug/event.json",
            self._params(count="patient.reaction.reactionmeddrapt.exact", limit=limit),
        )
        results = (
            (data.get("results") if isinstance(data, dict) else None) or []
        )
        return {
            (row.get("term") or "").strip().upper(): int(row.get("count", 0))
            for row in results
            if row.get("term")
        }

    def label_section(self, drug_name: str, section: str) -> list[str]:
        """Return the requested label section(s) for the first matching label."""
        search = f'openfda.generic_name:"{drug_name}"'
        data = self.client.get_json(
            f"{OPENFDA_BASE}/drug/label.json", self._params(search=search, limit=1)
        )
        if not data or not data.get("results"):
            return []
        record = data["results"][0]
        values = record.get(section) or []
        return [value for value in values if isinstance(value, str) and value.strip()]

    def drug_interactions(self, drug_name: str) -> list[str]:
        return self.label_section(drug_name, "drug_interactions")

    def adverse_reactions_text(self, drug_name: str) -> list[str]:
        return self.label_section(drug_name, "adverse_reactions")


class OpenTargetsProvider:
    """Open Targets Platform GraphQL client (schema-drift tolerant)."""

    name = "Open Targets Platform"
    licence = "CC0 1.0 Universal"

    #: Queries are attempted in order; the first that validates is used.
    DISEASE_QUERIES = [
        "query($id:String!){disease(efoId:$id){id name description associatedTargets(page:{index:0,size:%(size)d}){count rows{target{approvedSymbol approvedName} score}}}}",
    ]
    #: ``indications`` takes no arguments and returns every indication row.
    DRUG_QUERIES = [
        (
            "query($id:String!){drug(chemblId:$id){id name description drugType maximumClinicalStage "
            "mechanismsOfAction{rows{actionType targetName targets{approvedSymbol approvedName}}} "
            "indications{count rows{maxClinicalStage disease{id name}}}}}"
        ),
    ]

    def __init__(self, url: str = OPEN_TARGETS_URL):
        self.client = JsonHttpClient("Open Targets", timeout=60, retries=3, user_agent="GeneRxAI/1.0")
        self.url = url

    def _graphql(self, query: str, variables: dict) -> dict:
        payload = self.client.post_json(self.url, {"query": query, "variables": variables})
        if payload is None:
            raise ProviderError(self.name, "Empty GraphQL response")
        if payload.get("errors"):
            first = payload["errors"][0]
            raise ProviderError(self.name, f"GraphQL error: {first.get('message')}")
        return payload.get("data") or {}

    def _graphql_first_valid(self, queries: list[str], variables: dict) -> dict:
        last_error: Exception | None = None
        for query in queries:
            try:
                return self._graphql(query, variables)
            except ProviderError as exc:
                last_error = exc
                continue
        raise last_error or ProviderError(self.name, "No query variant succeeded")

    def search(self, query: str, entity_names: list[str], size: int = 10) -> list[dict]:
        data = self._graphql(
            "query($q:String!,$n:[String!]!,$s:Int!){search(queryString:$q,entityNames:$n,page:{index:0,size:$s}){total hits{id name entity}}}",
            {"q": query, "n": entity_names, "s": size},
        )
        return ((data.get("search") or {}).get("hits")) or []

    def disease(self, efo_id: str, target_size: int = 40) -> dict:
        query = self.DISEASE_QUERIES[0] % {"size": target_size}
        return self._graphql(query, {"id": efo_id}).get("disease") or {}

    def drug(self, chembl_id: str) -> dict:
        return self._graphql_first_valid(self.DRUG_QUERIES, {"id": chembl_id}).get("drug") or {}


class RxNormProvider:
    """RxNorm concept normalisation via RxNav."""

    name = "RxNorm (RxNav)"
    licence = "Public domain (US NLM)"

    def __init__(self, base_url: str = RXNORM_BASE):
        self.client = JsonHttpClient("RxNav", timeout=30, retries=3)
        self.base_url = base_url

    def find_rxcui(self, name: str) -> str | None:
        data = self.client.get_json(f"{self.base_url}/rxcui.json", {"name": name, "search": 2})
        ids = ((data or {}).get("idGroup") or {}).get("rxnormId") or []
        return ids[0] if ids else None

    def properties(self, rxcui: str) -> dict:
        data = self.client.get_json(f"{self.base_url}/rxcui/{rxcui}/properties.json")
        return ((data or {}).get("properties") or {})


class PubChemProvider:
    """Compound identity and computed properties."""

    name = "PubChem"
    licence = "Public domain (NIH)"

    def __init__(self, base_url: str = PUBCHEM_BASE):
        self.client = JsonHttpClient("PubChem", timeout=30, retries=3)
        self.base_url = base_url

    def cid_for_name(self, name: str) -> str | None:
        try:
            data = self.client.get_json(
                f"{self.base_url}/compound/name/{quote(name)}/cids/JSON"
            )
        except ProviderError:
            return None
        cids = ((data or {}).get("IdentifierList") or {}).get("CID") or []
        return str(cids[0]) if cids else None

    def properties_for_cid(self, cid: str) -> dict:
        props = "MolecularFormula,MolecularWeight,CanonicalSMILES,InChIKey,XLogP,HBondDonorCount,HBondAcceptorCount,RotatableBondCount,TPSA,Complexity"
        data = self.client.get_json(
            f"{self.base_url}/compound/cid/{cid}/property/{props}/JSON"
        )
        rows = ((data or {}).get("PropertyTable") or {}).get("Properties") or []
        return rows[0] if rows else {}


def quote(value: str) -> str:
    from urllib.parse import quote as _quote

    return _quote(value, safe="")


class CPICProvider:
    """CPIC pharmacogenomic guidance API (PostgREST)."""

    name = "CPIC"
    licence = "CC BY-SA 4.0"

    def __init__(self, base_url: str = CPIC_BASE):
        # CPIC (Cloudflare-fronted) returns intermittent 522s — retried with backoff.
        self.client = JsonHttpClient("CPIC", timeout=60, retries=4)
        self.base_url = base_url

    def _table(self, table: str, params: dict | None = None, limit: int = 100) -> list[dict]:
        merged = {"limit": limit}
        merged.update(params or {})
        data = self.client.get_json(f"{self.base_url}/{table}", merged)
        return data if isinstance(data, list) else []

    def genes(self, limit: int = 200) -> list[dict]:
        return self._table("gene", limit=limit)

    def drugs(self, limit: int = 500) -> list[dict]:
        return self._table("drug", limit=limit)

    def guidelines(self, limit: int = 200) -> list[dict]:
        return self._table("guideline", limit=limit)

    def diplotypes(self, gene_symbol: str, limit: int = 200) -> list[dict]:
        return self._table("diplotype", {"genesymbol": f"eq.{gene_symbol}"}, limit=limit)

    def recommendations(self, params: dict | None = None, limit: int = 200) -> list[dict]:
        return self._table("recommendation", params, limit=limit)

    def pairs(self, limit: int = 200) -> list[dict]:
        return self._table("pair", limit=limit)


#: A MEDLINE field tag, e.g. ``AB  - `` / ``TI  - `` — marks the end of a field.
_MEDLINE_TAG = re.compile(r"^[A-Z]{2,4}\s*-")


def _medline_field(record: str, tag: str) -> str:
    """Return the (possibly multi-line) text of MEDLINE field ``tag``."""
    parts: list[str] = []
    capturing = False
    for line in record.splitlines():
        if line.startswith(tag):
            capturing = True
            parts.append(line[len(tag):].strip())
        elif capturing:
            if _MEDLINE_TAG.match(line):
                break
            parts.append(line.strip())
    return " ".join(part for part in parts if part).strip()


def _parse_medline_abstracts(text: str) -> dict[str, str]:
    """Return ``{pmid: abstract}`` from a MEDLINE (``rettype=medline``) payload."""
    records: dict[str, str] = {}
    pmid: str | None = None
    buffer: list[str] = []
    for line in text.splitlines():
        if line.startswith("PMID- "):
            if pmid:
                abstract = _medline_field("\n".join(buffer), "AB  - ")
                if abstract:
                    records[pmid] = abstract
            pmid = line[6:].strip()
            buffer = []
        else:
            buffer.append(line)
    if pmid:
        abstract = _medline_field("\n".join(buffer), "AB  - ")
        if abstract:
            records[pmid] = abstract
    return records


class PubMedProvider:
    """Literature retrieval through NCBI E-utilities."""

    name = "PubMed"
    licence = "Public (NCBI E-utilities terms)"

    def __init__(self, api_key: str = "", email: str = "", base_url: str = PUBMED_BASE):
        self.client = JsonHttpClient("PubMed", timeout=30, retries=3)
        self.api_key = api_key
        self.email = email
        self.base_url = base_url

    def _params(self, **extra) -> dict:
        params = dict(extra)
        if self.api_key:
            params["api_key"] = self.api_key
        if self.email:
            params["email"] = self.email
        params["tool"] = "GeneRxAI"
        return params

    def search_ids(self, term: str, retmax: int = 10) -> list[str]:
        data = self.client.get_json(
            f"{self.base_url}/esearch.fcgi",
            self._params(db="pubmed", term=term, retmax=retmax, retmode="json", sort="relevance"),
        )
        return ((data or {}).get("esearchresult") or {}).get("idlist") or []

    def summaries(self, pmids: list[str]) -> list[dict]:
        if not pmids:
            return []
        data = self.client.get_json(
            f"{self.base_url}/esummary.fcgi",
            self._params(db="pubmed", id=",".join(pmids), retmode="json"),
        )
        result = (data or {}).get("result") or {}
        rows = []
        for pmid in result.get("uids", []):
            record = result.get(pmid) or {}
            rows.append(
                {
                    "pmid": pmid,
                    "title": record.get("title", ""),
                    "journal": (record.get("fulljournalname") or record.get("source") or ""),
                    "date": record.get("pubdate", ""),
                    "authors": [a.get("name", "") for a in (record.get("authors") or [])][:6],
                    "url": f"https://pubmed.ncbi.nlm.nih.gov/{pmid}/",
                }
            )
        return rows

    def abstracts(self, pmids: list[str]) -> dict[str, str]:
        """Fetch the abstract text for each PMID (used by the RAG evidence corpus).

        Requests MEDLINE format: its ``AB  - `` field carries the abstract and
        its ``PMID- `` marker is what the parser below understands.  (The
        ``rettype=abstract`` text format requested previously uses a ``PMID:``
        marker that never matched, so this method always returned an empty
        mapping.)
        """
        if not pmids:
            return {}
        import urllib.parse
        import urllib.request

        params = self._params(db="pubmed", id=",".join(pmids), retmode="text", rettype="medline")
        url = f"{self.base_url}/efetch.fcgi?{urllib.parse.urlencode(params)}"

        last_error: Exception | None = None
        for _ in range(2):  # NCBI intermittently answers 400/429; one retry is enough
            try:
                request = urllib.request.Request(url, headers={"User-Agent": "GeneRxAI/1.0"})
                with urllib.request.urlopen(request, timeout=45) as response:
                    text = response.read().decode("utf-8", "replace")
                return _parse_medline_abstracts(text)
            except Exception as exc:  # noqa: BLE001 - surface as a provider failure
                last_error = exc
        raise ProviderError(self.name, f"Abstract retrieval failed: {last_error}")
