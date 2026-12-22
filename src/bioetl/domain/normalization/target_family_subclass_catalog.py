"""Official family IDs and a separate local Other Protein Target vocabulary."""

from __future__ import annotations

from collections.abc import Mapping

from bioetl.domain.normalization._reference_id_support import _parse_json_object
from bioetl.domain.normalization.json import serialize_json_canonical
from bioetl.domain.normalization.target_ec_decision import valid_ec_decision
from bioetl.domain.normalization.target_effective_subclass_scope import (
    L2B_PROFILE,
    L2C_PROFILE,
    reviewed_other_family,
)
from bioetl.domain.normalization.target_subclass_reviews import (
    OTHER_PROTEIN_REVIEWS,
    SubclassReview,
)

type _Row = Mapping[str, object]

FAMILY_SUBCLASS_SOURCE_SHA256 = (
    "3d56abada7f06068af153eca88e3b0d9fc04755ba319fd2d9acc00033875ecc3"
)
FAMILY_SUBCLASS_SNAPSHOT = (
    "gtopdb:2026.3.1:48825b4fb54b0051d4eb01fd045fc448f14e44cc2ada4fd3ffe620d932a249f7"
)
FAMILY_SUBCLASS_RELEASE = "2026.3.1"
OTHER_PROTEIN = "Other Protein"

# Contract markers for the versioned family vocabulary. The second physical
# identifier pins that vocabulary, including in an empty V4 Delta table.
EFFECTIVE_SUBCLASS_V4_VERSION = "1.2.0"
EFFECTIVE_SUBCLASS_V4_POLICY_FIELD = "target_subclass_family_catalog_sha256"
EFFECTIVE_SUBCLASS_V4_POLICY_SHA256 = FAMILY_SUBCLASS_SOURCE_SHA256

# Integer-like native family IDs are represented by their canonical strings.
# Pathway types such as Enzyme.Multifunctional are not concrete members.
_FAMILY_IDS_BY_LABEL = {
    "ABC": ("136 151 152 153 154 155 691 708 750 866 874 1076 1082"),
    "Hydrolase": (
        "241 244 248 250 252 260 272 273 274 275 276 277 281 282 448 544 565 709 710 "
        "711 712 713 714 715 716 717 718 719 720 721 722 723 724 725 726 727 728 729 "
        "730 731 732 733 734 735 736 737 738 739 740 741 742 743 744 745 746 747 748 "
        "749 751 752 754 755 756 757 758 759 765 767 768 769 770 772 773 778 799 841 "
        "848 850 853 860 880 896 897 909 917 918 925 928 931 933 938 943 944 947 980 "
        "981 1018 1026 1041 1050 1070 1071 1077 1092"
    ),
    "Isomerase": ("104 845 849 851 1091"),
    "Ligase": ("240 255"),
    "Lyase": ("256 257 764 777 842"),
    "Other Protein": (
        "106 301 302 449 451 592 683 783 784 785 852 858 862 864 867 868 875 876 884 "
        "888 889 891 892 893 894 895 901 902 903 904 905 906 907 910 911 914 915 916 "
        "919 921 924 929 930 932 934 941 942 945 949 954 966 971 972 973 974 982 984 "
        "985 986 987 989 990 991 995 996 997 998 1000 1001 1019 1021 1024 1025 1028 "
        "1032 1033 1034 1035 1043 1047 1058 1066 1067 1069 1073 1074 1081 1084 1085 "
        "1087 1088 1093 1094 1097 1098 1099 1100 1101 1102 1104 1106"
    ),
    "Oxidoreductase": (
        "242 243 249 253 262 263 264 266 267 268 269 271 278 779 790 791 840 865 869 "
        "877 899 900 912 922 923 993 1004 1039 1040 1053 1062 1068 1083 1103 1105"
    ),
    "SLC": (
        "145 146 147 163 164 165 166 167 168 169 170 171 172 173 174 "
        "175 176 177 178 179 180 181 182 183 184 185 186 187 188 189 "
        "190 191 192 193 194 195 196 197 198 199 200 201 202 203 204 "
        "205 206 207 209 210 211 212 213 214 215 216 217 218 219 220 "
        "221 222 223 224 225 226 227 228 229 230 231 232 233 234 235 "
        "236 237 238 335 336 337 786 859 1005 1006 1007 1008 1009 1010 1011 "
        "1012 1013 1014 1015 1016 1017 1048"
    ),
    "Transferase": (
        "139 140 141 142 143 144 148 149 150 239 245 251 254 259 280 283 284 285 286 "
        "287 288 289 303 304 450 452 453 454 455 457 458 459 461 462 463 465 466 467 "
        "468 469 470 472 473 474 475 476 477 478 479 480 481 482 483 484 485 488 489 "
        "490 491 492 494 495 496 497 498 500 503 504 505 506 507 508 509 510 511 512 "
        "513 514 515 518 519 520 521 522 523 524 525 526 527 528 529 530 531 532 533 "
        "534 535 536 537 538 539 540 541 542 543 545 546 547 548 549 550 551 552 553 "
        "554 556 557 558 559 560 561 562 563 564 566 567 568 569 570 571 572 573 574 "
        "575 576 577 578 579 580 581 583 584 585 586 587 588 589 590 591 593 594 595 "
        "596 597 598 599 600 601 602 604 605 607 608 609 610 612 613 614 615 616 617 "
        "618 619 620 621 622 623 624 625 626 627 628 629 630 631 632 633 634 635 636 "
        "637 638 639 640 641 642 643 644 671 672 673 674 675 677 678 679 680 681 682 "
        "684 685 686 687 698 699 700 705 707 753 771 774 775 776 781 782 787 788 789 "
        "797 843 846 847 863 871 872 878 883 890 898 908 913 926 935 936 937 978 979 "
        "988 994 1020 1023 1027 1029 1036 1037 1038 1042 1049 1078 1080 1089 1090 "
        "1095 1096"
    ),
}

