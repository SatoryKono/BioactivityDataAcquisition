"""Run the canonical multi-viewport Grafana browser-render evidence matrix."""

from __future__ import annotations

import argparse
import hashlib
import json
import sys
from dataclasses import dataclass, replace
from datetime import UTC, datetime
from pathlib import Path

from scripts.engineering.common.repo_paths import resolve_output_path

if __package__ in {None, ""}:
    repo_root = Path(__file__).resolve().parents[4]
    repo_root_str = str(repo_root)
    if repo_root_str not in sys.path:
        sys.path.insert(0, repo_root_str)

from bioetl.infrastructure.storage.support.atomic_ops import atomic_write_text
from scripts.ops.observability.grafana import (
    capture_acceptance,
    capture_provenance,
    rerender_grafana_screenshots as rerender,
)

DEFAULT_OUTPUT_DIR = Path("reports/observability/grafana/render-matrix")
STANDARD_VIEWPORTS = ((1366, 768), (1440, 900), (1920, 1080))
# Narrow first-screen viewport profiles (F-10); viewport capture only.
NARROW_VIEWPORTS = ((900, 768),)
KIOSK_VIEWPORTS = ((2560, 1440), (3840, 2160))
THEMES = ("dark", "light")
# Operator-header v3 acceptance (#14704): dashboard-area widths × zoom × theme.
# Heights keep the established 16:10 / 16:9 capture surfaces used by RF-005.
OPERATOR_HEADER_VIEWPORTS = ((1280, 800), (1440, 900), (1920, 1080), (2560, 1440))
OPERATOR_HEADER_ZOOMS = (100, 125, 150, 200)
OPERATOR_HEADER_DASHBOARD_PROFILES = ("native", "adaptive")
OPERATOR_HEADER_BASE_COMBINATIONS = (
    5
    * len(OPERATOR_HEADER_VIEWPORTS)
    * len(OPERATOR_HEADER_ZOOMS)
    * len(THEMES)
    * len(OPERATOR_HEADER_DASHBOARD_PROFILES)
)
_RENDER_MANIFEST = "render-manifest.json"


@dataclass(frozen=True)
class RenderProfile:
    name: str
    width: int
    height: int
    theme: str
    capture_surface: str = "viewport"
    kiosk_mode: str = "off"
    expand_collapsed_rows: bool = False
    browser_zoom: int = 100


def build_profiles(*, include_kiosk: bool = True) -> tuple[RenderProfile, ...]:
    """Return the required standard, narrow, full-surface, kiosk, and repeat groups."""
    profiles = [
        RenderProfile(
            name=f"{width}x{height}-{theme}",
            width=width,
            height=height,
            theme=theme,
        )
        for width, height in STANDARD_VIEWPORTS
        for theme in THEMES
    ]
    profiles.extend(
        RenderProfile(
            name=f"{width}x{height}-{theme}",
            width=width,
            height=height,
            theme=theme,
            capture_surface="viewport",
        )
        for width, height in NARROW_VIEWPORTS
        for theme in THEMES
    )
    profiles.extend(
        RenderProfile(
            name=f"{width}x{height}-{theme}-full",
            width=width,
            height=height,
            theme=theme,
            capture_surface="full",
            expand_collapsed_rows=True,
        )
        for width, height in STANDARD_VIEWPORTS
        for theme in THEMES
    )
    profiles.extend(
        RenderProfile(
            name=f"1366x768-{theme}-zoom-200",
            width=1366,
            height=768,
            theme=theme,
            browser_zoom=200,
        )
        for theme in THEMES
    )
    profiles.append(
        RenderProfile(
            name="1440x900-dark-repeat",
            width=1440,
            height=900,
            theme="dark",
        )
    )
    if include_kiosk:
        profiles.extend(
            RenderProfile(
                name=f"{width}x{height}-{theme}-kiosk",
                width=width,
                height=height,
                theme=theme,
                kiosk_mode="full",
            )
            for width, height in KIOSK_VIEWPORTS
            for theme in THEMES
        )
    return tuple(profiles)


