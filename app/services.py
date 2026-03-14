from __future__ import annotations

from sqlalchemy.orm import Session
from sqlalchemy import case, func, or_, select
from app.models import TestRun, TestResult, TestCase


def create_run(db: Session, branch: str | None) -> int:
    run = TestRun(branch=branch)
    db.add(run)
    db.commit()
    db.refresh(run)
    return run.id


def create_case(db: Session, external_id: str, name: str, owner: str | None, is_quarantined: bool) -> tuple[int, str]:
    case = TestCase(
        external_id=external_id,
        name=name,
        owner=owner,
        is_quarantined=is_quarantined,
    )
    db.add(case)
    db.commit()
    db.refresh(case)
    return case.id, case.external_id


def _insert_result_once(
    db: Session,
    run_id: int,
    test_external_id: str,
    status: str,
    duration_ms: int | None,
    error_message: str | None,
) -> None:
    r = TestResult(
        run_id=run_id,
        test_external_id=test_external_id,
        status=status,
        duration_ms=duration_ms,
        error_message=error_message,
    )
    db.add(r)


def post_results(db: Session, run_id: int, items: list[dict]) -> int:
    inserted = 0

    for item in items:
        _insert_result_once(
            db,
            run_id=run_id,
            test_external_id=item["testExternalId"],
            status=item["status"],
            duration_ms=item.get("durationMs"),
            error_message=item.get("errorMessage"),
        )
        inserted += 1
    db.commit()
    return inserted


def get_result_by_index(db: Session, run_id: int, index: int) -> TestResult:
    results = db.execute(
        select(TestResult).where(TestResult.run_id == run_id).order_by(TestResult.id.asc())
    ).scalars().all()

    if len(results) <= index:
        raise IndexError("Index out of bounds")
    return results[index]


def compute_flaky(
    db: Session,
    window: int,
    min_fail_rate: float,
    owner: str | None,
    include_quarantined: bool,
    limit: int,
    offset: int,
) -> list[dict]:
    if window <= 0:
        return []

    recent_runs = (
        select(TestRun.id)
        .order_by(TestRun.created_at.desc())
        .limit(window)
        .cte("recent_runs")
    )
    total_runs = func.count().label("total_runs")
    failed_count = func.count(case((TestResult.status == "failed", 1))).label("failed_count")
    passed_count = func.count(case((TestResult.status == "passed", 1))).label("passed_count")
    skipped_count = func.count(case((~TestResult.status.in_(["failed", "passed"]), 1))).label("skipped_count")
    fail_rate = (failed_count * 1.0 / total_runs).label("fail_rate")

    aggregated_stats = (
        select(
            TestResult.test_external_id.label("test_external_id"),
            total_runs,
            failed_count,
            passed_count,
            skipped_count,
            fail_rate,
        )
        .where(TestResult.run_id.in_(select(recent_runs.c.id)))
        .group_by(TestResult.test_external_id)
        .having(fail_rate >= min_fail_rate)
        .cte("aggregated_stats")
    )

    conds = []
    if owner is not None:
        conds.append(TestCase.owner == owner)

    if not include_quarantined:
        conds.append(or_(TestCase.is_quarantined.is_(False), TestCase.is_quarantined.is_(None)))

    query = (
        select(
            aggregated_stats.c.test_external_id,
            TestCase.name,
            TestCase.owner,
            TestCase.is_quarantined,
            aggregated_stats.c.failed_count,
            aggregated_stats.c.passed_count,
            aggregated_stats.c.skipped_count,
            aggregated_stats.c.total_runs,
            aggregated_stats.c.fail_rate,
        )
        .select_from(
            aggregated_stats.outerjoin(
                TestCase,
                TestCase.external_id == aggregated_stats.c.test_external_id,
            )
        )
        .where(*conds)
        .order_by(aggregated_stats.c.fail_rate.desc(), aggregated_stats.c.total_runs.desc())
        .limit(limit)
        .offset(offset)
    )

    rows = db.execute(query).fetchall()

    return [
        {
            "testExternalId": row[0],
            "name": row[1],
            "owner": row[2],
            "isQuarantined": row[3],
            "failedCount": row[4],
            "passedCount": row[5],
            "skippedCount": row[6],
            "totalRuns": row[7],
            "failRate": row[8],
        }
        for row in rows
    ]