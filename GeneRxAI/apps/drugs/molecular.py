"""Live molecular analysis backed by the public PubChem PUG REST service.

Every descriptor shown by the Molecular Analysis module is fetched from
PubChem at request time — nothing is invented and nothing is cached as if it
were a research result.  When the optional RDKit toolkit is installed an
additional block of locally-computed descriptors is returned; when it is not,
that block is simply absent and the page says so.
"""
from __future__ import annotations

import logging
import urllib.parse

from django.conf import settings

from ml.http_client import JsonHttpClient, ProviderError

logger = logging.getLogger("generx.drugs.molecular")

# PubChem properties requested in a single round-trip.
PROPERTY_NAMES = (
    "Title",
    "MolecularFormula",
    "MolecularWeight",
    "MonoisotopicMass",
    "XLogP",
    "TPSA",
    "Complexity",
    "HBondDonorCount",
    "HBondAcceptorCount",
    "RotatableBondCount",
    "HeavyAtomCount",
    "CanonicalSMILES",
    "InChIKey",
    "IUPACName",
)

# (PubChem key, label, unit) — order defines the display order.
DESCRIPTOR_SPEC = (
    ("MolecularFormula", "Molecular formula", ""),
    ("MolecularWeight", "Molecular weight", "g/mol"),
    ("MonoisotopicMass", "Monoisotopic mass", "Da"),
    ("XLogP", "XLogP (octanol/water)", ""),
    ("TPSA", "Topological polar surface area", "Å²"),
    ("HBondDonorCount", "Hydrogen-bond donors", ""),
    ("HBondAcceptorCount", "Hydrogen-bond acceptors", ""),
    ("RotatableBondCount", "Rotatable bonds", ""),
    ("HeavyAtomCount", "Heavy atoms", ""),
    ("Complexity", "Structural complexity", ""),
)


class MolecularError(ProviderError):
    """Raised when a molecular lookup cannot be completed."""


def _base_url() -> str:
    return (
        settings.EXTERNAL_APIS.get("pubchem", {}).get("base_url")
        or "https://pubchem.ncbi.nlm.nih.gov/rest/pug"
    ).rstrip("/")


def _client() -> JsonHttpClient:
    return JsonHttpClient("pubchem", timeout=20, retries=2)


def resolve_cid(query: str) -> int:
    """Resolve a CID, a drug/compound name or a SMILES string to a PubChem CID.

    Only the identifier is resolved here; all descriptors still come from
    PubChem's own computed property records.
    """
    text = (query or "").strip()
    if not text:
        raise MolecularError("pubchem", "Enter a PubChem CID, compound name or SMILES string.")
    if text.isdigit():
        return int(text)

    base = _base_url()
    client = _client()
    encoded = urllib.parse.quote(text, safe="")

    # Names and SMILES are looked up through their respective PubChem endpoints.
    candidates = [
        f"{base}/compound/name/{encoded}/cids/JSON",
        f"{base}/compound/smiles/{encoded}/cids/JSON",
    ]
    for url in candidates:
        try:
            payload = client.get_json(url)
        except ProviderError:
            continue
        cids = (payload or {}).get("IdentifierList", {}).get("CID") or []
        if cids:
            return int(cids[0])

    raise MolecularError("pubchem", f"No PubChem compound matched “{text}”.")


def fetch_descriptors(cid: int) -> dict:
    """Fetch the real computed descriptors for ``cid`` from PubChem."""
    base = _base_url()
    props = f"{base}/compound/cid/{int(cid)}/property/{','.join(PROPERTY_NAMES)}/JSON"
    payload = _client().get_json(props)
    records = (
        (payload or {}).get("PropertyTable", {}).get("Properties") or []
    )
    if not records:
        raise MolecularError("pubchem", f"PubChem returned no property record for CID {cid}.")

    record = records[0]
    rows = [
        {"key": key, "label": label, "value": record.get(key), "unit": unit}
        for key, label, unit in DESCRIPTOR_SPEC
        if record.get(key) is not None
    ]
    smiles = (
        record.get("CanonicalSMILES")
        or record.get("ConnectivitySMILES")
        or record.get("SMILES")
    )
    return {
        "cid": int(cid),
        "title": record.get("Title") or f"CID {cid}",
        "iupac_name": record.get("IUPACName"),
        "inchi_key": record.get("InChIKey"),
        "smiles": smiles,
        "rows": rows,
        "structure_3d_url": (
            f"{base}/compound/cid/{int(cid)}/SDF?record_type=3d"
        ),
        "record_url": f"https://pubchem.ncbi.nlm.nih.gov/compound/{int(cid)}",
    }


def rdkit_descriptors(smiles: str | None) -> list[dict] | None:
    """Optional local descriptors — returns ``None`` when RDKit is unavailable."""
    if not smiles:
        return None
    try:  # pragma: no cover - depends on the optional RDKit install
        from rdkit import Chem  # type: ignore
        from rdkit.Chem import Descriptors, Lipinski  # type: ignore
    except Exception:
        return None

    try:  # pragma: no cover - depends on the optional RDKit install
        molecule = Chem.MolFromSmiles(smiles)
        if molecule is None:
            return None

        weight = Descriptors.MolWt(molecule)
        logp = Descriptors.MolLogP(molecule)
        donors = Lipinski.NumHDonors(molecule)
        acceptors = Lipinski.NumHAcceptors(molecule)
        violations = sum(
            (
                weight > 500,
                logp > 5,
                donors > 5,
                acceptors > 10,
            )
        )
        return [
            {"label": "Exact mass (RDKit)", "value": round(Descriptors.ExactMolWt(molecule), 3), "unit": "Da"},
            {"label": "cLogP (RDKit)", "value": round(logp, 2), "unit": ""},
            {"label": "Lipinski rule-of-five violations", "value": violations, "unit": "of 4"},
        ]
    except Exception:  # pragma: no cover - defensive
        logger.warning("RDKit descriptor computation failed", exc_info=True)
        return None