def build_operator_header_profiles() -> tuple[RenderProfile, ...]:
    """Return the 32 viewport/theme/zoom groups for one dashboard profile.

    Five shipped boards × Native/Adaptive × these groups equal the 320 base
    combinations required by #14704. Capture stays on the viewport surface so
    the recorded CSS viewport matches the requested dashboard area after zoom.
    """
    return tuple(
        RenderProfile(
            name=f"{width}x{height}-{theme}-zoom-{zoom}",
            width=width,
            height=height,
            theme=theme,
            capture_surface="viewport",
            browser_zoom=zoom,
        )
        for width, height in OPERATOR_HEADER_VIEWPORTS
        for theme in THEMES
        for zoom in OPERATOR_HEADER_ZOOMS
    )


def _profile_argv(
    profile: RenderProfile,
    *,
    output_dir: Path,
    timeout_seconds: float,
    uids: tuple[str, ...],
    dashboard_profile: str,
) -> list[str]:
    argv = [
        "--output-dir",
        str(output_dir / profile.name),
        "--width",
        str(profile.width),
        "--height",
        str(profile.height),
        "--theme",
        profile.theme,
        "--fallback",
        "playwright",
        "--timeout-seconds",
        str(timeout_seconds),
        "--capture-surface",
        profile.capture_surface,
        "--kiosk-mode",
        profile.kiosk_mode,
        "--browser-zoom",
        str(profile.browser_zoom),
        "--dashboard-profile",
        dashboard_profile,
    ]
    argv.append(
        "--expand-collapsed-rows"
        if profile.expand_collapsed_rows
        else "--no-expand-collapsed-rows"
    )
    if uids:
        argv.extend(["--uids", *uids])
    return argv


def _read_manifest(path: Path) -> dict[str, object]:
    payload = json.loads(path.read_text(encoding="utf-8"))
    if not isinstance(payload, dict):
        raise RuntimeError(f"{path} must contain a JSON object")
    return payload


def _geometry_by_uid(manifest: dict[str, object]) -> dict[str, object]:
    dashboards = manifest.get("dashboards")
    if not isinstance(dashboards, list):
        return {}
    return {
        str(item["uid"]): item.get("layoutGeometry")
        for item in dashboards
        if isinstance(item, dict) and isinstance(item.get("uid"), str)
    }


def compare_repeat_geometry(
    baseline: dict[str, object], repeat: dict[str, object]
) -> dict[str, object]:
    """Compare stable layout geometry while ignoring live panel values."""
    baseline_geometry = _geometry_by_uid(baseline)
    repeat_geometry = _geometry_by_uid(repeat)
    differences: list[str] = []
    for uid in sorted(set(baseline_geometry) | set(repeat_geometry)):
        if baseline_geometry.get(uid) != repeat_geometry.get(uid):
            differences.append(uid)
    return {
        "status": "ok" if not differences else "error",
        "baseline_group": "1440x900-dark",
        "repeat_group": "1440x900-dark-repeat",
        "different_dashboard_uids": differences,
        "comparison": "exact stable geometry; live values excluded",
    }


ACTIVE_MATRICES = {"active", "active-extended"}


def build_active_profiles(*, extended: bool) -> tuple[RenderProfile, ...]:
    """Seven dashboards for each requested theme, size and actual tab zoom."""
    sizes = STANDARD_VIEWPORTS + KIOSK_VIEWPORTS if extended else STANDARD_VIEWPORTS[:1]
    return tuple(
        RenderProfile(
            f"{w}x{h}-{theme}-zoom-{zoom}-full",
            w,
            h,
            theme,
            capture_surface="full",
            expand_collapsed_rows=True,
            browser_zoom=zoom,
        )
        for w, h in sizes
        for theme in THEMES
        for zoom in (OPERATOR_HEADER_ZOOMS if extended else (100, 200))
    )


