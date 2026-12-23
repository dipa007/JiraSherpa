from jira_sherpa.integrations.jira.mcp_adapter import _extract_changelog_entries, _normalize_issue


def test_normalize_issue_unwraps_mcp_atlassian_story_points_and_unassigned():
    raw = {
        "id": "10003",
        "key": "SHERPA-1",
        "summary": "Verify Stripe webhooks",
        "status": {"name": "In Progress"},
        "issue_type": {"name": "Story"},
        "priority": {"name": "High"},
        "assignee": {"display_name": "Unassigned"},
        "labels": ["Backend"],
        "created": "2026-12-23 12:42:11 India Standard Time",
        "updated": "2026-12-23 13:44:10 India Standard Time",
        "customfield_10016": {"value": 5.0},
    }
    issue = _normalize_issue(raw)
    assert issue.story_points == 5.0
    assert issue.assignee is None
    assert issue.created_at.year == 2026


def test_extract_changelog_entries_parses_status_transitions():
    raw = [
        {
            "issue_key": "SHERPA-5",
            "changelogs": [
                {
                    "created": "2026-12-23 13:45:43 India Standard Time",
                    "author": {"display_name": "Swag2"},
                    "items": [
                        {"field": "status", "from_string": "In Progress", "to_string": "Done"}
                    ],
                }
            ],
        }
    ]
    parsed = _extract_changelog_entries(raw)
    assert len(parsed["SHERPA-5"]) == 1
    assert parsed["SHERPA-5"][0]["to"] == "Done"