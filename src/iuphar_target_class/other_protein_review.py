"""Frozen record and form identities for the candidate local protein-group policy."""

from __future__ import annotations

from dataclasses import dataclass


@dataclass(frozen=True, slots=True)
class ReviewedProtein:
    accession: str
    component: str
    form: str
    target_name: str
    group: str
    hold: str | None
    entry_version: int
    sequence_sha256: str
    uniprot_sha256: str
    chembl_sha256: str


REVIEWED_PROTEINS = {
    "CHEMBL1783": ReviewedProtein(
        "P15692",
        "74",
        "Vascular endothelial growth factor A, long form",
        "Vascular endothelial growth factor A, long form",
        "Growth factors",
        "long_precursor_role_unresolved",
        279,
        "e2e37cb8956473db663196cc55b7336f68505552863364417d19cdb9aa1e0b78",  # pragma: allowlist secret
        "fe400b289236b59dc0f3299a11fc3a32f6045d2fa70d5222bdd1ac45f08a2f87",  # pragma: allowlist secret
        "15b7c5735224a22fa181e8023ee28fd27e7b8a1724925d589576af7d38a60229",  # pragma: allowlist secret
    ),
    "CHEMBL2108": ReviewedProtein(
        "O60563",
        "450",
        "Cyclin-T1",
        "Cyclin-T1",
        "Cyclins",
        None,
        235,
        "7cddb9224d8365b7b8cacec7ab8d651735abffb63fbe3ee06b6c0c99ae9ca842",  # pragma: allowlist secret
        "9d8f81452ccc44b9569a5c21dfd271d3f86605126fc05bc4c734a6260062fbea",  # pragma: allowlist secret
        "50a50da52cbe39281ca849a41a98c5804628a2978910d46015afe804529c4d02",  # pragma: allowlist secret
    ),
    "CHEMBL2120": ReviewedProtein(
        "P05230",
        "462",
        "Fibroblast growth factor 1",
        "Fibroblast growth factor 1",
        "Growth factors",
        None,
        261,
        "43a542f95ef320006f30650d76938cf42b281b6594d78e5744e914f7ac2b55af",  # pragma: allowlist secret
        "8f6995bfcd74e587e9c3368171a7caea907eb71a05f86c25b42019098e90ee6c",  # pragma: allowlist secret
        "1c1c89f4ab93a16ae301a0facff471546f80a6395cd660cbedf89e3df2201e0e",  # pragma: allowlist secret
    ),
    "CHEMBL2139": ReviewedProtein(
        "P24592",
        "481",
        "Insulin-like growth factor-binding protein 6",
        "Insulin-like growth factor-binding protein 6",
        "Growth factor-binding proteins",
        None,
        230,
        "59325579f22cafcf428628519223f03e6e86ea49f21ebf7c26f33e2a949dd1cb",  # pragma: allowlist secret
        "85ae2875b0b266ff28a321f2cf4d1efa7b67a5924a9519496266a8ac10c74596",  # pragma: allowlist secret
        "4eca447353476869cfe83d917e22e881e7772393f96379e243d430279f3d9d63",  # pragma: allowlist secret
    ),
    "CHEMBL2157": ReviewedProtein(
        "P10145",
        "499",
        "Interleukin-8",
        "Interleukin-8",
        "Chemokines",
        None,
        256,
        "5bf71a3f94a1fbf95b03cc89afcf2c71c866f23917cba1a3b8f668321cca098c",  # pragma: allowlist secret
        "5b4faf09b963a21fc3bf0f51c6f20c53ea228a7d9f4b98b7dbf661d3e04a2993",  # pragma: allowlist secret
        "365f0c24c709e22c5141f6e4572167a6cbb940f4825a9d8ca5788b9ae7e18fb7",  # pragma: allowlist secret
    ),
    "CHEMBL2165": ReviewedProtein(
        "P51946",
        "506",
        "Cyclin-H",
        "Cyclin-H",
        "Cyclins",
        None,
        237,
        "bc686519268242e29eb923bac86b1a0d4c48f72f3bc884e800aa844bd1c993ae",  # pragma: allowlist secret
        "29b4ca2c8ad4a7564f3b623846b132c93849537070f5adda48f753bd08184123",  # pragma: allowlist secret
        "1813238bf6a90d06b7562c295c7ed53e02402c34ba8cf7b88870892f9285215b",  # pragma: allowlist secret
    ),
    "CHEMBL2388": ReviewedProtein(
        "Q9UDW1",
        "730",
        "Cytochrome b-c1 complex subunit 9",
        "Cytochrome b-c1 complex subunit 9",
        "Structural and regulatory complex subunits",
        "parent_class_unconfirmed",
        195,
        "2736f746a9c6e0bb516e131ae38a4bf7ef29f86f8059339735f8507ae8f2e3ac",  # pragma: allowlist secret
        "284cc2922d52f7d67b25d13c2953ff9ca42bd2764edb91d263ebc36c91c60267",  # pragma: allowlist secret
        "b2c20b7566c3c58569bf5b5345802034e2a42cfbf92482154c818eb99bffc306",  # pragma: allowlist secret
    ),
    "CHEMBL2582": ReviewedProtein(
        "P20248",
        "918",
        "Cyclin-A2",
        "Cyclin-A2",
        "Cyclins",
        None,
        240,
        "c9cf5ce451551420b05c33b17d1e1a69c5bd55854578c48d3a9facb85b092d72",  # pragma: allowlist secret
        "37295b7a98f232e5336d9454fb83d7a689036bf432552ffbb127849e10a5477b",  # pragma: allowlist secret
        "5c362d5199b13b1cf540903c80ac77c3fa68a6db08271c1784ce97d9a00609f6",  # pragma: allowlist secret
    ),
    "CHEMBL2632": ReviewedProtein(
        "P04439",
        "969",
        "HLA class I histocompatibility antigen, A alpha chain",
        "HLA class I histocompatibility antigen, A alpha chain",
        "MHC class I antigen presentation",
        "parent_class_unconfirmed",
        227,
        "7b02f3d954c7c3f2e4745b0e62dbcfaf734b97c45b3e54edc23b1a72d30ca8ad",  # pragma: allowlist secret
        "4ff64b87d2e85008f5351272866ce7bfdb41451a077dee68056eb4798e782884",  # pragma: allowlist secret
        "44c4d82689de4da9e34318a7ff2cc253ed20c6521ffa00c649d5217cb49e06fd",  # pragma: allowlist secret
    ),
    "CHEMBL3460": ReviewedProtein(
        "P79483",
        "1781",
        "HLA class II histocompatibility antigen, DR beta 3 chain",
        "HLA class II histocompatibility antigen, DR beta 3 chain",
        "MHC class II antigen presentation",
        "parent_class_unconfirmed",
        186,
        "064762d50bc984bba1b5849dc5de5b1b6d5b932e31ec361aae254123a1b01123",  # pragma: allowlist secret
        "8979d15bff82809989d49541b87b738e195d0bf880067355fd26f01ce892ae98",  # pragma: allowlist secret
        "0be6eccd0be92ca618659b35382262bc51e804037364ec7923228611847c9810",  # pragma: allowlist secret
    ),
    "CHEMBL3610": ReviewedProtein(
        "P24385",
        "34",
        "G1/S-specific cyclin-D1",
        "G1/S-specific cyclin-D1",
        "Cyclins",
        "parent_class_unconfirmed",
        249,
        "e4d347c11b0569608066e36f7f033d7acab8e314176cf69b48c011a7eb55c432",  # pragma: allowlist secret
        "253575e480f5a9aef90da3af9c714ffc8be7836bdc56d6472f8bd11e14cd3ef3",  # pragma: allowlist secret
        "2e57d1ce4efd8e4f7cdeed858b7d2c9053272d8e5bef0fa7605854b6bb33cc60",  # pragma: allowlist secret
    ),
}
