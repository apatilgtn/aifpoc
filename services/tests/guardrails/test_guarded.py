import asyncio
import json
import logging

import pytest

from guardrails import Answer, CallContext, GuardrailTimeout, TTLCache, guarded

CTX = CallContext(caller="apim", user="user@contoso.test", correlation_id="corr-1")


def make_op(calls, rows, sleep=0.0, **kw):
    @guarded("azure_platform", "list_resources", ttl_seconds=60, cache=TTLCache(), **kw)
    async def op(ctx, **params):
        calls.append(params)
        if sleep:
            await asyncio.sleep(sleep)
        return rows, "Azure Resource Graph", "subscription:sub-1"

    return op


async def test_guarded_returns_answer_and_caches():
    calls = []
    op = make_op(calls, [{"name": "a"}])
    first = await op(CTX, rg="rg1")
    second = await op(CTX, rg="rg1")
    assert isinstance(first, Answer)
    assert first.from_cache is False
    assert second.from_cache is True
    assert len(calls) == 1
    assert first.source == "Azure Resource Graph"
    assert first.scope == "subscription:sub-1"


async def test_guarded_different_params_not_cached():
    calls = []
    op = make_op(calls, [{"name": "a"}])
    await op(CTX, rg="rg1")
    await op(CTX, rg="rg2")
    assert len(calls) == 2


async def test_guarded_timeout():
    op = make_op([], [], sleep=1.0, timeout_s=0.1)
    with pytest.raises(GuardrailTimeout):
        await op(CTX)


async def test_guarded_masks_and_truncates():
    rows = [{"conn": "Password=hunter2;"}] + [{"name": "x" * 50} for _ in range(2000)]
    op = make_op([], rows)
    answer = await op(CTX)
    assert answer.masked.count >= 1
    assert "hunter2" not in json.dumps(answer.model_dump(mode="json"))
    assert answer.truncated is True
    assert answer.next.startswith("offset=")


async def test_guarded_empty_rows_is_normal_answer():
    answer = await make_op([], [])(CTX)
    assert answer.data == []
    assert answer.truncated is False


async def test_guarded_writes_audit_line(caplog):
    caplog.set_level(logging.INFO, logger="audit")
    await make_op([], [{"name": "a"}])(CTX)
    records = [r for r in caplog.records if r.name == "audit"]
    assert len(records) == 1
    line = json.loads(records[0].getMessage())
    for key in ["caller", "user", "correlation_id", "domain", "operation",
                "cache_hit", "rows", "masked_count", "duration_ms"]:
        assert key in line
    assert line["correlation_id"] == "corr-1"
    assert line["operation"] == "list_resources"


def _audit(caplog):
    return [json.loads(r.getMessage()) for r in caplog.records if r.name == "audit"]


def make_failing(exc, write=False, **kw):
    @guarded("jira", "create_issue", ttl_seconds=0, cache=TTLCache(), write=write, **kw)
    async def op(ctx, **params):
        raise exc

    return op


# R5: every exit path is audited, and writes record the attempt first
async def test_guarded_audits_failures(caplog):
    caplog.set_level(logging.INFO, logger="audit")
    with pytest.raises(RuntimeError):
        await make_failing(RuntimeError("boom"))(CTX)
    lines = _audit(caplog)
    assert lines[-1]["outcome"] == "error"
    assert lines[-1]["error"] == "RuntimeError"
    assert "boom" not in json.dumps(lines)


async def test_guarded_audits_timeouts(caplog):
    caplog.set_level(logging.INFO, logger="audit")
    with pytest.raises(GuardrailTimeout):
        await make_op([], [], sleep=1.0, timeout_s=0.05)(CTX)
    assert _audit(caplog)[-1]["outcome"] == "timeout"


async def test_guarded_write_records_attempt_then_outcome(caplog):
    caplog.set_level(logging.INFO, logger="audit")

    @guarded("jira", "create_issue", ttl_seconds=0, cache=TTLCache(), write=True)
    async def op(ctx, **params):
        return [{"key": "OPS-1"}], "Jira", "site:x"

    await op(CTX, project="OPS")
    lines = _audit(caplog)
    assert [l["outcome"] for l in lines] == ["attempt", "success"]
    assert lines[0]["operation_id"] == lines[1]["operation_id"]


async def test_guarded_write_timeout_is_unknown(caplog):
    caplog.set_level(logging.INFO, logger="audit")

    @guarded("jira", "create_issue", ttl_seconds=0, cache=TTLCache(), write=True, timeout_s=0.05)
    async def op(ctx, **params):
        await asyncio.sleep(1)

    with pytest.raises(GuardrailTimeout):
        await op(CTX)
    assert _audit(caplog)[-1]["outcome"] == "unknown"


async def test_guarded_partial_rows_audited_as_partial(caplog):
    caplog.set_level(logging.INFO, logger="audit")

    @guarded("jira", "transition_issue", ttl_seconds=0, cache=TTLCache(), write=True)
    async def op(ctx, **params):
        return [{"key": "OPS-1", "outcome": "partial"}], "Jira", "site:x"

    await op(CTX)
    assert _audit(caplog)[-1]["outcome"] == "partial"
