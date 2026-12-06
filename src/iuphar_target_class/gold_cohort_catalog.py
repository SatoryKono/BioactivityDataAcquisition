"""Name, gene and GO predicates for the frozen Gold v21 candidate cohort."""

from __future__ import annotations

from dataclasses import dataclass

OTHER = "Other Protein Target"
SLC = "Transporters.SLC superfamily of solute carriers"
RNA_BINDING = ("GO:0003723", "GO:0003729", "GO:0003676", "GO:0008143")


@dataclass(frozen=True)
class Rule:
    """An anchored name plus one or more independently observable features."""

    rule_id: str
    name: str
    go_ids: tuple[str, ...] = ()
    gene: str = ""  # Can reference capture groups in the name.
    go_labels: str = ""
    components: tuple[str, ...] = ()
    proposed_class: str = OTHER
    prefix: bool = False


GO_FAMILIES = (
    Rule(
        "GO:Ribo",
        r"(?:large|small) ribosomal subunit protein\b|"
        r"(?:(?:28|39|40|60)s )?ribosomal protein\b",
        ("GO:0003735",),
        prefix=True,
    ),
    Rule(
        "GO:Chr", r"histone h|high mobility group protein", ("GO:0030527",), prefix=True
    ),
    Rule("GO:Pore", r"nuclear pore complex protein", ("GO:0017056",), prefix=True),
    Rule("GO:Ker", r"keratin, type", ("GO:0030280",), prefix=True),
    Rule("GO:ECM", r"collagen alpha|mucin-", ("GO:0005201", "GO:0030020"), prefix=True),
    Rule(
        "GO:Init",
        r"(?:eukaryotic )?translation initiation factor\b",
        ("GO:0003743",),
        prefix=True,
    ),
    Rule(
        "GO:Cyto",
        r"(?:actin-related protein|tubulin (?:alpha|beta)|tropomyosin)\b",
        ("GO:0005200",),
        prefix=True,
    ),
    Rule(
        "GO:Ligand",
        r"interleukin-\d|[cx-]+ motif chemokine \d|bone morphogenetic protein \d|"
        r"tumor necrosis factor ligand superfamily member \d|"
        r"(?:vascular endothelial|fibroblast) growth factor (?:[a-z]\b|\d)|angiopoietin-\d",
        ("GO:0005125", "GO:0008009", "GO:0008083", "GO:0048018"),
        prefix=True,
    ),
    Rule(
        "GO:RNA",
        r"rna-binding protein (?:\d|fus\b)|heterogeneous nuclear ribonucleoprotein|"
        r"small nuclear ribonucleoprotein|serine/arginine-rich splicing factor|"
        r"polyadenylate-binding protein|elav-like protein|rna-binding motif protein|"
        r"u\d+ small (?:nuclear|nucleolar) ribonucleoprotein|splicing factor 3[ab] subunit",
        RNA_BINDING,
        prefix=True,
    ),
)

SPECIFIC_FAMILIES = (
    Rule(
        "SLC",
        r"solute carrier family (\d+) member (\d+[a-z]?)",
        gene="SLC{1}A{2}",
        proposed_class=SLC,
    ),
    Rule(
        "TRP",
        r"transient receptor potential cation channel,? subfamily ([acmv]),? member (\d+)",
        gene="TRP{1}{2}",
        proposed_class="Ion Channel",
    ),
    Rule(
        "Rho",
        r"rho-related gtp-binding protein rho([abcgq])",
        ("GO:0003924",),
        gene="RHO{1}",
        proposed_class="Enzyme.Hydrolase",
    ),
)

GENE_FAMILIES = (
    Rule(
        "Cyclin",
        r"(?:g1/s-specific |g2/mitotic-specific )?cyclin-[a-z]\d?",
        gene=r"CCN[A-Z]\d?",
    ),
    Rule(
        "Nucleus-readers",
        r"chromobox protein homolog [1-8]|spindlin-[1-4][ab]?",
        ("GO:0035064",),
        gene=r"CBX[1-8]|SPIN[1-4][AB]?",
    ),
    Rule(
        "TF",
        r"forkhead box protein [a-z]\d+|zinc finger and btb domain-containing protein \d+[ab]?",
        gene=r"FOX[A-Z]\d+|ZBTB\d+[AB]?",
        go_labels=r"cis-regulatory region.*binding|binding.*cis-regulatory region|"
        r"transcription regulatory region sequence-specific|dna-binding transcription factor activity",
    ),
    Rule("Exportin", r"exportin-(?:\d+|t)", gene=r"XPO\d+|XPOT|CSE1L"),
    Rule(
        "14-3-3",
        r"14-3-3 protein (?:zeta/delta|theta|epsilon|eta|beta/alpha|gamma|sigma)",
        ("GO:0019904",),
        gene=r"YWHA[BGEHQZ]|SFN",
    ),
    Rule(
        "IGFBP",
        r"insulin-like growth factor-binding protein [1-6]",
        ("GO:0005520",),
        gene=r"IGFBP[1-6]",
    ),
    Rule(
        "structural-complex",
        r"conserved oligomeric golgi complex subunit [1-8]|"
        r"coatomer subunit (?:alpha|beta|beta'|gamma|delta|epsilon|zeta)(?:-\d)?|"
        r"exocyst complex component [1-8]|micos complex subunit mic\d+|"
        r"nuclear pore complex protein nup(?:50|93|155|160|205)|prefoldin subunit [1-6]|"
        r"charged multivesicular body protein [1-7][ab]?",
        gene=r"COG[1-8]|COP[A-Z][A-Z0-9]*|EXOC[1-8]|MICOS\d+|IMMT|CHCHD\d+|"
        r"NUP\d+|PFDN[1-6]|CHMP[1-7][AB]?",
        components=(
            "COPI vesicle coat",
            "exocyst",
            "prefoldin complex",
            "Golgi transport complex",
            "MICOS complex",
            "nuclear pore",
            "ESCRT III complex",
        ),
    ),
)

GEF = Rule(
    "GEF",
    r"rho guanine nucleotide exchange factor (\d+)",
    ("GO:0005085",),
    gene="ARHGEF{1}",
)
RNA_FAMILIES = (
    Rule("RBP2", r"poly\(rc\)-binding protein ([1-4])", RNA_BINDING, gene="PCBP{1}"),
    Rule(
        "RBP2",
        r"insulin-like growth factor 2 mrna-binding protein ([1-3])",
        RNA_BINDING,
        gene="IGF2BP{1}",
    ),
    Rule(
        "RBP2",
        r"yth domain-containing family protein ([1-3])",
        RNA_BINDING,
        gene="YTHDF{1}",
    ),
    Rule(
        "RPA",
        r"replication protein a (?:14|32|70) kda (?:dna-binding )?subunit",
        ("GO:0003697",),
        gene="RPA[123]",
        components=("DNA replication factor A complex",),
    ),
    Rule(
        "RBP3",
        r"rna-binding protein (?:ro60|fxr[12]|musashi homolog [12]|ews|pos-1)|"
        r"cleavage and polyadenylation specificity factor subunit [124567]",
        ("GO:0003723",),
    ),
)
