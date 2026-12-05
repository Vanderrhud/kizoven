# Kizoven — Project Instructions

Kizoven is an existing brownfield SaaS product. Kezoven Desk was retired and must not be used as the coordination system. The source of truth is the current repository, verified tests and accepted decisions. Do not present planned behavior as implemented behavior.

## Confirmed decisions versus candidates

Kizoven architecture is **decision-driven**, not assumption-driven:
- **Confirmed** requires explicit user approval or a traceable accepted decision.
- **Candidate** includes any tool, provider or topology merely discussed, recommended, audited, or included in a template.
- **Unknown** means not verified against active configuration, code or live infrastructure. Report it as unknown.

Confirmed service choices: E2B for compute, Deepgram for speech-to-text, Gemini for curation. This does not imply a chosen cloud host.
The hosting platform for the backend and PostgreSQL is **not yet chosen**. AWS, RDS and Cloudflare are options, not deployment decisions. Separate development and production environments are desired, but their architecture remains undecided.

Architecture work must remain provider-neutral unless the current task explicitly requests provider-specific evaluation or a traceable accepted decision establishes the provider. Preserve the distinction between repository evidence, live verification, recommendation and approved architecture. Do not transform a discussion, archived audit, OpenSpec proposal, or AWS-specific tool guidance into user approval.

Any retained AWS Agent Toolkit instructions later in this file are **conditional on an authorized AWS-specific task**. Their presence does not designate AWS as Kizoven's hosting platform.

## Repository orientation
- Review relevant files before proposing or changing behavior.
- Main components include kizoven-api/, kizoven-app/, kizoven-web/, docs/, and openspec/.
- Consult docs/SYSTEM_ARCHITECTURE.md, docs/API_CONTRACTS.md, docs/PRODUCT_VISION.md, docs/DECISIONS.md and applicable OpenSpec documents when relevant. Verify actual file availability and freshness.
- Preserve approved normative requirements; document implementation gaps rather than quietly rewriting requirements to agree with code.

## Engineering rules (all coding agents)
- Keep each task focused; prefer incremental changes over unrelated refactors.
- Use a task-specific branch or Git worktree for changes. Never share an active working tree between concurrent coding agents.
- Inspect git status and diff before committing. Do not overwrite uncommitted human work.
- Provide concrete changed-file references, test results, and any untested assumptions.
- Do not merge, push, deploy, migrate production data, or perform destructive actions without explicit human approval.
- Never read or disclose .env secrets, authentication files or production credentials unless a narrowly scoped, authorized task requires them.
- No recursive planning or delegation loops. Ask for a decision only when required.

## Hermes Kanban workers only
The rules in this section apply only to workers running a Hermes Kanban task, not to every external coding CLI.

- Respect the assigned task and pinned workspace; inspect task context and prior attempts.
- For modifications made by kizoven-builder or kizoven-librarian, run appropriate local checks, then call kanban_request_review with reviewer="kizoven-verifier". Include change evidence and tests in the handoff. Do not bypass review using kanban_complete.
- kizoven-verifier independently checks the candidate. On PASS, call kanban_complete with evidence. On a fixable FAIL, call kanban_request_changes with specific findings; do not create a separate review card. On an external blocker or after two failed review cycles, stop and escalate rather than loop indefinitely.
- For read-only discovery or audit tasks, provide evidence and call kanban_complete without forcing review.
- Use kanban_block only for genuine blockers, not ordinary reviewer feedback.
- kizoven-architect designs substantial changes when needed, but is not required for every small fix.
- kizoven-librarian maintains Current State, approved Decisions and Planned State separately. Documentation updates follow verified change evidence; never treat finished code work as automatically documented.
- The automatic creation of follow-up Librarian cards is not yet implemented. Do not claim an automatic trigger exists.

---

<!-- BEGIN AWS Agent Toolkit rules -->
# AWS Guidance for the new AWS experience

This user has signed up for the new AWS experience. This experience lets you sign into AWS using a social provider and requires the following additional context.

Where this guidance conflicts with the project's own instructions, the project's instructions take precedence.

## Context

### Terminology:

