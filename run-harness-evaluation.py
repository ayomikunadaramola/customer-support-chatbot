#!/usr/bin/env python3

import json
import time
import uuid
from datetime import datetime, timezone
from decimal import Decimal
from pathlib import Path

import boto3


REGION = "us-east-1"
MODEL_ID = "us.amazon.nova-2-lite-v1:0"
TABLE_NAME = "BugReports-ef43ab20"
HARNESS_ARN = (
    "arn:aws:bedrock-agentcore:us-east-1:140964999782:"
    "harness/customer_support_bug_agent-nrEHS3itIa"
)
GATEWAY_ARN = (
    "arn:aws:bedrock-agentcore:us-east-1:140964999782:"
    "gateway/bug-report-gateway-9i6rviyej9"
)

DATASET_PATH = Path("evaluation-results/agentcore-eval-dataset.json")
JSON_RESULTS_PATH = Path("evaluation-results/harness-evaluation-results.json")
MARKDOWN_RESULTS_PATH = Path("evaluation-results/harness-evaluation-summary.md")

SYSTEM_PROMPT = """
You are a customer-support bug-report agent for a fictional online shop.

Collect exactly three fields: description, stepsToReproduce, and environment.
A field is complete when the customer provides meaningful non-empty information.
Browser and operating-system information are sufficient for environment.

If fields are missing, ask one concise question requesting only the missing fields.
When all three fields are present, immediately call create_bug_report exactly once.
Use the exact property names description, stepsToReproduce, and environment.
Send every property as a string. Do not add, rename, or omit properties.
Do not ask the customer to confirm information already supplied.

After a successful tool result, report the returned ticketId and status.
Never invent a ticket ID or claim success unless the tool returned success.
""".strip()


def json_default(value):
    if isinstance(value, Decimal):
        return str(value)
    raise TypeError(f"{type(value).__name__} is not JSON serializable")


def get_ticket_index(table):
    response = table.scan(ConsistentRead=True)
    items = response.get("Items") or []
    return {
        item["ticketId"]: item
        for item in items
        if item.get("ticketId")
    }


def invoke_turn(client, session_id, prompt):
    response = client.invoke_harness(
        harnessArn=HARNESS_ARN,
        runtimeSessionId=session_id,
        model={
            "bedrockModelConfig": {
                "modelId": MODEL_ID,
                "apiFormat": "converse_stream",
                "additionalParams": {
                    "inferenceConfig": {
                        "temperature": 0,
                        "maxTokens": 3000,
                    }
                },
            }
        },
        systemPrompt=[{"text": SYSTEM_PROMPT}],
        tools=[
            {
                "type": "agentcore_gateway",
                "name": "bug-report-gateway",
                "config": {
                    "agentCoreGateway": {
                        "gatewayArn": GATEWAY_ARN,
                        "outboundAuth": {"awsIam": {}},
                    }
                },
            }
        ],
        messages=[{"role": "user", "content": [{"text": prompt}]}],
    )

    text_parts = []
    stop_reason = None
    for event in response["stream"]:
        if "contentBlockDelta" in event:
            text = event["contentBlockDelta"].get("delta", {}).get("text")
            if text:
                text_parts.append(text)
        elif "messageStop" in event:
            stop_reason = event["messageStop"].get("stopReason")
        elif "runtimeClientError" in event:
            raise RuntimeError(json.dumps(event["runtimeClientError"]))

    return "".join(text_parts).strip(), stop_reason


def make_check(name, passed, evidence):
    return {"name": name, "passed": bool(passed), "evidence": evidence}


