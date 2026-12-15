"""Configure the existing census EC2 instance for GitHub Actions deployments."""

import argparse
import json
from pathlib import Path
import subprocess
from tempfile import TemporaryDirectory


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--profile", default="census-admin")
    parser.add_argument("--region", default="us-east-2")
    parser.add_argument("--instance", required=True)
    parser.add_argument("--url", required=True)
    parser.add_argument("--repo", default="DudeUnoob/poc_textual")
    args = parser.parse_args()
    issuer = "token.actions.githubusercontent.com"
    audience = "sts.amazonaws.com"
    role = "census-github-main-deploy"
    document_name = "Census-DeployMain"

    def aws(*command, missing=None):
        result = subprocess.run(
            ["aws", *command, "--profile", args.profile, "--region", args.region,
             "--output", "json", "--no-cli-pager"],
            capture_output=True, text=True,
        )
        if result.returncode:
            if missing and f"({missing})" in result.stderr:
                return None
            raise SystemExit(result.stderr)
        return json.loads(result.stdout) if result.stdout.strip() else {}

    account = aws("sts", "get-caller-identity")["Account"]
    provider_arn = f"arn:aws:iam::{account}:oidc-provider/{issuer}"
    provider = aws("iam", "get-open-id-connect-provider", "--open-id-connect-provider-arn",
                   provider_arn, missing="NoSuchEntity")
    if provider is None:
        aws("iam", "create-open-id-connect-provider", "--url", f"https://{issuer}",
            "--client-id-list", audience)
    elif audience not in provider["ClientIDList"]:
        raise SystemExit(f"The existing {issuer} provider needs the {audience} audience.")

    trust = {"Version": "2012-10-17", "Statement": [{
        "Effect": "Allow", "Principal": {"Federated": provider_arn},
        "Action": "sts:AssumeRoleWithWebIdentity",
        "Condition": {"StringEquals": {
            f"{issuer}:aud": audience, f"{issuer}:sub": f"repo:{args.repo}:ref:refs/heads/main",
        }},
    }]}
    document_arn = f"arn:aws:ssm:{args.region}:{account}:document/{document_name}"
    instance_arn = f"arn:aws:ec2:{args.region}:{account}:instance/{args.instance}"
    policy = {"Version": "2012-10-17", "Statement": [
        {"Effect": "Allow", "Action": "ssm:SendCommand", "Resource": [document_arn, instance_arn]},
        {"Effect": "Allow", "Action": "ssm:GetCommandInvocation", "Resource": "*",
         "Condition": {"StringEquals": {"aws:RequestedRegion": args.region}}},
    ]}
    shell = Path(__file__).with_name("deploy-main.sh").read_text(encoding="utf-8")
    document = {
        "schemaVersion": "2.2",
        "description": "Deploy a tested revision of census main on EC2.",
        "parameters": {"Revision": {"type": "String", "allowedPattern": "^[0-9a-f]{40}$"}},
        "mainSteps": [{
            "action": "aws:runShellScript", "name": "deploy", "inputs": {
                "timeoutSeconds": "1350",
                "runCommand": ["bash -s -- '{{ Revision }}' <<'CENSUS_DEPLOY_SCRIPT'",
                               *shell.splitlines(), "CENSUS_DEPLOY_SCRIPT"],
            },
        }],
    }

    with TemporaryDirectory(prefix="census-deploy-") as directory:
        def payload(name, data):
            path = Path(directory) / name
            path.write_text(json.dumps(data), encoding="utf-8")
            return f"file://{path}"

        existing = aws("ssm", "get-document", "--name", document_name, missing="InvalidDocument")
        if existing is None:
            aws("ssm", "create-document", "--name", document_name, "--document-type", "Command",
                "--content", payload("document.json", document))
        elif json.loads(existing["Content"]) != document:
            updated = aws("ssm", "update-document", "--name", document_name,
                          "--document-version", "$LATEST", "--content", payload("document.json", document))
            version = updated["DocumentDescription"]["DocumentVersion"]
            aws("ssm", "update-document-default-version", "--name", document_name,
                "--document-version", version)

        trust_file = payload("trust.json", trust)
        if aws("iam", "get-role", "--role-name", role, missing="NoSuchEntity") is None:
            aws("iam", "create-role", "--role-name", role, "--assume-role-policy-document", trust_file)
        else:
            aws("iam", "update-assume-role-policy", "--role-name", role, "--policy-document", trust_file)
        aws("iam", "put-role-policy", "--role-name", role, "--policy-name", "deploy-census-main",
            "--policy-document", payload("policy.json", policy))

    variables = {
        "CENSUS_AWS_REGION": args.region,
        "CENSUS_AWS_INSTANCE": args.instance,
        "CENSUS_PUBLIC_URL": args.url.rstrip("/"),
        "CENSUS_AWS_DEPLOY_ROLE": f"arn:aws:iam::{account}:role/{role}",
    }
    for name, value in variables.items():
        subprocess.run(["gh", "variable", "set", name, "--repo", args.repo, "--body", value], check=True)


if __name__ == "__main__":
    main()