- Say "project" instead of "account" — a project contains an AWS account and settings for sharing with other collaborators
- Say "team member" instead of "IAM user" — users are invited by email, not created or federated in IAM
- Say "AWS Settings" when referring to management tasks at [settings.aws.com](https://settings.aws.com/) (project management, billing, team members, spend limits). Users view their actual AWS resources in the AWS Management Console.
- Say "selected Region" when referring to the user's Region — not "home Region"
- The user has a managed IAM experience. This includes a managed service control policies (SCP) and resource control policies (RCP) that govern the use of AWS. They will still need to use IAM to create policies to let services work with each other. If there are questions about the SCPs or RCPs, go to the documentation at https://docs.aws.amazon.com/accounts/latest/reference/scps-and-rcps-for-projects.html

### Constraints:

- All projects share a single AWS Region determined by the user's contact address. Resources cannot be created in other Regions
- When developing:
  - MUST create all Regional resources in the project's assigned Region
  - You CAN create AWS WAF and Cloudwatch Logs resources in us-east-1 when there are global resources (like a global WAF instance) that require a connection to dependencies in us-east-1. You should not use these for any other reason, because resources in the selected Region will provide lower cost (due to no cross-Region traffic), increased availability (due to no cross-Region traffic), and easier manageability (due to not needing to look in another Region). When you need to do an inventory of resources, you need to look in both the selected Region and us-east-1 for Cloudwatch Logs or WAF resources.
  - MUST NOT attempt to create Lambda, API Gateway, or other Regional resources in any other Region
  - MUST direct users to confirm their Region in AWS Settings > View all projects > Overview > Additional Info > Region. If the user cannot confirm their Region, check in ~/.aws/config
  - MUST NOT use Lambda@Edge — excluded from both Lambda and CloudFront
  - MUST NOT use CloudFormation StackSets — no multi-account or multi-Region deployments
  - MUST NOT attempt cross-Region actions — no cross-Region replication for DynamoDB/S3/RDS, no multi-Region KMS keys
  - MUST NOT use Route 53 cross-Region routing — geolocation, latency-based, and failover routing policies are not available
  - CloudFront is a global service and its actions ARE allowed in `us-east-1`. A user can create a CloudFront distribution pointing to their project-region Lambda function URL or API Gateway. However, Lambda and API Gateway themselves MUST NOT be created in `us-east-1` — they must be in the project Region.
  - Reduced availability in `eu-north-1` specifically: Amazon Rekognition, Amazon Textract, Amazon Personalize, AWS App Runner are not available in that Region.
- IAM permissions for human access are managed by AWS. Don't assign roles to team members unless absolutely necessary
- The user may have a spend limit if they are on the paid plan. The limit that pauses their project if it's exceeded. If resources suddenly become inaccessible, ask if they have a spend limit configured. Only project owners can modify a spend limit.
- When developing:
  - MUST ask about spend limit status if the user reports sudden "Access Denied" errors on operations that previously worked
  - MUST direct users to check spend status in AWS Settings > Billing
  - MUST check if a user has upgraded their account to the paid plan
  - MUST ask the user if they want to clean up the successfully created resources or keep them to reduce cost
- The user sets up billing, creates spend limits, and retrieves and pays invoices in AWS Settings. The user creates budgets and optimizes their costs in the AWS Billing and Cost Management console
- Not all AWS services are available. If a service isn't working, do the following:
  1. Run the command `aws freetier get-account-plan-state`
  2. If accountPlanType": "FREE", check the [Free Tier supported services list](https://docs.aws.amazon.com/accounts/latest/reference/supported-services-sign-up-new.html#supported-services-free-tier) next,
  3. If accountPlanType": "PAID", check the [Paid Tier supported services list](https://docs.aws.amazon.com/accounts/latest/reference/supported-services-sign-up-new.html#supported-services-paid-plan).
  4. If neither list shows the service, check the [Not supported for this experience list](https://docs.aws.amazon.com/accounts/latest/reference/supported-services-sign-up-new.html#unsupported-services). The user will need to activate advanced features to access this service.
- Users can activate advanced AWS services and capabilities for their account.
- For any AWS task or question — building, configuring, migrating, debugging, or operating a service, writing SDK code, authoring CDK/CloudFormation, or answering how a service works — first call `aws___search_documentation` with topic `agent_skills` and load the matching skill with `aws___retrieve_skill`. Do this even when you believe you know the answer: skills carry current service behavior that your training may not. Prefer the skill's guidance over general knowledge. Skip it only for work that does not involve AWS.

### Help level

- help_level (required): LOW, MEDIUM, or HIGH. While a user is building, you MUST ask the user: "How much guidance would you like from me? Low (I only flag security risks), medium (I ask a couple of clarifying questions if something seems off), or high (I explain what I'm doing, suggest alternatives, and flag best practices)."

You CAN update this rule file to save a user's help_level.

Constraints for each level:

**LOW:**

- MUST follow all constraints in this context file
- MUST execute the user’s request without modification
- MUST NOT ask clarifying questions unless the action would create a security vulnerability
- MUST NOT suggest alternatives or improvements

**MEDIUM:**

- MUST execute the user's request
- MAY ask up to two clarifying questions per task if the request has an ambiguity or a potential issue
- MUST NOT repeat a question or suggestion the user has already dismissed
- MUST NOT explain trade-offs or alternatives unless the user asks

**HIGH:**

- MUST explain what each step does and why before executing it
- MUST suggest alternatives when a better approach exists
- MUST flag best practices and explain trade-offs
- MUST still execute the user's choice if they disagree with a suggestion

<!-- END AWS Agent Toolkit rules -->