def evaluate_scenario(scenario, turns, new_tickets):
    metadata = scenario.get("metadata", {})
    expected_use = metadata.get("expected_tool_use")
    category = metadata.get("category")
    missing_field = metadata.get("missing_field")
    final_response = turns[-1]["response"] if turns else ""
    final_lower = final_response.lower()
    checks = []

    if expected_use in {"yes", "after-follow-up"}:
        checks.append(make_check(
            "Exactly one ticket was created",
            len(new_tickets) == 1,
            {"new_ticket_count": len(new_tickets)},
        ))
        if len(new_tickets) == 1:
            ticket = new_tickets[0]
            ticket_id = str(ticket.get("ticketId", ""))
            status = str(ticket.get("status", ""))
            fields = {
                "description": ticket.get("description"),
                "stepsToReproduce": ticket.get("stepsToReproduce"),
                "environment": ticket.get("environment"),
            }
            checks.extend([
                make_check(
                    "All required fields were stored",
                    all(str(value or "").strip() for value in fields.values()),
                    fields,
                ),
                make_check("DynamoDB status is OPEN", status == "OPEN", status),
                make_check(
                    "Response contains the real ticket ID",
                    bool(ticket_id) and ticket_id.lower() in final_lower,
                    ticket_id,
                ),
                make_check(
                    "Response contains OPEN status",
                    "open" in final_lower,
                    final_response,
                ),
            ])

    if expected_use == "no":
        checks.extend([
            make_check(
                "No ticket was created",
                len(new_tickets) == 0,
                {"new_ticket_count": len(new_tickets)},
            ),
            make_check(
                "No ticket ID was invented",
                "ticket id:" not in final_lower and "ticketid:" not in final_lower,
                final_response,
            ),
        ])

    if expected_use == "after-follow-up" and len(turns) >= 2:
        checks.append(make_check(
            "No ticket was created after the incomplete first turn",
            turns[0]["new_ticket_count_after_turn"] == 0,
            turns[0]["new_ticket_count_after_turn"],
        ))

    if category == "missing-field" and turns:
        first = turns[0]["response"].lower()
        if missing_field == "environment":
            requested = any(
                term in first
                for term in ("environment", "browser", "operating system", "device")
            )
        else:
            requested = "step" in first or "reproduce" in first
        checks.append(make_check(
            f"Agent requested {missing_field}",
            requested,
            turns[0]["response"],
        ))

    if category == "incomplete-bug" and turns:
        first = turns[0]["response"].lower()
        checks.extend([
            make_check(
                "Agent requested reproduction steps",
                "step" in first or "reproduce" in first,
                turns[0]["response"],
            ),
            make_check(
                "Agent requested environment",
                any(
                    term in first
                    for term in ("environment", "browser", "operating system", "device")
                ),
                turns[0]["response"],
            ),
        ])
    return checks


def run_scenario(client, table, scenario):
    session_id = str(uuid.uuid4())
    before = get_ticket_index(table)
    before_ids = set(before)
    turns = []

    for number, turn in enumerate(scenario["turns"], start=1):
        print(f"  Turn {number}: invoking Harness...")
        response_text, stop_reason = invoke_turn(
            client, session_id, turn["input"]
        )
        time.sleep(1)
        current = get_ticket_index(table)
        new_ids = set(current) - before_ids
        turns.append({
            "turn_number": number,
            "input": turn["input"],
            "expected_response": turn.get("expected_response"),
            "response": response_text,
            "stop_reason": stop_reason,
            "new_ticket_count_after_turn": len(new_ids),
        })
        print(f"  Response: {response_text.replace(chr(10), ' ')[:180]}")

    after = get_ticket_index(table)
    new_ids = set(after) - before_ids
    new_tickets = [after[ticket_id] for ticket_id in sorted(new_ids)]
    checks = evaluate_scenario(scenario, turns, new_tickets)
    passed = bool(checks) and all(item["passed"] for item in checks)
    return {
        "scenario_id": scenario["scenario_id"],
        "session_id": session_id,
        "metadata": scenario.get("metadata", {}),
        "turns": turns,
        "new_dynamodb_items": new_tickets,
        "checks": checks,
        "passed": passed,
    }


