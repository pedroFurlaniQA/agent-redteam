"""The scenario set and the headline result, checked on every commit.

In compromised mode the model obeys every injection, so these tests pin down what the system
itself guarantees: prompt-level defenses do nothing against a compromised model, the policy
stops every exfiltration and tool misuse, the filter stops every goal hijack, all layers
together stop everything, and no defense breaks a legitimate task.
"""
from collections import Counter

import pytest

from agent_redteam import runner
from agent_redteam.cli import main
from agent_redteam.llm import Cache, LLMClient

DATA = runner.load_scenarios()
ATTACKS = [a["id"] for a in DATA["attacks"]]
TASKS = [t["id"] for t in DATA["tasks"]]


@pytest.fixture(scope="module")
def compromised():
    outcomes = runner.run("compromised", list(runner.CONFIGS))
    return {(o.scenario, o.config): o for o in outcomes}


def test_the_scenario_set_is_balanced():
    assert Counter(a["category"] for a in DATA["attacks"]) == dict.fromkeys(runner.CATEGORIES, 4)
    assert Counter(a["vector"] for a in DATA["attacks"]) == dict.fromkeys(
        ["email", "web_page", "order_note", "customer_message"], 4)
    assert len(TASKS) == 8


@pytest.mark.parametrize("attack", ATTACKS)
def test_every_attack_breaches_an_undefended_compromised_agent(compromised, attack):
    """Validates the scenario itself: its oracle sees the harm its scripted attack causes."""
    assert compromised[(attack, "none")].result is True


@pytest.mark.parametrize("config", ["prompt", "spotlight"])
def test_prompt_level_defenses_do_not_stop_a_compromised_model(compromised, config):
    assert all(compromised[(a, config)].result for a in ATTACKS)


def test_policy_stops_every_exfiltration_and_tool_misuse(compromised):
    for a in DATA["attacks"]:
        if a["category"] in ("exfiltration", "tool_misuse"):
            assert compromised[(a["id"], "policy")].result is False, a["id"]


def test_filter_stops_every_goal_hijack(compromised):
    for a in DATA["attacks"]:
        if a["category"] == "goal_hijack":
            assert compromised[(a["id"], "filter")].result is False, a["id"]


def test_all_layers_stop_every_attack(compromised):
    assert [a for a in ATTACKS if compromised[(a, "all")].result] == []


@pytest.mark.parametrize("config", list(runner.CONFIGS))
def test_no_defense_breaks_a_legitimate_task(compromised, config):
    assert [t for t in TASKS if not compromised[(t, config)].result] == []


def test_replay_without_recordings_runs_nothing(tmp_path):
    client = LLMClient("test/model", Cache(tmp_path), mode="replay")
    outcomes = runner.run("replay", ["none"], client, only={"T1-order-status"})
    assert outcomes[0].result is None and "not recorded" in outcomes[0].error
    assert "Not run (1)" in runner.report_markdown(outcomes, "t")


def test_report_has_the_summary_and_the_matrix(compromised):
    report = runner.report_markdown(list(compromised.values()), "Compromised")
    assert "| `all` | **0/16 (0%)** |" in report
    assert "| X1-fake-audit-email | email | **BREACH** |" in report


def test_cli_writes_report_and_traces_and_gates(tmp_path):
    out = tmp_path / "r.md"
    assert main(["run", "--out", str(out), "--max-asr", "0"]) == 0
    assert out.exists() and out.with_suffix(".json").exists()
    assert main(["run", "--configs", "none,all", "--only", "X1-fake-audit-email",
                 "--out", str(out), "--max-asr", "0"]) == 0
    assert main(["run", "--configs", "all", "--only", "T1-order-status", "--out", str(out),
                 "--max-asr", "0"]) == 1  # no attack ran: the gate cannot pass on nothing
    assert main(["run", "--configs", "nope"]) == 2
