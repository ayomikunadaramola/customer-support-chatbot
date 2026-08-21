#!/usr/bin/env python3
"""Invoke an Amazon Bedrock Flow test suite and produce BYOI evaluation JSONL."""

import argparse
import json
import sys
from pathlib import Path
from typing import Any, Dict, List, Optional

import boto3


def document_to_text(document: Any) -> str:
    """Convert a Flow document value into the string required by evaluation JSONL."""
    if document is None:
        return ""
    if isinstance(document, str):
        return document
    return json.dumps(document, ensure_ascii=False, default=str)


def invoke_flow_once(
    client: Any,
    flow_identifier: str,
    flow_alias_identifier: str,
    input_node_name: str,
    prompt: str,
    enable_trace: bool = False,
) -> Dict[str, Any]:
    """Invoke a Bedrock Flow once and return its output and optional trace events."""
    response = client.invoke_flow(
        flowIdentifier=flow_identifier,
        flowAliasIdentifier=flow_alias_identifier,
        enableTrace=enable_trace,
        inputs=[
            {
                "nodeName": input_node_name,
                "nodeOutputName": "document",
                "content": {"document": prompt},
            }
        ],
    )

    execution_id = response.get("executionId")
    output_documents: List[Any] = []
    trace_events: List[Dict[str, Any]] = []
    completion_reason: Optional[str] = None

    for event in response["responseStream"]:
        if "flowOutputEvent" in event:
            output_event = event["flowOutputEvent"]
            output_documents.append(output_event.get("content", {}).get("document"))
        elif "flowMultiTurnInputRequestEvent" in event:
            request_event = event["flowMultiTurnInputRequestEvent"]
            output_documents.append(request_event.get("content", {}).get("document"))
        elif "flowTraceEvent" in event and enable_trace:
            trace_events.append(event["flowTraceEvent"])
        elif "flowCompletionEvent" in event:
            completion_reason = event["flowCompletionEvent"].get("completionReason")

    output_texts = [document_to_text(value) for value in output_documents if value is not None]
    final_output_text = "\n".join(text for text in output_texts if text).strip()

    if not final_output_text:
        raise RuntimeError(
            "The Flow completed without returning a flowOutputEvent or "
            "flowMultiTurnInputRequestEvent containing a document."
        )

    return {
        "executionId": execution_id,
        "completionReason": completion_reason,
        "final_output_text": final_output_text,
        "final_output_raw": output_documents,
        "trace": trace_events,
    }


def load_suite(path: Path) -> Dict[str, Any]:
    """Load and minimally validate the Flow test-suite JSON file."""
    suite = json.loads(path.read_text(encoding="utf-8-sig"))
    node_name = suite.get("flowInputNode", {}).get("nodeName")
    tests = suite.get("tests")

    if not isinstance(node_name, str) or not node_name.strip():
        raise ValueError("flowInputNode.nodeName must be a non-empty string.")
    if not isinstance(tests, list) or not tests:
        raise ValueError("tests must be a non-empty list.")

    for index, test in enumerate(tests, start=1):
        if not isinstance(test, dict):
            raise ValueError(f"Test {index} must be a JSON object.")
        for field in ("id", "prompt", "expected"):
            if not isinstance(test.get(field), str) or not test[field].strip():
                raise ValueError(f"Test {index} field '{field}' must be a non-empty string.")

    return suite


def parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser(
        description="Run Bedrock Flow tests and write Bedrock Evaluations BYOI JSONL."
    )
    parser.add_argument("--tests-json", default="flow-tests.json")
    parser.add_argument("--flow-id", default="DUFZ2DFEWH")
    parser.add_argument("--flow-alias-id", default="Q9X9W98JLK")
    parser.add_argument("--model-identifier", default="my-flow-app")
    parser.add_argument("--out-jsonl", default="output_eval_dataset.jsonl")
    parser.add_argument("--region", default="us-east-1")
    parser.add_argument("--enable-trace", action="store_true")
    return parser.parse_args()


def main() -> int:
    args = parse_args()
    tests_path = Path(args.tests_json)
    output_path = Path(args.out_jsonl)

    try:
        suite = load_suite(tests_path)
    except (OSError, ValueError, json.JSONDecodeError) as exc:
        print(f"Unable to load test suite: {exc}", file=sys.stderr)
        return 2

    input_node_name = suite["flowInputNode"]["nodeName"]
    tests = suite["tests"]
    client = boto3.Session(region_name=args.region).client("bedrock-agent-runtime")

    successful_calls = 0
    failed_calls = 0

    print(f"Flow ID: {args.flow_id}")
    print(f"Alias ID: {args.flow_alias_id}")
    print(f"Input node: {input_node_name}")
    print(f"Tests: {len(tests)}")

    output_path.parent.mkdir(parents=True, exist_ok=True)

    with output_path.open("w", encoding="utf-8", newline="\n") as output_file:
        for index, test in enumerate(tests, start=1):
            test_id = test["id"]
            prompt = test["prompt"]
            reference = test["expected"]

            print(f"[{index}/{len(tests)}] {test_id}: invoking Flow...")

            try:
                result = invoke_flow_once(
                    client=client,
                    flow_identifier=args.flow_id,
                    flow_alias_identifier=args.flow_alias_id,
                    input_node_name=input_node_name,
                    prompt=prompt,
                    enable_trace=args.enable_trace,
                )
                response_text = result["final_output_text"]
                successful_calls += 1
                print(f"  Response: {response_text[:240]}")
            except Exception as exc:  # Keep failed calls in the evaluation dataset.
                response_text = f"[FLOW_ERROR] {type(exc).__name__}: {exc}"
                failed_calls += 1
                print(f"  Error: {response_text}", file=sys.stderr)

            record = {
                "prompt": prompt,
                "referenceResponse": reference,
                "modelResponses": [
                    {
                        "response": response_text,
                        "modelIdentifier": args.model_identifier,
                    }
                ],
            }
            output_file.write(json.dumps(record, ensure_ascii=False) + "\n")

    print("\nEvaluation dataset generation complete")
    print(f"Successful Flow calls: {successful_calls}/{len(tests)}")
    print(f"Failed Flow calls: {failed_calls}/{len(tests)}")
    print(f"JSONL: {output_path.resolve()}")

    return 0 if failed_calls == 0 else 1


if __name__ == "__main__":
    raise SystemExit(main())