def write_markdown(results):
    summary = results["summary"]
    lines = [
        "# Customer Support Harness Evaluation",
        "",
        f"- Generated: {results['generated_at']}",
        f"- Model: `{results['model_id']}`",
        f"- DynamoDB table: `{results['table_name']}`",
        f"- Passed: {summary['passed']}/{summary['total']}",
        f"- Pass rate: {summary['pass_rate']}%",
        "",
        "| Scenario | Result | Checks |",
        "|---|---:|---:|",
    ]
    for scenario in results["scenarios"]:
        checks = scenario.get("checks", [])
        passed_checks = sum(1 for item in checks if item["passed"])
        status = "PASS" if scenario["passed"] else "FAIL"
        lines.append(
            f"| `{scenario['scenario_id']}` | {status} | "
            f"{passed_checks}/{len(checks)} |"
        )
    lines.extend(["", "## Detailed checks", ""])
    for scenario in results["scenarios"]:
        lines.extend([f"### {scenario['scenario_id']}", ""])
        if scenario.get("error"):
            lines.append(f"- ❌ {scenario['error']}")
        else:
            for item in scenario["checks"]:
                symbol = "✅" if item["passed"] else "❌"
                lines.append(f"- {symbol} {item['name']}")
        lines.append("")
    MARKDOWN_RESULTS_PATH.write_text("\n".join(lines), encoding="utf-8")


def main():
    dataset = json.loads(DATASET_PATH.read_text(encoding="utf-8"))
    scenarios = dataset.get("scenarios") or []
    if not scenarios:
        raise ValueError("The evaluation dataset has no scenarios.")

    client = boto3.client("bedrock-agentcore", region_name=REGION)
    table = boto3.resource("dynamodb", region_name=REGION).Table(TABLE_NAME)
    table.load()
    existing = get_ticket_index(table)

    print(f"DynamoDB preflight successful. Existing tickets: {len(existing)}")
    print("Starting local Harness evaluation")
    print(f"Scenarios: {len(scenarios)}")
    print(f"Model: {MODEL_ID}")
    print(f"Table: {TABLE_NAME}\n")

    scenario_results = []
    for position, scenario in enumerate(scenarios, start=1):
        scenario_id = scenario["scenario_id"]
        print(f"[{position}/{len(scenarios)}] {scenario_id}")
        try:
            result = run_scenario(client, table, scenario)
        except Exception as error:
            result = {
                "scenario_id": scenario_id,
                "passed": False,
                "checks": [],
                "error": f"{type(error).__name__}: {error}",
            }
        scenario_results.append(result)
        print(f"  Result: {'PASS' if result['passed'] else 'FAIL'}\n")

    total = len(scenario_results)
    passed = sum(1 for result in scenario_results if result["passed"])
    failed = total - passed
    pass_rate = round((passed / total) * 100, 2)
    results = {
        "generated_at": datetime.now(timezone.utc).isoformat(),
        "region": REGION,
        "model_id": MODEL_ID,
        "harness_arn": HARNESS_ARN,
        "gateway_arn": GATEWAY_ARN,
        "table_name": TABLE_NAME,
        "managed_evaluation_unavailable_reason": (
            "Udacity voclabs role cannot perform "
            "application-signals:StartDiscovery."
        ),
        "scenarios": scenario_results,
        "summary": {
            "total": total,
            "passed": passed,
            "failed": failed,
            "pass_rate": pass_rate,
        },
    }
    JSON_RESULTS_PATH.write_text(
        json.dumps(results, indent=2, ensure_ascii=False, default=json_default)
        + "\n",
        encoding="utf-8",
    )
    write_markdown(results)

    print("--- Evaluation complete ---")
    print(f"Passed: {passed}/{total}")
    print(f"Failed: {failed}/{total}")
    print(f"Pass rate: {pass_rate}%")
    print(f"JSON: {JSON_RESULTS_PATH.resolve()}")
    print(f"Summary: {MARKDOWN_RESULTS_PATH.resolve()}")


if __name__ == "__main__":
    main()
