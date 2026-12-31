"""ERC delta semantics: a baseline multi-object warning that only loses members
is not a new warning; anything that gains an object is."""

from changepilot.verifier import _absorb_subset_residuals, _issue_delta
from changepilot.compare import diff_states
from changepilot.state import DrcIssue, ProjectState


def _issue(objects, *, rule="ATTRMATCHCODE", severity="warn", page="P13", domain="erc"):
    return {
        "domain": domain,
        "rule": rule,
        "severity": severity,
        "objects": list(objects),
        "key": f"{domain}|{rule}|{severity}|" + ",".join(sorted(objects)),
        "page": page,
        "explanation": "",
    }


def test_shrunk_baseline_warning_is_residual_not_new():
    before = [_issue(["a", "b", "c"])]
    after = [_issue(["a", "b"])]
    delta = _issue_delta(
        [DrcIssue.from_dict(x) for x in before], [DrcIssue.from_dict(x) for x in after]
    )
    assert len(delta["new"]) == 1 and len(delta["removed"]) == 1
    truly_new, remaining_removed, absorbed = _absorb_subset_residuals(delta["new"], delta["removed"])
    assert truly_new == []
    assert remaining_removed == []
    assert len(absorbed) == 1
    assert absorbed[0]["dropped_objects"] == ["c"]
    assert absorbed[0]["before_objects"] == 3 and absorbed[0]["after_objects"] == 2


def test_warning_gaining_an_object_still_counts_as_new():
    before = [_issue(["a", "b"])]
    after = [_issue(["a", "c"])]
    delta = _issue_delta(
        [DrcIssue.from_dict(x) for x in before], [DrcIssue.from_dict(x) for x in after]
    )
    truly_new, remaining_removed, absorbed = _absorb_subset_residuals(delta["new"], delta["removed"])
    assert len(truly_new) == 1 and truly_new[0]["rule"] == "ATTRMATCHCODE"
    assert len(remaining_removed) == 1
    assert absorbed == []


def test_superset_warning_is_new():
    before = [_issue(["a"])]
    after = [_issue(["a", "b"])]
    delta = _issue_delta(
        [DrcIssue.from_dict(x) for x in before], [DrcIssue.from_dict(x) for x in after]
    )
    truly_new, _, absorbed = _absorb_subset_residuals(delta["new"], delta["removed"])
    assert len(truly_new) == 1 and absorbed == []


def test_residual_requires_same_rule_severity_and_page():
    before = [_issue(["a", "b"], page="P8")]
    after = [_issue(["a"], page="P13")]
    delta = _issue_delta(
        [DrcIssue.from_dict(x) for x in before], [DrcIssue.from_dict(x) for x in after]
    )
    truly_new, remaining_removed, absorbed = _absorb_subset_residuals(delta["new"], delta["removed"])
    assert len(truly_new) == 1
    assert len(remaining_removed) == 1
    assert absorbed == []

    # severity change is never absorbed either
    before = [_issue(["a", "b"], severity="warn")]
    after = [_issue(["a"], severity="error")]
    delta = _issue_delta(
        [DrcIssue.from_dict(x) for x in before], [DrcIssue.from_dict(x) for x in after]
    )
    truly_new, _, absorbed = _absorb_subset_residuals(delta["new"], delta["removed"])
    assert len(truly_new) == 1 and absorbed == []


def test_one_baseline_warning_absorbs_at_most_one_residual():
    before = [_issue(["a", "b", "c"])]
    after = [_issue(["a", "b"]), _issue(["a", "c"])]
    delta = _issue_delta(
        [DrcIssue.from_dict(x) for x in before], [DrcIssue.from_dict(x) for x in after]
    )
    truly_new, remaining_removed, absorbed = _absorb_subset_residuals(delta["new"], delta["removed"])
    assert len(absorbed) == 1
    assert len(truly_new) == 1
    assert remaining_removed == []


def _state_with_erc(objects):
    return ProjectState.from_dict(
        {
            "project": {"uuid": "u", "name": "t"},
            "erc": [
                {
                    "domain": "erc",
                    "rule": "ATTRMATCHCODE",
                    "severity": "warn",
                    "objects": list(objects),
                    "page": "P13",
                    "payload": {},
                }
            ],
        }
    )


def test_diff_states_absorbs_shrunk_baseline_erc_warning():
    d = diff_states(_state_with_erc(["a", "b", "c"]), _state_with_erc(["a", "b"]))
    assert d["erc"]["new"] == []
    assert len(d["erc"]["changed_existing"]) == 1
    assert d["erc"]["changed_existing"][0]["dropped_objects"] == ["c"]
    assert d["strict_passed"] is True
    assert d["strict_violations"] == []


def test_diff_states_still_flags_erc_with_a_new_object():
    d = diff_states(_state_with_erc(["a", "b"]), _state_with_erc(["a", "c"]))
    assert len(d["erc"]["new"]) == 1
    assert d["strict_passed"] is False
    assert d["strict_violations"] == ["new_erc=1"]
