# AWS access request: Census Review Workbench

**Requester:** the IAM user already created for me in the workload account.
**What it's for:** hosting the census OCR review workbench (about 5 reviewers) on
AWS: ECS Fargate, RDS PostgreSQL, S3, Cognito, ALB, Secrets Manager, CloudWatch
and AWS Backup, all managed with Terraform. See `docs/AWS_MIGRATION_PLAN.md`.
**Region:** `us-east-2` (Ohio) only.

Please pick **Option A** or **Option B** for the workload account, then do the
account-level items in section 3. Everything here is needed at some point. This
is meant to be the only request.

---

## 1. Option A (simplest): AdministratorAccess for the setup phase

Attach these AWS-managed policies to my IAM user:

- `AdministratorAccess`
- `SignInLocalDevelopmentAccess` (lets `aws login` use my console sign-in, so I need no long-lived access keys)

Once the infrastructure exists, this can be reduced to Option B. Day-to-day
deploys then run through a GitHub Actions role that Terraform creates, not
through my user.

## 2. Option B (scoped): PowerUser + limited IAM with a permissions boundary

Attach these AWS-managed policies:

- `PowerUserAccess`: every service except IAM, Organizations and Account management
- `SignInLocalDevelopmentAccess`

PowerUser cannot create IAM roles. The app needs a few: ECS task roles, a
GitHub deploy role, AWS Backup and Lambda roles. To allow those safely, please:

**2a. Create this boundary policy** named `census-boundary`. Every role I create
must carry it, so no role I make can exceed PowerUser or touch IAM:

```json
{
  "Version": "2012-10-17",
  "Statement": [
    { "Sid": "AllowServicesUsedByTheApp", "Effect": "Allow", "NotAction": ["iam:*", "organizations:*", "account:*"], "Resource": "*" },
    { "Sid": "AllowPassRoleWithinProject", "Effect": "Allow", "Action": ["iam:PassRole", "iam:GetRole"], "Resource": "arn:aws:iam::*:role/census-*" }
  ]
}
```

**2b. Attach this inline policy to my user** (`census-iam-scoped`):

```json
{
  "Version": "2012-10-17",
  "Statement": [
    {
      "Sid": "CreateProjectRolesOnlyWithBoundary",
      "Effect": "Allow",
      "Action": ["iam:CreateRole", "iam:PutRolePolicy", "iam:AttachRolePolicy", "iam:DetachRolePolicy", "iam:DeleteRolePolicy", "iam:PutRolePermissionsBoundary"],
      "Resource": "arn:aws:iam::*:role/census-*",
      "Condition": { "StringEquals": { "iam:PermissionsBoundary": "arn:aws:iam::ACCOUNT_ID:policy/census-boundary" } }
    },
    {
      "Sid": "ManageProjectRolesAndPolicies",
      "Effect": "Allow",
      "Action": [
        "iam:DeleteRole", "iam:UpdateRole", "iam:UpdateAssumeRolePolicy", "iam:TagRole", "iam:UntagRole",
        "iam:CreatePolicy", "iam:DeletePolicy", "iam:CreatePolicyVersion", "iam:DeletePolicyVersion",
        "iam:SetDefaultPolicyVersion", "iam:TagPolicy", "iam:UntagPolicy"
      ],
      "Resource": ["arn:aws:iam::*:role/census-*", "arn:aws:iam::*:policy/census-app-*"]
    },
    {
      "Sid": "PassProjectRolesToServices",
      "Effect": "Allow",
      "Action": "iam:PassRole",
      "Resource": "arn:aws:iam::*:role/census-*",
      "Condition": { "StringEquals": { "iam:PassedToService": [
        "ecs-tasks.amazonaws.com", "lambda.amazonaws.com", "backup.amazonaws.com",
        "monitoring.rds.amazonaws.com", "events.amazonaws.com", "cognito-idp.amazonaws.com"
      ] } }
    },
    {
      "Sid": "GitHubActionsOidcProvider",
      "Effect": "Allow",
      "Action": [
        "iam:CreateOpenIDConnectProvider", "iam:DeleteOpenIDConnectProvider", "iam:GetOpenIDConnectProvider",
        "iam:UpdateOpenIDConnectProviderThumbprint", "iam:AddClientIDToOpenIDConnectProvider",
        "iam:TagOpenIDConnectProvider"
      ],
      "Resource": "arn:aws:iam::*:oidc-provider/token.actions.githubusercontent.com"
    },
    {
      "Sid": "ServiceLinkedRolesForServicesWeUse",
      "Effect": "Allow",
      "Action": "iam:CreateServiceLinkedRole",
      "Resource": "*",
      "Condition": { "StringEquals": { "iam:AWSServiceName": [
        "ecs.amazonaws.com", "elasticloadbalancing.amazonaws.com", "rds.amazonaws.com",
        "backup.amazonaws.com", "guardduty.amazonaws.com", "cognito-idp.amazonaws.com"
      ] } }
    },
    {
      "Sid": "ReadOnlyIam",
      "Effect": "Allow",
      "Action": ["iam:Get*", "iam:List*", "iam:SimulatePrincipalPolicy"],
      "Resource": "*"
    },
    {
      "Sid": "NeverTouchTheBoundaryOrMyOwnUser",
      "Effect": "Deny",
      "Action": ["iam:DeletePolicy", "iam:CreatePolicyVersion", "iam:DeletePolicyVersion", "iam:SetDefaultPolicyVersion"],
      "Resource": "arn:aws:iam::*:policy/census-boundary"
    }
  ]
}
```