def _parse_args(argv: list[str] | None = None) -> argparse.Namespace:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--output-dir", type=Path, default=DEFAULT_OUTPUT_DIR)
    parser.add_argument("--timeout-seconds", type=float, default=120.0)
    parser.add_argument("--uids", nargs="*", default=())
    parser.add_argument("--base-url", default=rerender.DEFAULT_BASE_URL)
    parser.add_argument(
        "--adaptive-base-url",
        help="Independent Adaptive Grafana instance for --dashboard-profile both",
    )
    parser.add_argument("--range-from", required=True)
    parser.add_argument("--range-to", required=True)
    parser.add_argument("--variable", action="append", default=[])
    parser.add_argument("--profiles", nargs="*")
    parser.add_argument("--kiosk-mode", choices=("off", "full", "tv"), default="full")
    parser.add_argument(
        "--include-kiosk",
        action=argparse.BooleanOptionalAction,
        default=True,
    )
    parser.add_argument(
        "--dashboard-profile",
        choices=("native", "adaptive", "both"),
        default="native",
        help="Dashboard JSON profile forwarded to the renderer (default: native).",
    )
    parser.add_argument(
        "--matrix",
        choices=("rf005", "operator-header-v3", "active", "active-extended"),
        default="rf005",
        help=(
            "rf005 keeps the existing release matrix; operator-header-v3 selects "
            "the #14704 1280/1440/1920/2560 × 100/125/150/200 × theme groups. "
            "active and active-extended verify all seven boards in both instances."
        ),
    )
    args = parser.parse_args(argv)
    if args.dashboard_profile == "both" and (
        not args.adaptive_base_url
        or args.adaptive_base_url.rstrip("/") == args.base_url.rstrip("/")
    ):
        parser.error("both requires distinct Native and Adaptive URLs")
    if args.matrix in ACTIVE_MATRICES and (
        args.dashboard_profile != "both" or args.uids or args.profiles
    ):
        parser.error(
            "active matrices require both profiles and all seven UIDs without filters"
        )
    if args.matrix in ACTIVE_MATRICES:
        _add_default_selectors(args.variable)
    return args


def _add_default_selectors(variables: list[str]) -> None:
    """Request the defaults Grafana would otherwise add to the browser URL."""
    supplied = {value.partition("=")[0].strip() for value in variables}
    for selector in ("workflow", "pipeline", "run_type", "run_id"):
        if selector not in supplied:
            default = "-" if selector == "run_id" else "$__all"
            variables.append(f"{selector}={default}")


def _matrix_consistency(
    output_dir: Path, profiles: tuple[RenderProfile, ...]
) -> dict[str, object]:
    baseline_path = output_dir / "1440x900-dark" / _RENDER_MANIFEST
    repeat_path = output_dir / "1440x900-dark-repeat" / _RENDER_MANIFEST
    if baseline_path.exists() and repeat_path.exists():
        return compare_repeat_geometry(
            _read_manifest(baseline_path), _read_manifest(repeat_path)
        )
    if not {"1440x900-dark", "1440x900-dark-repeat"}.issubset(
        {profile.name for profile in profiles}
    ):
        return {
            "status": "not-applicable",
            "reason": "repeat comparison is outside the explicitly selected profile set",
        }
    return {
        "status": "not-checked",
        "reason": "required repeat groups did not both complete",
    }


def _selected_profiles(args: argparse.Namespace) -> tuple[RenderProfile, ...]:
    if args.matrix in ACTIVE_MATRICES:
        profiles = build_active_profiles(extended=args.matrix == "active-extended")
    elif args.matrix == "operator-header-v3":
        profiles = build_operator_header_profiles()
    else:
        profiles = build_profiles(include_kiosk=bool(args.include_kiosk))
        profiles = tuple(
            replace(profile, kiosk_mode=args.kiosk_mode) for profile in profiles
        )
    if args.profiles:
        unknown = set(args.profiles) - {profile.name for profile in profiles}
        if unknown:
            raise ValueError(f"Unknown profiles: {sorted(unknown)}")
        profiles = tuple(
            profile for profile in profiles if profile.name in args.profiles
        )
    return profiles