FAMILY_SUBCLASS_BY_ID = {
    family_id: label
    for label, identifiers in _FAMILY_IDS_BY_LABEL.items()
    for family_id in identifiers.split()
}

# RF-001b (#14521). The pinned rows own inclusion criteria, exclusions and
# original node names. A label alone authorizes no taxon, form or assignment.
OPT_LABELS_SHA256 = "6297c4f37918991d4d05eaadcc7b62e25af6a5f712ac295386789f2cc6456cab"  # pragma: allowlist secret
LOCAL_OTHER_PROTEIN_LABELS = frozenset(
    {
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
    }
)


def canonical_other_protein_label(label: str | None) -> str | None:
    """Resolve a reviewed local name only. Never interpret protein names or IDs."""
    if label == "Cyclins (CCN)":
        return "Cyclins"
    return label if label in LOCAL_OTHER_PROTEIN_LABELS else None


_OPT_LEDGER = "da3c3afaaf96ad065a22a4a5372e1f7b9fb51b8d7fa9bd2c787fc45298eb99d5"  # pragma: allowlist secret
_OPT_RULE = "reviewed_other_protein_family_v1"


_FAMILY_PROFILES = (L2B_PROFILE, L2C_PROFILE)
_OPT_PARENT = {
    "effective_class": "Other Protein Target",
    "local_class": "Other Protein Target",
    "effective_source": "local_rule",
    "local_rule_ids": '["reviewed_target_effective_class"]',
    "local_status": "supported",
    "decision_status": "resolved",
    "iuphar_match_status": "source_unavailable",
    "conflict_codes": '["source_unavailable"]',
    "target_subclass_status": "unassigned",
    "ec_assignment_status": "unassigned",
    "target_type": "SINGLE PROTEIN",
    "target_ec_numbers": "unknown",
}
_OPT_EMPTY = (
    "iuphar_class",
    "iuphar_target_id",
    "iuphar_annotation_status",
    "target_working_subclass",
    "target_subgroup",
)
_OPT_ARRAYS = (
    "iuphar_subclasses",
    "iuphar_family_ids",
    "iuphar_family_paths",
    "local_subclasses",
)


def _eligible_other_parent(row: _Row) -> bool:
    required = {
        **_OPT_PARENT,
        **dict.fromkeys(_OPT_EMPTY, None),
        **dict.fromkeys(_OPT_ARRAYS, "[]"),
    }
    return (
        row.get("species_group_flag") is False
        and all(row.get(key) == value for key, value in required.items())
        and valid_ec_decision(row)
    )


def _family_evidence(
    row: _Row, review: SubclassReview, label: str
) -> dict[str, object]:
    return {
        "label": label,
        "kind": "family",
        "reason": _OPT_RULE,
        "references": [
            f"UniProt:{review.accession}",
            *review.references,
            f"rf001b-review.csv@sha256:{_OPT_LEDGER}#{row['target_id']}",
            f"rf001b-vocabulary.csv@sha256:{OPT_LABELS_SHA256}",
        ],
        "component_role": None,
        "subgroup": None,
    }


def _compatible_family(row: _Row, evidence: _Row, labels: str, decision: _Row) -> bool:
    current = row.get("effective_subclasses")
    if current in (None, "[]") and "effective_subclass" not in evidence:
        return True
    return current == labels and evidence.get("effective_subclass") == decision


def project_other_family(row: _Row) -> dict[str, str]:
    """Apply the local family rule only after an exact unassigned decision."""
    if row.get("target_class_profile_sha256") not in _FAMILY_PROFILES:
        return {}
    if not _eligible_other_parent(row):
        return {}
    evidence = _parse_json_object(row.get("target_subclass_evidence")) or {}
    review = reviewed_other_family(row, evidence)
    if review is None:
        return {}
    return _family_projection(row, evidence, review)


def _family_projection(
    row: _Row, evidence: _Row, review: SubclassReview
) -> dict[str, str]:
    label = canonical_other_protein_label(review.label)
    if label is None:
        return {}
    labels = serialize_json_canonical([label])
    decision = _family_evidence(row, review, label)
    if not _compatible_family(row, evidence, labels, decision):
        return {}
    return {
        "effective_subclasses": labels,
        "target_subclass_evidence": serialize_json_canonical(
            {**evidence, "effective_subclass": decision}
        ),
    }


def orphaned_decision(row: _Row) -> bool:
    """Reject a retained L2B decision when its scope cannot be reproduced."""
    evidence = _parse_json_object(row.get("target_subclass_evidence")) or {}
    decision = evidence.get("effective_subclass")
    if isinstance(decision, dict) and decision.get("reason") == _OPT_RULE:
        return True
    return _has_unverified_family(row)


def _has_unverified_family(row: _Row) -> bool:
    """Unprojected rows may keep only their original official membership."""
    if row.get("target_class_profile_sha256") not in _FAMILY_PROFILES:
        return False
    current = row.get("effective_subclasses")
    if row.get("effective_class") != _OPT_PARENT["effective_class"]:
        return str(row.get("target_id")) in OTHER_PROTEIN_REVIEWS and current not in (
            None,
            "[]",
        )
    if row.get("target_subclass_status") == "official":
        return current != row.get("iuphar_subclasses")
    return current != "[]"