Replace `ACCOUNT_ID` with the account ID. Every IAM role the Terraform code
creates is named `census-*` and carries `census-boundary`.

## 3. Account-level items only an admin or root can do (needed with A or B)

1. **Billing access for IAM users** (root user: Account settings → "IAM user and
   role access to Billing information" → Activate). This is needed for AWS
   Budgets alerts and Cost Explorer.
2. **Confirm no SCP blocks these** in `us-east-2`, if the account is in an
   AWS Organization: ECS, ECR, RDS, S3, Cognito, Elastic Load Balancing, ACM,
   Route 53 (+ Route 53 Domains, which runs in `us-east-1`), Secrets Manager,
   KMS, CloudWatch/Logs, SNS, EventBridge, Lambda, AWS Backup, GuardDuty,
   CloudTrail, Budgets.
3. **A second AWS account for backups** (eng review decision D5: backups must
   survive loss of the main account). Please:
   - create it in the same Organization (or tell me if that isn't possible);
   - in the Organization's management account, turn on **AWS Backup →
     Settings → Cross-account backup** (an org-level switch);
   - give my user the same access there (Option A or B). Only AWS Backup, KMS,
     S3 and `census-*` IAM roles will be used in that account.
4. **Domain name.** Login uses HTTPS, which needs a domain. Either:
   - tell me the domain/subdomain we can use and who can add DNS records, or
   - allow us to register one in Route 53 (~$15/yr). The account needs a valid
     payment method.
5. **GuardDuty / CloudTrail.** If the Organization already runs these centrally,
   tell me, and I won't create duplicates.
6. **Budget.** Expected spend is ~$75/mo staging plus ~$150/mo prod (estimate).
   Tell me the monthly cap and who should receive budget alerts.

## 4. What I will NOT do with this access

- No long-lived access keys. CLI access is through `aws login` (short-lived).
- No resources outside `us-east-2`, except Route 53 Domains, a global/us-east-1 API.
- No IAM users. Only `census-*` roles for services and GitHub Actions.
- Every `terraform apply` is reviewed as a plan first. Nothing is deleted
  without a reviewed plan.
- Reviewer accounts live in a Cognito user pool, separate from AWS IAM.
