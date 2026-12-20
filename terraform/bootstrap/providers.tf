provider "aws" {
  region              = var.aws_region
  allowed_account_ids = [var.aws_account_id]

  # Credentials/profile come ONLY from the standard AWS credential chain.
  default_tags {
    tags = {
      Project   = "ContextOps"
      ManagedBy = "Terraform"
      Component = "terraform-state"
    }
  }
}
