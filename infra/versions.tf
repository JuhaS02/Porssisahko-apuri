# Which Terraform and which provider plugins this code needs.
# `terraform init` downloads the providers listed here.

terraform {
  required_version = ">= 1.6"

  required_providers {
    aws = {
      source  = "hashicorp/aws"
      version = ">= 5.70, < 7.0"
    }
    random = {
      source  = "hashicorp/random"
      version = ">= 3.5"
    }
  }

  # State is kept locally in terraform.tfstate by default. For a shared/real setup
  # you would store it remotely – see the "remote state" exercise in docs/PILVI.md.
  # backend "s3" {
  #   bucket       = "my-terraform-state-bucket"
  #   key          = "porssisahko/terraform.tfstate"
  #   region       = "eu-north-1"
  #   use_lockfile = true
  # }
}

provider "aws" {
  region = var.aws_region

  # Tags added to every resource that supports them – handy for finding
  # (and costing) everything this project created.
  default_tags {
    tags = {
      Project   = var.project_name
      ManagedBy = "terraform"
    }
  }
}
