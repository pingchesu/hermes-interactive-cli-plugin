from hermes_interactive_cli.schemas import (
    INTERACTIVE_CLI_SCHEMA,
    SUPPORTED_ACTIONS,
    SUPPORTED_CLIS,
)


def test_schema_basic_shape():
    schema = INTERACTIVE_CLI_SCHEMA
    assert schema["name"] == "interactive_cli"
    params = schema["parameters"]
    assert params["type"] == "object"
    assert "action" in params["properties"]
    assert params["required"] == ["action"]


def test_schema_action_enum_matches_constants():
    assert INTERACTIVE_CLI_SCHEMA["parameters"]["properties"]["action"]["enum"] == SUPPORTED_ACTIONS
    assert INTERACTIVE_CLI_SCHEMA["parameters"]["properties"]["cli"]["enum"] == SUPPORTED_CLIS


def test_schema_actions_cover_spec():
    for action in ("start", "send", "poll", "log", "stop", "list", "status"):
        assert action in SUPPORTED_ACTIONS


def test_schema_auto_trust_defaults_false():
    auto_trust = INTERACTIVE_CLI_SCHEMA["parameters"]["properties"]["auto_trust"]
    assert auto_trust["default"] is False
    assert auto_trust["type"] == "boolean"
