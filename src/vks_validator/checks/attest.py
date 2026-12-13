"""OPS and PHY: attestation records, and freshness of the bundled compatibility file."""

from __future__ import annotations

from datetime import date

from ..model import Outcome, failed, judge, passed
from ..registry import check
from ..runner import Context


def _attested(check_id: str, ctx: Context) -> Outcome:
    record = ctx.policy.attestations.get(check_id)
    expected = "An attestation record with owner, date, evidence and an expiry in the future"
    if record is None:
        return failed("No attestation record found", [
            "Add a YAML file to policy.attestations_dir; see examples/attestations/."], expected)
    evidence = [f"owner: {record.owner}", f"date: {record.date}", f"evidence: {record.evidence}",
                f"expires: {record.expires}", f"file: {record.source}"]
    if record.expires < ctx.policy.today:
        return failed(f"Attestation expired on {record.expires}", evidence, expected)
    return passed(f"Attested by {record.owner} on {record.date}, valid until {record.expires}", evidence, expected)


def _register(check_id: str) -> None:
    def run(ctx: Context) -> Outcome:
        return _attested(check_id, ctx)

    run.__name__ = f"attestation_{check_id.lower().replace('-', '_')}"
    check(check_id)(run)


for _id in ("OPS-01", "OPS-02", "OPS-03", "OPS-04", "PHY-01", "PHY-02", "PHY-03", "PHY-04"):
    _register(_id)


@check("OPS-05")
def compatibility_file_age(ctx: Context) -> Outcome:
    limit = int(ctx.t("matrix_max_age_days"))
    as_of = date.fromisoformat(str(ctx.matrix.get("as_of", "1970-01-01")))
    age = (ctx.policy.today - as_of).days
    problems: list[str] = []
    if not ctx.matrix.get("authoritative"):
        problems.append("the matrix in use is the shipped SAMPLE (authoritative: false), not curated from Broadcom interoperability data")
    if age > limit:
        problems.append(f"the matrix is {age} days old")
    notes = ["No vulnerability scanner database is bundled in this image, so there is none to age-check."]
    return judge(problems, f"Compatibility matrix is authoritative, as of {as_of} ({age} days)", "{n} compatibility file finding(s)",
                 notes=notes, expected=f"Matrix marked authoritative and at most {limit} days old")
