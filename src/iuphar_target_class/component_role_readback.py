"""TC-RF-215 logical assertions, resolved independently of the leaf hierarchy."""

from __future__ import annotations

from collections import defaultdict
from collections.abc import Mapping
from dataclasses import dataclass

from .component_role_profile import Component, ComponentRoleProfile, _component_forms

ROLES = frozenset(
    {
        "catalytic",
        "regulatory",
        "pore_forming",
        "auxiliary",
        "binding",
        "adaptor",
        "scaffold",
        "unknown",
    }
)
IDENTITY = (
    "target_id",
    "entity_id",
    "taxonomy_id",
    "target_class_profile_sha256",
    "effective_class",
    "effective_subclasses",
    "target_subgroup",
)


@dataclass(frozen=True, slots=True)
class Member:
    """One component object, including its independently specified form."""

    component: Component
    form: str


@dataclass(frozen=True, slots=True)
class ComplexReview:
    """An explicit complex identifier binds the complete reviewed assembly."""

    target_id: str
    taxon: str
    version: str
    complex_id: str
    members: frozenset[Member]
    reference: str
    roles: tuple[tuple[str, str], ...]


@dataclass(frozen=True, slots=True)
class Assertion:
    """The disjoint subject types prevent a whole-complex role becoming a chain role."""

    target_id: str
    taxon: str
    version: str
    subject: Member | str
    role: str


Links = dict[Assertion, frozenset[tuple[str, str]]]


def _check_roles(roles: tuple[tuple[str, str], ...], reference: str) -> None:
    names = {name for name, _ in roles}
    if not names or not names <= ROLES or ("unknown" in names and len(names) != 1):
        raise ValueError("incompatible roles")
    if not reference.strip() or any(not reason.strip() for _, reason in roles):
        raise ValueError("missing role evidence or unknown reason")


def _subject_forms(row: Mapping[str, object]) -> dict[Component, str | None]:
    """Validate cardinality independently of the role vocabulary."""
    forms = _component_forms(row["target_components"])
    if len({obj.component_id for obj in forms}) != len(forms):
        raise ValueError("ambiguous component identity")
    if row.get("target_type") == "SINGLE PROTEIN":
        if len(forms) != 1:
            raise ValueError("unexpected component count")
    elif row.get("target_type") != "PROTEIN COMPLEX" or len(forms) < 2:
        raise ValueError("unsupported assembly")
    return forms


def _verify_assembly(
    assembly: ComplexReview,
    row: Mapping[str, object],
    forms: Mapping[Component, str | None],
    target: str,
    taxon: str,
    version: str,
) -> None:
    """Require a named assembly and all of its reviewed forms."""
    if (
        row.get("target_type") != "PROTEIN COMPLEX"
        or not assembly.complex_id.strip()
        or assembly.complex_id != row.get("complex_id")
        or assembly.version != version
        or assembly.target_id != target
        or assembly.taxon != taxon
        or any(not isinstance(form, str) or not form.strip() for form in forms.values())
        or assembly.members
        != frozenset(Member(obj, form) for obj, form in forms.items() if form)
    ):
        raise ValueError("inapplicable complex review")


def role_links(
    profile: ComponentRoleProfile,
    row: Mapping[str, object],
    assembly: ComplexReview | None = None,
) -> Links:
    """Bind original objects before any independent array filtering or leaf collapse."""
    projection = profile.project(row)
    taxon = projection.decision.taxon
    target = str(row["target_id"])
    links: dict[Assertion, set[tuple[str, str]]] = defaultdict(set)
    if not projection.component_role_refs and assembly is None:
        return {}
    if projection.decision.reason != "ACCEPT_ROLE":
        raise ValueError("withheld assembly")
    if not profile.version.strip() or not taxon.isdecimal() or not target.strip():
        raise ValueError("incomplete role subject")
    forms = _subject_forms(row)
    for review in projection.component_role_refs:
        _check_roles(review.roles, review.reference)
        member = Member(review.component, review.form)
        for name, reason in review.roles:
            key = Assertion(target, taxon, profile.version, member, name)
            links[key].add((review.reference, reason))
    if assembly is not None:
        _verify_assembly(assembly, row, forms, target, taxon, profile.version)
        _check_roles(assembly.roles, assembly.reference)
        for name, reason in assembly.roles:
            key = Assertion(target, taxon, profile.version, assembly.complex_id, name)
            links[key].add((assembly.reference, reason))
    return {key: frozenset(refs) for key, refs in links.items()}


def restore_links(
    profile: ComponentRoleProfile,
    original: Mapping[str, object],
    silver: Mapping[str, object],
    gold: Mapping[str, object],
    assembly: ComplexReview | None = None,
) -> Links:
    """Gold omits component objects. Require its matching qualified Silver row."""
    source = {
        k.removeprefix("chembl.target."): v
        for k, v in silver.items()
        if k.startswith("chembl.target.")
    }
    if any(row.get("component_role_ref") is not None for row in (silver, gold)):
        raise ValueError("unverified role reference")
    for field in IDENTITY:
        if field not in original or any(
            field not in row or row[field] != original[field] for row in (source, gold)
        ):
            raise ValueError(f"changed identity or projection: {field}")
        if field in silver and silver[field] != original[field]:
            raise ValueError(f"conflicting Silver projection: {field}")
    if not original["entity_id"] or any(
        source.get(k) != original.get(k) for k in ("target_type", "complex_id")
    ):
        raise ValueError("changed target subject")
    if _component_forms(source.get("target_components")) != _component_forms(
        original.get("target_components")
    ):
        raise ValueError("changed component identity or form")
    restored = role_links(profile, source, assembly)
    if restored != role_links(profile, original, assembly):
        raise ValueError("changed assertions")
    return restored