def _dashboard_profiles(requested: str) -> tuple[str, ...]:
    if requested == "both":
        return OPERATOR_HEADER_DASHBOARD_PROFILES
    return (requested,)


def _css_viewports_from_manifest(manifest_path: Path) -> dict[str, object]:
    if not manifest_path.is_file():
        return {}
    payload = _read_manifest(manifest_path)
    dashboards = payload.get("dashboards")
    if not isinstance(dashboards, list):
        return {}
    recorded: dict[str, object] = {}
    for item in dashboards:
        if not isinstance(item, dict) or not isinstance(item.get("uid"), str):
            continue
        layout = (
            item.get("layoutFit") if isinstance(item.get("layoutFit"), dict) else {}
        )
        browser = (
            item.get("browserState")
            if isinstance(item.get("browserState"), dict)
            else {}
        )
        recorded[str(item["uid"])] = {
            "cssViewport": layout.get("cssViewport") or browser.get("layoutViewport"),
            "devicePixelRatio": layout.get("devicePixelRatio")
            or browser.get("devicePixelRatio"),
            "browser_zoom": (payload.get("requested") or {}).get("browser_zoom")
            if isinstance(payload.get("requested"), dict)
            else None,
        }
    return recorded


def _profile_root(output_dir: Path, dashboard_profile: str, profile_count: int) -> Path:
    if profile_count > 1:
        return output_dir / dashboard_profile
    return output_dir


def _immutable_manifest_path(manifest_path: Path) -> Path:
    if not manifest_path.exists():
        return manifest_path
    return manifest_path.parent / str(
        _read_manifest(manifest_path)["immutable_manifest"]
    )


def _verify_active_group(
    path: Path, profile: RenderProfile, dashboard_profile: str, base_url: str
) -> list[str]:
    if not path.is_file():
        return ["missing immutable manifest"]
    raw = path.read_bytes()
    manifest = json.loads(raw)
    expected = (
        profile.width,
        profile.height,
        profile.theme,
        profile.browser_zoom,
        "full",
    )
    errors = capture_acceptance.active_capture_errors(
        manifest, dashboard_profile, expected
    )
    if manifest.get("base_url", "").rstrip("/") != base_url.rstrip("/"):
        errors.append("wrong Grafana instance")
    revision = rerender._git_capture_source().get("commit_sha")
    if not isinstance(revision, str) or not revision:
        return [*errors, "missing source commit"]
    report = capture_provenance.verify_capture(
        path,
        repo_root=rerender._repo_root(),
        expected_commit=revision,
        manifest_bytes=raw,
    )
    errors.extend(report["errors"])
    for item in report["dashboards"]:
        errors.extend(f"{item['uid']}: {error}" for error in item["errors"])
    return errors


def _render_one_profile(
    args: argparse.Namespace,
    profile: RenderProfile,
    *,
    output_dir: Path,
    profile_root: Path,
    dashboard_profile: str,
) -> dict[str, object]:
    base_url = (
        args.adaptive_base_url
        if dashboard_profile == "adaptive" and args.adaptive_base_url
        else args.base_url
    )
    uids = tuple(str(uid) for uid in args.uids)
    if args.matrix not in ACTIVE_MATRICES and not uids:
        uids = tuple(sorted(capture_acceptance.SHIPPED_DASHBOARD_UIDS))
    render_args = _profile_argv(
        profile,
        output_dir=profile_root,
        timeout_seconds=float(args.timeout_seconds),
        uids=uids,
        dashboard_profile=dashboard_profile,
    )
    render_args.extend(
        [
            "--base-url",
            base_url,
            "--range-from",
            args.range_from,
            "--range-to",
            args.range_to,
            "--occurrence-id",
            f"{output_dir.name}-{dashboard_profile}-{profile.name}",
        ]
    )
    if args.matrix == "operator-header-v3" or args.matrix in ACTIVE_MATRICES:
        render_args.append("--native-browser-zoom")
    for variable in args.variable:
        render_args.extend(["--var", variable])
    code = rerender.main(render_args)
    manifest_path = _immutable_manifest_path(
        profile_root / profile.name / _RENDER_MANIFEST
    )
    errors = (
        _verify_active_group(manifest_path, profile, dashboard_profile, base_url)
        if args.matrix in ACTIVE_MATRICES
        else []
    )
    viewports = _css_viewports_from_manifest(manifest_path)
    return {
        "name": profile.name,
        "dashboard_profile": dashboard_profile,
        "covered_uids": sorted(viewports),
        "capture_errors": errors,
        "exit_code": code,
        "manifest": str(manifest_path),
        "manifest_sha256": hashlib.sha256(manifest_path.read_bytes()).hexdigest()
        if manifest_path.is_file()
        else None,
        "css_viewports": viewports,
    }


