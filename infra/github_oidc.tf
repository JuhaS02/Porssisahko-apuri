# Optional: let GitHub Actions deploy new code WITHOUT storing AWS keys in GitHub.
#
# GitHub proves "I am a workflow run of repo X on branch main" with a short-lived
# OpenID Connect (OIDC) token; AWS trusts GitHub's identity provider and hands out
# temporary credentials for this role. The role can only update the function's
# code – infrastructure changes still go through `terraform apply`.
#
# Created only when var.github_repository is set (e.g. "myname/porssisahko-apuri").

locals {
  github_oidc = var.github_repository != ""
}

resource "aws_iam_openid_connect_provider" "github" {
  count          = local.github_oidc ? 1 : 0
  url            = "https://token.actions.githubusercontent.com"
  client_id_list = ["sts.amazonaws.com"]
}

data "aws_iam_policy_document" "github_assume" {
  count = local.github_oidc ? 1 : 0

  statement {
    actions = ["sts:AssumeRoleWithWebIdentity"]
    principals {
      type        = "Federated"
      identifiers = [aws_iam_openid_connect_provider.github[0].arn]
    }
    condition {
      test     = "StringEquals"
      variable = "token.actions.githubusercontent.com:aud"
      values   = ["sts.amazonaws.com"]
    }
    # Only the main branch of this one repository may use the role.
    condition {
      test     = "StringEquals"
      variable = "token.actions.githubusercontent.com:sub"
      values   = ["repo:${var.github_repository}:ref:refs/heads/main"]
    }
  }
}

resource "aws_iam_role" "github_deploy" {
  count              = local.github_oidc ? 1 : 0
  name               = "${var.project_name}-github-deploy"
  assume_role_policy = data.aws_iam_policy_document.github_assume[0].json
}

data "aws_iam_policy_document" "github_deploy" {
  count = local.github_oidc ? 1 : 0

  statement {
    actions   = ["lambda:UpdateFunctionCode", "lambda:GetFunction"]
    resources = [aws_lambda_function.daily.arn]
  }
}

resource "aws_iam_role_policy" "github_deploy" {
  count  = local.github_oidc ? 1 : 0
  name   = "${var.project_name}-github-deploy"
  role   = aws_iam_role.github_deploy[0].id
  policy = data.aws_iam_policy_document.github_deploy[0].json
}
