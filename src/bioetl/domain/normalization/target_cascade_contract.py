"""Versioned candidate cascade vocabulary and scope-bound evidence contract."""

from __future__ import annotations

import hashlib
import json
from collections.abc import Mapping
from types import MappingProxyType

CASCADE_CATALOG_SHA256 = "e59c34801986cfad0a7fd7d09da7a23293e2a8deae5b55b63c55aec3b600aff9"  # pragma: allowlist secret
PROTEIN_CLASS_SHA256 = "c279643582b20fc71fce1acc4ac098695b797bb5c3fc332c867317f50e7906de"  # pragma: allowlist secret
CASCADE_SOURCE = "BioETL candidate cascade"
CASCADE_RULE = "rf006-cascade-1.0.0"
CASCADE_EVIDENCE_FIELD = "candidate_cascade"
CASCADE_MODES = MappingProxyType(
    {
        "Enzyme": "Hydrolase",
        "Ion Channel": "Voltage-gated ion channels",
        "Other Protein Target": "RNA-binding proteins (RBPs)",
        "Receptor": "G protein-coupled receptors",
        "Transporter": "SLC",
    }
)
CASCADE_PARENTS = MappingProxyType(
    {
        **dict.fromkeys(
            (
                "Enzyme cofactor",
                "Enzyme inhibitor",
                "Enzyme-associated protein",
                "Hydrolase",
                "Isomerase",
                "Kinase",
                "Ligase",
                "Lyase",
                "Multifunctional",
                "Oxidoreductase",
                "Regulatory enzyme subunit",
                "Transferase",
                "Translocase",
            ),
            "Enzyme",
        ),
        **dict.fromkeys(
            (
                "Ligand-gated ion channels",
                "Other ion channels",
                "Voltage-gated ion channels",
            ),
            "Ion Channel",
        ),
        **dict.fromkeys(
            (
                "14-3-3 proteins",
                "Absent in melanoma (AIM)-like receptors (ALRs)",
                "Acylated lysine reader proteins",
                "Annexins",
                "Ataxin proteins",
                "Autophagy receptors",
                "B-cell lymphoma 2 (Bcl-2) protein family",
                "BTB (POZ) domain containing TFs",
                "Basic helix-loop-helix (BHLH) TFs",
                "Basic leucine zipper domain TFs",
                "Butyrophilin and butyrophilin-like proteins",
                "C-type lectin-like receptors (CLRs)",
                "CD33-related SIGLECs",
                "CDK5 regulatory proteins",
                "Chemokines",
                "Chitinase-like proteins",
                "Circadian clock proteins",
                "Claudins",
                "Cyclins",
                "Cytokines",
                "Cytolytic pore-forming proteins",
                "Fatty acid-binding proteins",
                "Forkhead box TFs",
                "Gasdermins (GSDM)",
                "Growth factor-binding proteins",
                "Growth factors",
                "Heat shock proteins",
                "High Mobility Group (HMG) proteins",
                "Homeobox TFs",
                "Hypoxia-inducible factors",
                "Inhibitors of NF-kappaB (IκB) family proteins",
                "Inhibitors of apoptosis (IAP) protein family",
                "Intermediate filament proteins",
                "Lipid binding chaperones",
                "Lipid transfer/lipopolysaccharide binding proteins",
                "Methyllysine reader proteins",
                "N6-methyladenosine readers",
                "NF-kappa B TF proteins",
                "R12 family",
                "R4 family",
                "RNA-binding proteins (RBPs)",
                "RZ family",
                "Repulsive guidance molecules",
                "Rho GEFs",
                "Ribosomal proteins",
                "S100 proteins",
                "SIGLECs (conserved)",
                "STAT transcription factors",
                "Serum pentraxins",
                "Sigma receptors",
                "Synuclein proteins",
                "T-box transcription factors",
                "TEAD (transcriptional enhanced associate domain) transcription factors",
                "Transthyretin",
                "Tubulins",
                "Zinc finger TFs",
                "β-catenin destruction complex proteins",
            ),
            "Other Protein Target",
        ),
        **dict.fromkeys(
            (
                "Catalytic receptors",
                "G protein-coupled receptors",
            ),
            "Receptor",
        ),
        **dict.fromkeys(
            (
                "ABC",
                "F-type ATPases",
                "P-type ATPases",
                "SLC",
                "V-type ATPases",
            ),
            "Transporter",
        ),
    }
)


def evidence_hash(
    scope: Mapping[str, object], *, parent: str, label: str, step: int, basis: str
) -> str:
    """Bind one candidate rule to canonical component identity and source pin."""
    value = [
        CASCADE_CATALOG_SHA256,
        PROTEIN_CLASS_SHA256 if step == 0 else None,
        *(
            str(scope[key])
            for key in ("target_id", "component_id", "taxon", "accession")
        ),
        parent,
        label,
        step,
        basis,
    ]
    canonical = json.dumps(value, separators=(",", ":"), ensure_ascii=False)
    return hashlib.sha256(canonical.encode()).hexdigest()
