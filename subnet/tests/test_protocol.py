import pytest
from pydantic import ValidationError

from quantsnare.protocol import (
    EndpointResponses,
    Probe,
    ProbeResult,
    ProbeSuite,
    Verdicts,
    decode_verdicts,
    encode_verdicts,
)

LABELS = [f"ep-{i:02d}" for i in range(1, 21)]


def test_verdict_roundtrip_and_size():
    v = Verdicts(round_id=12, p={l: round(i / 19, 3) for i, l in enumerate(LABELS)})
    b = encode_verdicts(v)
    assert len(b) <= 512
    assert decode_verdicts(b) == v
    v2 = Verdicts(round_id=3, p={l: 0.123456 for l in LABELS})
    assert decode_verdicts(encode_verdicts(v2)).p["ep-01"] == 0.123


def test_verdicts_reject_bad_values():
    with pytest.raises(ValidationError):
        Verdicts(round_id=1, p={"ep-01": 1.5})
    with pytest.raises(ValidationError):
        Verdicts(round_id=1, p={"ep-01": float("nan")})
    with pytest.raises(ValueError):
        decode_verdicts(b"not json")


def test_probe_suite_limits():
    ok = Probe(id="p", messages=[{"role": "user", "content": "hi"}], max_tokens=32)
    assert len(ProbeSuite(probes=[ok] * 8).probes) == 8
    with pytest.raises(ValidationError):
        ProbeSuite(probes=[ok] * 9)
    big = {"role": "user", "content": "x" * 4001}
    with pytest.raises(ValidationError):
        ProbeSuite(probes=[Probe(id="b", messages=[big], max_tokens=8)])
    with pytest.raises(ValidationError):
        Probe(id="m", messages=[{"role": "user", "content": "hi"}], max_tokens=65)


def test_endpoint_responses_accepts_unavailable():
    r = EndpointResponses(
        round_id=1, reveal_round=99,
        results={
            "ep-01": [ProbeResult(text="a", tokens=["a"], logprobs=[[("a", -0.1)]])],
            "ep-02": [{"status": "unavailable"}],
        },
    )
    assert r.results["ep-02"][0].status == "unavailable"
    again = EndpointResponses.model_validate_json(r.model_dump_json())
    assert again == r


def _probe(messages, max_tokens=8):
    return Probe(id="p", messages=messages, max_tokens=max_tokens)


U = {"role": "user", "content": "hi"}


@pytest.mark.parametrize("messages", [
    [{**U, "name": "x"}],
    [{**U, "tools": []}],
    [{"role": "tool", "content": "hi"}],
    [{"role": "user", "content": ["a"]}],
    [{"role": "user", "content": {"a": 1}}],
    [U] * 17,
    [],
    [{"role": "user", "content": "\n" * 3000}],  # 3000 chars raw, ~6000 serialized
])
def test_probe_rejects_bad_messages(messages):
    with pytest.raises(ValidationError):
        _probe(messages)


@pytest.mark.parametrize("n", [0, 65])
def test_probe_rejects_bad_max_tokens(n):
    with pytest.raises(ValidationError):
        _probe([U], n)


def test_probe_and_suite_forbid_extras():
    with pytest.raises(ValidationError):
        Probe(id="p", messages=[U], max_tokens=8, tools=[])
    with pytest.raises(ValidationError):
        ProbeSuite(probes=[], extra=1)
    assert len(_probe([U] * 16).messages) == 16