def _matrix_consistency_for(
    args: argparse.Namespace,
    output_dir: Path,
    dashboard_profiles: tuple[str, ...],
    profiles: tuple[RenderProfile, ...],
) -> dict[str, object]:
    if args.matrix != "rf005":
        return {
            "status": "not-applicable",
            "reason": "No RF-005 repeat group for this matrix",
        }
    consistency_root = _profile_root(
        output_dir, dashboard_profiles[0], len(dashboard_profiles)
    )
    return _matrix_consistency(consistency_root, profiles)


def _matrix_status(
    results: list[dict[str, object]],
    expected_results: int,
    consistency: dict[str, object],
) -> str:
    complete = len(results) == expected_results and all(
        item["exit_code"] == 0
        and item["manifest_sha256"]
        and not item.get("capture_errors")
        for item in results
    )
    if complete and consistency.get("status") in {"ok", "not-applicable"}:
        return "ok"
    return "error"


def main(argv: list[str] | None = None) -> int:
    args = _parse_args(argv)
    output_dir = resolve_output_path(Path(args.output_dir))
    output_dir.mkdir(parents=True, exist_ok=True)
    profiles = _selected_profiles(args)
    dashboard_profiles = _dashboard_profiles(str(args.dashboard_profile))
    results: list[dict[str, object]] = []
    for dashboard_profile in dashboard_profiles:
        profile_root = _profile_root(
            output_dir, dashboard_profile, len(dashboard_profiles)
        )
        profile_root.mkdir(parents=True, exist_ok=True)
        for profile in profiles:
            results.append(
                _render_one_profile(
                    args,
                    profile,
                    output_dir=output_dir,
                    profile_root=profile_root,
                    dashboard_profile=dashboard_profile,
                )
            )

    consistency = _matrix_consistency_for(
        args, output_dir, dashboard_profiles, profiles
    )
    status = _matrix_status(
        results, len(profiles) * len(dashboard_profiles), consistency
    )
    matrix_manifest = {
        "generated_at": datetime.now(tz=UTC).isoformat(),
        "status": status,
        "scope": "selected-profiles" if args.profiles or args.uids else "full-matrix",
        "expected_active_captures": (
            len(capture_acceptance.ACTIVE_DASHBOARD_UIDS)
            * len(profiles)
            * len(dashboard_profiles)
            if args.matrix in ACTIVE_MATRICES
            else None
        ),
        "matrix": args.matrix,
        "dashboard_profile": str(args.dashboard_profile),
        "dashboard_profiles": list(dashboard_profiles),
        "expected_profiles": [profile.name for profile in profiles],
        "operator_header_base_combinations": (
            OPERATOR_HEADER_BASE_COMBINATIONS
            if args.matrix == "operator-header-v3"
            else None
        ),
        "profiles": results,
        "consistency": consistency,
        "backend_applicability": {
            "quarantine_explorer": {
                "state": "NOT_APPLICABLE",
                "reason": "Quarantine Explorer HTTP/UI surface is retired from shipping.",
            }
        },
    }
    atomic_write_text(
        output_dir / "matrix-manifest.json",
        json.dumps(matrix_manifest, indent=2) + "\n",
    )
    return 0 if status == "ok" else 1


if __name__ == "__main__":
    raise SystemExit(main())
