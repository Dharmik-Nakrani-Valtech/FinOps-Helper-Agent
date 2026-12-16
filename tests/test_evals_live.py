"""Live evals: the golden questions answered by the REAL model, checked by the same rules as the offline run.

Opt-in because it makes model calls (cost, and needs Google credentials). It is skipped unless FINOPS_EVAL_LIVE=1.
Data is the synthetic test doubles from fakes.py; nothing from a customer project is read or sent.

    export FINOPS_EVAL_LIVE=1
    export GOOGLE_GENAI_USE_VERTEXAI=TRUE GOOGLE_CLOUD_PROJECT=<PLATFORM_PROJECT_ID> GOOGLE_CLOUD_LOCATION=global
    export FINOPS_MODEL=<model id>            # optional; defaults to the app's model
    gcloud auth application-default login
    pytest tests/test_evals_live.py -q                  # all cases
    pytest tests/test_evals_live.py -q -k top-cost      # one case

A model answer varies from run to run, so a failure is a signal to read the message and the tool calls, not
proof of a bug; a case that fails every time points at a prompt or tool-description problem.
"""

import os

import pytest

from eval_cases import CASES, EvalCase
from eval_lib import check_case, describe_calls, run_case
from finops_agent.config import model_name

pytestmark = [
    pytest.mark.live_eval,
    pytest.mark.skipif(os.environ.get("FINOPS_EVAL_LIVE") != "1", reason="live evals are opt-in: FINOPS_EVAL_LIVE=1"),
]


@pytest.mark.parametrize("case", CASES, ids=lambda c: c.id)
def test_live_model_matches_the_golden_case(case: EvalCase):
    trace = run_case(model_name(), case.question)
    problems = check_case(case, trace)
    assert not problems, (
        f"{case.id}: {'; '.join(problems)}\n"
        f"agent={trace.agent!r} calls=[{describe_calls(trace)}]\n"
        f"answer:\n{trace.answer}"
    )
