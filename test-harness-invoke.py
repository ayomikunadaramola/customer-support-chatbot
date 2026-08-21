#!/usr/bin/env python3

import json
import uuid

import boto3
from botocore.exceptions import BotoCoreError, ClientError, EventStreamError


REGION = "us-east-1"

HARNESS_ARN = (
    "arn:aws:bedrock-agentcore:us-east-1:140964999782:"
    "harness/customer_support_bug_agent-nrEHS3itIa"
)

GATEWAY_ARN = (
    "arn:aws:bedrock-agentcore:us-east-1:140964999782:"
    "gateway/bug-report-gateway-9i6rviyej9"
)

MODEL_ID = "us.amazon.nova-2-lite-v1:0"

SYSTEM_PROMPT = """
You are a customer-support bug-report agent for a fictional online shop.

Collect exactly these three fields:

    1. description
    2. stepsToReproduce
    3. environment

    A field is complete when the customer supplies meaningful non-empty information
    for it.

    For environment, browser and operating-system information are sufficient.

    If one or more fields are missing, ask one concise follow-up question requesting
    only the missing fields.

    When all three fields are present, immediately call the create_bug_report tool
    exactly once.

    Use these exact property names in the tool request:

        description
        stepsToReproduce
        environment

        Send each property as a string. Do not add, rename, or omit properties.

        Do not ask the customer to confirm information already supplied.

        After the tool returns successfully, tell the customer the ticketId and status
        returned by the tool.

        Never invent a ticket ID or claim that a report was created unless the tool
        returned a successful result.
        """.strip()


def main():
    client = boto3.client("bedrock-agentcore", region_name=REGION)
    session_id = str(uuid.uuid4())
    prompt = "The website keeps crashing."

    print(f"Session ID: {session_id}")
    print(f"Model: {MODEL_ID}")
    print(f"Prompt: {prompt}")
    print("\nHarness response:\n")

    try:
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
            messages=[
                {
                    "role": "user",
                    "content": [{"text": prompt}],
                }
            ],
        )

        response_text_parts = []
        stop_reason = None

        for event in response["stream"]:
            if "contentBlockDelta" in event:
                delta = event["contentBlockDelta"].get("delta", {})

                if "text" in delta:
                    text = delta["text"]
                    response_text_parts.append(text)
                    print(text, end="", flush=True)

                elif "messageStop" in event:
                    stop_reason = event["messageStop"].get("stopReason")

                elif "runtimeClientError" in event:
                    print("\n\nRUNTIME ERROR:")
                    print(json.dumps(event["runtimeClientError"], indent=2))

                    final_text = "".join(response_text_parts).strip()

                    print("\n\n--- Invocation summary ---")
                    print(f"Session ID: {session_id}")
                    print(f"Stop reason: {stop_reason}")
                    print(f"Characters received: {len(final_text)}")

                    if not final_text:
                        print("No text response was captured.")

    except (ClientError, EventStreamError, BotoCoreError) as error:
        print("\nInvocation failed:")
        print(f"{type(error).__name__}: {error}")
        raise SystemExit(1)


if __name__ == "__main__":
    main()