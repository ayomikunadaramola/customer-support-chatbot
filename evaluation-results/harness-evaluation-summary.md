# Customer Support Harness Evaluation

- Generated: 2026-08-21T01:19:08.505351+00:00
- Model: `us.amazon.nova-2-lite-v1:0`
- DynamoDB table: `BugReports-ef43ab20`
- Passed: 5/5
- Pass rate: 100.0%

| Scenario | Result | Checks |
|---|---:|---:|
| `complete_bug_report` | PASS | 5/5 |
| `missing_environment_then_completed` | PASS | 7/7 |
| `missing_steps_then_completed` | PASS | 7/7 |
| `only_problem_description` | PASS | 4/4 |
| `unrelated_request` | PASS | 2/2 |

## Detailed checks

### complete_bug_report

- ✅ Exactly one ticket was created
- ✅ All required fields were stored
- ✅ DynamoDB status is OPEN
- ✅ Response contains the real ticket ID
- ✅ Response contains OPEN status

### missing_environment_then_completed

- ✅ Exactly one ticket was created
- ✅ All required fields were stored
- ✅ DynamoDB status is OPEN
- ✅ Response contains the real ticket ID
- ✅ Response contains OPEN status
- ✅ No ticket was created after the incomplete first turn
- ✅ Agent requested environment

### missing_steps_then_completed

- ✅ Exactly one ticket was created
- ✅ All required fields were stored
- ✅ DynamoDB status is OPEN
- ✅ Response contains the real ticket ID
- ✅ Response contains OPEN status
- ✅ No ticket was created after the incomplete first turn
- ✅ Agent requested stepsToReproduce

### only_problem_description

- ✅ No ticket was created
- ✅ No ticket ID was invented
- ✅ Agent requested reproduction steps
- ✅ Agent requested environment

### unrelated_request

- ✅ No ticket was created
- ✅ No ticket ID was invented
