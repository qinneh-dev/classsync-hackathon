# Deploying the ClassSync agent to Amazon Bedrock AgentCore Runtime

The agent is deployed as a container to **AgentCore Runtime**, which serves the
runtime contract (`POST /invocations`, `GET /ping`, port 8080). The
`bedrock-agentcore-starter-toolkit` CLI performs the build and deploy.

> The earlier `deploy_harness.py` / `invoke_harness.py` scripts have been
> removed. They targeted the config-based Harness API in `us-east-1`, which is
> not the workshop path, and their response parser never produced event details
> so no classification ever reached the calendar.

## Configuration

| Setting | Value |
|---|---|
| Region | `us-west-2` |
| Model | `us.anthropic.claude-sonnet-4-5-20250929-v1:0` |
| Entrypoint | `app/ClassSyncAgent/main.py` |
| Port | 8080 |

Sonnet 4.5 rather than Haiku: relative-date resolution, telling graded
coursework apart from an optional seminar, and reading mixed Arabic/English mail
are the hard cases, and they reward the stronger model. Roughly 3x the per-token
cost, which is cents at this volume.

## Prerequisites

```bash
# Authenticate. Region must be us-west-2.
aws login --region us-west-2 --profile <your-profile>
aws sts get-caller-identity --profile <your-profile>

# Confirm the model is authorized for your account, not merely available.
aws bedrock get-foundation-model-availability \
  --region us-west-2 --profile <your-profile> \
  --model-id anthropic.claude-sonnet-4-5-20250929-v1:0
```

`authorizationStatus` must read `AUTHORIZED`. If it reads `NOT_AUTHORIZED`,
enable model access in the Bedrock console first; every invocation will
otherwise fail with `ValidationException: Operation not allowed`.

Watch for stale environment variables. `AWS_PROFILE` and `AWS_REGION` override
your config file, so a leftover value silently sends calls to the wrong account
or region:

```bash
env | grep -E '^AWS_(PROFILE|REGION|DEFAULT_REGION)='
```

## Deploy

```bash
source .venv/bin/activate

# One-time: create .bedrock_agentcore.yaml
agentcore configure --entrypoint app/ClassSyncAgent/main.py --region us-west-2

# Run locally against real Bedrock before paying for a container build
agentcore dev

# Build and deploy
agentcore deploy

# Verify
agentcore status
agentcore invoke '{"subject": "CS 101 Homework 5 due Friday", "body": "Homework 5 is due this Friday at 11:59 PM. Submit via Canvas."}'
```

A successful invoke returns a `classification` object plus the `trace` of tool
calls the agent chose to make.

## Wiring the backend to the deployed agent

Set the runtime ARN and the backend delegates classification to it instead of
running the agent in-process:

```bash
export AGENTCORE_RUNTIME_ARN="arn:aws:bedrock-agentcore:us-west-2:<account>:runtime/<name>"
```

Leave it unset for local development and the backend runs the same Strands agent
locally, against the same model, with the same prompt and tools.

## Execution role

`iam-policy.json` scopes the role to a single model in a single region. Because
`us.anthropic.*` is a cross-region inference profile, Bedrock may route to any US
region in the profile, so the underlying foundation-model ARNs for those regions
are listed alongside the profile ARN. There is no `bedrock:*` and no
`Resource: "*"` on model invocation.

```bash
aws iam create-role \
  --role-name classsync-agentcore-role \
  --assume-role-policy-document file://trust-policy.json \
  --profile <your-profile>

aws iam put-role-policy \
  --role-name classsync-agentcore-role \
  --policy-name ClassSyncAgentRuntime \
  --policy-document file://iam-policy.json \
  --profile <your-profile>
```

`trust-policy.json`:

```json
{ "Version": "2012-10-17", "Statement": [{
  "Effect": "Allow",
  "Principal": { "Service": "bedrock-agentcore.amazonaws.com" },
  "Action": "sts:AssumeRole"
}] }
```

## Observability

```bash
agentcore obs traces   # tool-call spans per invocation
agentcore obs logs
```

Each trace shows which tools the agent chose and in what order, which is the
evidence that it is orchestrating rather than answering in one shot.

## Teardown

Workshop accounts are reclaimed automatically. In your own account, resources are
billable, so remove them when finished:

```bash
agentcore destroy
aws iam delete-role-policy --role-name classsync-agentcore-role --policy-name ClassSyncAgentRuntime --profile <your-profile>
aws iam delete-role --role-name classsync-agentcore-role --profile <your-profile>
```
