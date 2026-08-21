import json
import os
import uuid
from datetime import datetime, timezone

import boto3


table = boto3.resource("dynamodb").Table(os.environ["TABLE_NAME"])

EXPECTED_TOOL_NAME = "create_bug_report"
REQUIRED_FIELDS = ("description", "stepsToReproduce", "environment")


def lambda_handler(event, context):
    """Handle both Agents Classic and AgentCore Gateway requests."""
    print("EVENT:", json.dumps(event, indent=2, default=str))

    if _is_agents_classic_event(event):
        return _handle_agents_classic(event)

    return _handle_agentcore_gateway(event, context)


def _is_agents_classic_event(event):
    """Return True when the event uses the Agents Classic format."""
    return (
        isinstance(event, dict)
        and event.get("messageVersion") == "1.0"
        and "function" in event
    )


def _handle_agents_classic(event):
    """Process an Agents Classic function invocation."""
    if event.get("function") != EXPECTED_TOOL_NAME:
        return _classic_response(
            event,
            {
                "error": "unsupported_tool",
                "message": f"Unsupported tool: {event.get('function')}",
            },
        )

    parameters = event.get("parameters") or []
    body = {
        parameter.get("name"): parameter.get("value")
        for parameter in parameters
        if isinstance(parameter, dict) and parameter.get("name") is not None
    }

    result = _create_ticket(body)
    return _classic_response(event, result)


def _handle_agentcore_gateway(event, context):
    """Process an AgentCore Gateway direct JSON invocation."""
    if not isinstance(event, dict):
        return {
            "error": "invalid_request",
            "message": "The tool input must be a JSON object.",
        }

    tool_name = _get_agentcore_tool_name(context)
    if tool_name and tool_name != EXPECTED_TOOL_NAME:
        return {
            "error": "unsupported_tool",
            "message": f"Unsupported tool: {tool_name}",
        }

    return _create_ticket(event)


def _get_agentcore_tool_name(context):
    """Read the visible AgentCore tool name from the Lambda context."""
    try:
        custom = context.client_context.custom or {}
        visible_name = custom.get("bedrockAgentCoreToolName", "")
        if "___" in visible_name:
            return visible_name.split("___", 1)[1]
        return visible_name
    except (AttributeError, TypeError):
        return ""


def _create_ticket(body):
    """Validate the required fields and persist a bug-report ticket."""
    description = str(body.get("description") or "").strip()
    steps = str(body.get("stepsToReproduce") or "").strip()
    environment = str(body.get("environment") or "").strip()

    values = {
        "description": description,
        "stepsToReproduce": steps,
        "environment": environment,
    }
    missing_fields = [field for field in REQUIRED_FIELDS if not values[field]]

    if missing_fields:
        return {
            "error": "missing_required_fields",
            "missingFields": missing_fields,
            "message": (
                "Collect the missing information before creating the ticket: "
                + ", ".join(missing_fields)
            ),
        }

    ticket_id = str(uuid.uuid4())
    item = {
        "ticketId": ticket_id,
        "description": description,
        "stepsToReproduce": steps,
        "environment": environment,
        "status": "OPEN",
        "createdAt": datetime.now(timezone.utc).isoformat(),
    }
    table.put_item(Item=item)

    return {"ticketId": ticket_id, "status": "OPEN"}


def _classic_response(event, result):
    """Return a response using the Agents Classic contract."""
    return {
        "messageVersion": "1.0",
        "response": {
            "actionGroup": event.get("actionGroup"),
            "function": event.get("function"),
            "functionResponse": {
                "responseBody": {"TEXT": {"body": json.dumps(result)}}
            },
        },
    }
