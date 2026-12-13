"""Generate docs/CHECK-CATALOGUE.md from the check catalogue. Run after changing catalogue.yaml.

    python tools/gen_catalogue_doc.py            # write the file
    python tools/gen_catalogue_doc.py --check    # exit 1 when the file is out of date (used in CI)
"""

from __future__ import annotations

import sys
from pathlib import Path

from vks_validator.registry import DOMAINS, NOT_IMPLEMENTED, catalogue, implementations

TARGET = Path(__file__).resolve().parent.parent / "docs" / "CHECK-CATALOGUE.md"


def cell(text: str) -> str:
    return text.replace("|", "\\|").replace("\n", " ")


def render() -> str:
    cat, impl = catalogue(), implementations()
    lines = [
        "# Check catalogue",
        "",
        "Generated from `src/vks_validator/data/catalogue.yaml` by `tools/gen_catalogue_doc.py`. Do not edit by hand.",
        "",
        f"{len(cat)} checks in {len(DOMAINS)} domains; {len(impl)} are implemented in this release. "
        "A check that is not implemented is reported as SKIP with its reason and never changes the score.",
        "",
        "Columns: **Tier** T0 read-only, T1 creates canary objects, T2 disruptive. **Severity** weight: critical 5, "
        "major 3, minor 1. **Mode** automated, hybrid (uses a waiver or allowlist decision), attestation (a signed record). "
        "**Scope** site (once) or cluster (once per configured cluster).",
        "",
        "| Domain | Checks | Implemented |",
        "|---|---|---|",
    ]
    for prefix, name in DOMAINS.items():
        mine = [m for m in cat.values() if m.domain == prefix]
        lines.append(f"| [{prefix}](#{prefix.lower()}-{name.lower().replace(' ', '-')}) {name} | {len(mine)} | {sum(m.id in impl for m in mine)} |")
    for prefix, name in DOMAINS.items():
        lines += ["", f"## {prefix} {name}", "", "| ID | Check | Tier | Severity | Mode | Scope | Pass criterion | Status in this release |", "|---|---|---|---|---|---|---|---|"]
        for meta in (m for m in cat.values() if m.domain == prefix):
            state = "implemented" if meta.id in impl else f"SKIP: {meta.skip_reason or NOT_IMPLEMENTED}"
            lines.append(
                f"| {meta.id} | {cell(meta.title)} | {meta.tier.value} | {meta.severity.value} | {meta.mode.value} | "
                f"{meta.scope.value} | {cell(meta.expected)} | {cell(state)} |"
            )
        lines += ["", "Verify by hand and remediation:", ""]
        for meta in (m for m in cat.values() if m.domain == prefix and m.id in impl):
            lines.append(f"- **{meta.id}** verify: {meta.verify} Remediation: {meta.remediation}")
    return "\n".join(lines) + "\n"


def main() -> int:
    text = render()
    if "--check" in sys.argv:
        if not TARGET.exists() or TARGET.read_text(encoding="utf-8") != text:
            print(f"{TARGET} is out of date; run: python tools/gen_catalogue_doc.py", file=sys.stderr)
            return 1
        return 0
    TARGET.write_text(text, encoding="utf-8")
    print(f"wrote {TARGET}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
